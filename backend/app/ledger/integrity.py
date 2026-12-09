"""Ledger integrity verifier.

Checks, in bounded batches so it can run in the worker and from the admin
panel:

1. Seal: every entry's HMAC seal matches its lines (forged / edited rows fail).
2. Balance: every entry balances per currency (debits == credits).
3. Projection: every account's cached balance equals the sum of its lines,
   and every wallet / merchant balance equals its ledger account.

Findings are returned (and logged by the caller); nothing is modified.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ledger import seal as ledger_seal
from app.models.ledger import JournalEntry, JournalLine

BATCH = 2000


@dataclass
class Report:
    entries_checked: int = 0
    sealed_ok: int = 0
    legacy_unsealed: int = 0
    tampered: list[dict] = field(default_factory=list)
    unbalanced: list[dict] = field(default_factory=list)
    projection_mismatches: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.tampered or self.unbalanced or self.projection_mismatches)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "entriesChecked": self.entries_checked, "sealedOk": self.sealed_ok,
                "legacyUnsealed": self.legacy_unsealed, "tampered": self.tampered[:100],
                "unbalanced": self.unbalanced[:100], "projectionMismatches": self.projection_mismatches[:100]}


async def verify(db: AsyncSession, *, max_entries: int | None = None) -> Report:
    rep = Report()
    last = None
    while True:
        q = select(JournalEntry.id, JournalEntry.reference, JournalEntry.kind, JournalEntry.reverses_entry_id,
                   JournalEntry.seal, JournalEntry.posted_at, JournalEntry.seal_version
                   ).order_by(JournalEntry.id).limit(BATCH)
        if last is not None:
            q = q.where(JournalEntry.id > last)
        entries = (await db.execute(q)).all()
        if not entries:
            break
        ids = [e.id for e in entries]
        lines: dict = defaultdict(list)
        for ln in (await db.execute(
            select(JournalLine.entry_id, JournalLine.line_no, JournalLine.account_id, JournalLine.currency,
                   JournalLine.debit, JournalLine.credit).where(JournalLine.entry_id.in_(ids))
        )).all():
            lines[ln.entry_id].append((ln.line_no, ln.account_id, ln.currency, ln.debit, ln.credit))
        for e in entries:
            rep.entries_checked += 1
            ls = lines.get(e.id, [])
            per_ccy: dict = defaultdict(lambda: [Decimal(0), Decimal(0)])
            for _, _, ccy, d, c in ls:
                per_ccy[ccy][0] += Decimal(d or 0)
                per_ccy[ccy][1] += Decimal(c or 0)
            if len(ls) < 2 or any(d != c for d, c in per_ccy.values()):
                rep.unbalanced.append({"reference": e.reference, "kind": e.kind})
            if e.seal is None:
                rep.legacy_unsealed += 1
            elif ledger_seal.check(e.seal, e.id, e.reference, e.kind, e.reverses_entry_id, ls, e.seal_version):
                rep.sealed_ok += 1
            else:
                rep.tampered.append({"reference": e.reference, "kind": e.kind,
                                     "postedAt": e.posted_at.isoformat() if e.posted_at else None})
        last = ids[-1]
        if max_entries and rep.entries_checked >= max_entries:
            break

    for label, sql in (
        ("account_vs_lines", """
            SELECT a.code, a.currency, a.balance,
                   CASE WHEN a.type IN ('asset','expense')
                        THEN COALESCE(sum(l.debit - l.credit), 0) ELSE COALESCE(sum(l.credit - l.debit), 0) END AS lines
            FROM ledger_accounts a LEFT JOIN journal_lines l ON l.account_id = a.id
            GROUP BY a.id HAVING a.balance <> CASE WHEN a.type IN ('asset','expense')
                 THEN COALESCE(sum(l.debit - l.credit), 0) ELSE COALESCE(sum(l.credit - l.debit), 0) END"""),
        ("wallet_vs_account", """
            SELECT a.code, a.currency, a.balance, w.balance AS lines
            FROM ledger_accounts a JOIN wallet_cards w ON w.id = a.wallet_card_id WHERE w.balance <> a.balance"""),
        ("merchant_vs_account", """
            SELECT a.code, a.currency, a.balance, m.wallet_balance AS lines
            FROM ledger_accounts a JOIN merchants m ON m.id = a.merchant_id WHERE m.wallet_balance <> a.balance"""),
    ):
        for r in (await db.execute(text(sql))).all():
            rep.projection_mismatches.append({"check": label, "account": r.code, "currency": r.currency,
                                              "balance": str(r.balance), "expected": str(r.lines)})
    return rep
