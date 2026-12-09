"""Tamper seal for the ledger.

Every journal entry is sealed when it is posted: an HMAC-SHA256 over the
entry (id, reference, kind, reversal link) and all of its lines (account,
currency, debit, credit), keyed with a secret only the API and worker hold
(LEDGER_SEAL_KEY, or a key derived from SECRET_KEY). The database already
refuses UPDATE / DELETE on journal tables and refuses new entries without a
seal, but someone with raw database access could still disable triggers and
insert or edit rows. They cannot produce a valid seal without the key, so
`app.ledger.integrity.verify` finds every forged or altered entry.

Entries posted before sealing existed (seal IS NULL, before the cut-over) are
reported as `legacy`, never as valid.

Key versions (journal_entries.seal_version), so the key can be introduced without breaking old seals:
    1  sealed with the key in use before a dedicated LEDGER_SEAL_KEY existed (derived from SECRET_KEY; in
       environments that already had LEDGER_SEAL_KEY, that key) — verified with either
    2  sealed with the dedicated LEDGER_SEAL_KEY — verified with that key only
New entries get version 2 as soon as LEDGER_SEAL_KEY is set. Never change LEDGER_SEAL_KEY afterwards.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal
from functools import lru_cache

from app.core.config import get_settings

FORMAT = 1  # the canonical body below ("v")
VERSION = FORMAT  # kept for callers that read it; the stored version is key_version()


@lru_cache
def _derived_key() -> bytes:
    base = (get_settings().secret_key or "bukkapay-dev-insecure").encode()
    return hmac.new(base, b"bukkapay-ledger-seal-v1", hashlib.sha256).digest()


def _explicit_key() -> bytes | None:
    explicit = getattr(get_settings(), "ledger_seal_key", None)
    return explicit.encode() if explicit else None


def key_version() -> int:
    """The version new seals are made with: 2 once a dedicated LEDGER_SEAL_KEY is set."""
    return 2 if _explicit_key() else 1


def _key() -> bytes:
    return _explicit_key() or _derived_key()


def _amt(v) -> str:
    return f"{Decimal(v or 0):.2f}"


def canonical(entry_id, reference: str, kind: str, reverses_entry_id, lines: list[tuple]) -> bytes:
    """lines: (line_no, account_id, currency, debit, credit)."""
    body = {
        "v": FORMAT, "id": str(entry_id), "ref": reference, "kind": kind,
        "rev": str(reverses_entry_id) if reverses_entry_id else None,
        "lines": [[int(n), str(a), c, _amt(d), _amt(cr)] for n, a, c, d, cr in sorted(lines, key=lambda x: x[0])],
    }
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode()


def _mac(key: bytes, entry_id, reference: str, kind: str, reverses_entry_id, lines: list[tuple]) -> str:
    return hmac.new(key, canonical(entry_id, reference, kind, reverses_entry_id, lines), hashlib.sha256).hexdigest()


def sign(entry_id, reference: str, kind: str, reverses_entry_id, lines: list[tuple]) -> str:
    """Seal with the current key (store key_version() alongside it)."""
    return _mac(_key(), entry_id, reference, kind, reverses_entry_id, lines)


def check(seal: str | None, entry_id, reference: str, kind: str, reverses_entry_id, lines: list[tuple],
          version: int | None = 1) -> bool:
    if not seal:
        return False
    explicit = _explicit_key()
    if version == 2:
        keys = [explicit] if explicit else []  # a v2 seal without the key can't be verified: report it, don't pass it
    else:
        keys = [_derived_key()] + ([explicit] if explicit else [])
    return any(hmac.compare_digest(seal, _mac(k, entry_id, reference, kind, reverses_entry_id, lines)) for k in keys)
