"""Ledger tamper seal, integrity verifier and the admin money map."""

from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select, text

from app.db.base import get_session_factory
from app.ledger import integrity
from app.models.ledger import JournalEntry
from tests.conftest import fund_card
from tests.test_network import signup


async def test_every_posting_is_sealed_and_verifies(client: AsyncClient):
    u = await signup(client, kyc_level=2)
    await fund_card(u["card_id"], "50.00")
    async with get_session_factory()() as db:
        e = (await db.execute(select(JournalEntry).order_by(JournalEntry.posted_at.desc()).limit(1))).scalar_one()
        assert e.seal and len(e.seal) == 64 and e.seal_version == 1
        rep = await integrity.verify(db)
    assert rep.ok, rep.as_dict()
    assert rep.sealed_ok >= 1


async def test_tampering_with_a_line_is_detected(client: AsyncClient):
    u = await signup(client, kyc_level=2)
    await fund_card(u["card_id"], "40.00")
    async with get_session_factory()() as db:
        e = (await db.execute(select(JournalEntry).order_by(JournalEntry.posted_at.desc()).limit(1))).scalar_one()
        ref = e.reference
        # An attacker with raw DB access: switch off the append-only triggers and edit history.
        await db.execute(text("ALTER TABLE journal_entries DISABLE TRIGGER USER"))
        await db.execute(text("UPDATE journal_entries SET kind = 'wallet_topup_forged' WHERE id = :i"), {"i": e.id})
        await db.execute(text("ALTER TABLE journal_entries ENABLE TRIGGER USER"))
        await db.commit()
    try:
        async with get_session_factory()() as db:
            rep = await integrity.verify(db)
        assert not rep.ok and any(t["reference"] == ref for t in rep.tampered)
    finally:  # put it back so other tests' integrity checks stay green
        async with get_session_factory()() as db:
            await db.execute(text("ALTER TABLE journal_entries DISABLE TRIGGER USER"))
            await db.execute(text("UPDATE journal_entries SET kind = :k WHERE reference = :r"),
                             {"k": e.kind, "r": ref})
            await db.execute(text("ALTER TABLE journal_entries ENABLE TRIGGER USER"))
            await db.commit()


async def test_unsealed_entries_are_refused(client: AsyncClient):
    import pytest
    from sqlalchemy.exc import IntegrityError

    async with get_session_factory()() as db:
        with pytest.raises(IntegrityError):
            await db.execute(text("INSERT INTO journal_entries (id, reference, kind, description, details) "
                                  "VALUES (gen_random_uuid(), 'FORGED-1', 'wallet_topup', 'x', '{}')"))
        await db.rollback()


async def test_admin_money_map_and_integrity(client: AsyncClient, admin: dict):
    u = await signup(client, kyc_level=2)
    await fund_card(u["card_id"], "25.00")
    r = await client.get("/api/admin/ledger/money-map", params={"days": 7}, headers=admin["headers"])
    assert r.status_code == 200, r.text
    m = r.json()
    assert {"customer", "in_flight", "custody", "payables", "profits", "fx"} <= set(m["balances"])
    assert any(Decimal(c["balance"]) > 0 for c in m["balances"]["customer"])
    assert {"deposits", "withdrawals", "sent_local", "sent_abroad", "card_spend"} <= set(m["flows"])
    r = await client.post("/api/admin/ledger/integrity", headers=admin["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True, r.json()


async def test_posting_keeps_pending_changes_on_the_same_rows(client: AsyncClient):
    """Regression: posting re-reads wallet / merchant rows; unflushed edits to them must survive."""
    import uuid

    from app.ledger import accounts, posting
    from app.models.wallet import WalletCard

    u = await signup(client, kyc_level=2)
    async with get_session_factory()() as db:
        card = await db.get(WalletCard, uuid.UUID(u["card_id"]))
        card.title = "Renamed before posting"
        await posting.post(db, kind="test_funding", description="x", legs=[
            posting.debit(await accounts.provider_clearing(db, "test", card.currency), Decimal("1.00")),
            posting.credit(await accounts.wallet_account(db, card), Decimal("1.00"))])
        await db.commit()
    async with get_session_factory()() as db:
        assert (await db.get(WalletCard, uuid.UUID(u["card_id"]))).title == "Renamed before posting"


async def test_introducing_a_dedicated_seal_key_keeps_old_seals_valid(client: AsyncClient, monkeypatch):
    """Setting LEDGER_SEAL_KEY after entries exist must not make them look tampered with: old entries keep
    verifying (version 1), new ones are sealed with the new key (version 2), and tampering is still caught."""
    from app.core.config import get_settings
    from app.ledger import seal

    monkeypatch.setattr(get_settings(), "ledger_seal_key", None)
    u = await signup(client, kyc_level=2)
    await fund_card(u["card_id"], "30.00")
    async with get_session_factory()() as db:
        before = (await db.execute(select(JournalEntry).order_by(JournalEntry.posted_at.desc()).limit(1))).scalar_one()
    assert before.seal_version == 1

    monkeypatch.setattr(get_settings(), "ledger_seal_key", "dedicated-ledger-seal-key-for-tests-0123456789")
    assert seal.key_version() == 2
    await fund_card(u["card_id"], "20.00")
    async with get_session_factory()() as db:
        after = (await db.execute(select(JournalEntry).order_by(JournalEntry.posted_at.desc()).limit(1))).scalar_one()
        assert after.seal_version == 2
        rep = await integrity.verify(db)
    assert rep.ok and not rep.tampered, rep.as_dict()

    # A version-2 seal can't be matched with the old derived key (forging needs the new key).
    lines = [(1, "a", "ZAR", "1.00", "0.00"), (2, "b", "ZAR", "0.00", "1.00")]
    v2 = seal.sign(after.id, "R", "k", None, lines)
    assert seal.check(v2, after.id, "R", "k", None, lines, 2)
    monkeypatch.setattr(get_settings(), "ledger_seal_key", None)
    assert not seal.check(v2, after.id, "R", "k", None, lines, 2)
