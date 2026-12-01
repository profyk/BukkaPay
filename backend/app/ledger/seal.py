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
"""

from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal
from functools import lru_cache

from app.core.config import get_settings

VERSION = 1


@lru_cache
def _key() -> bytes:
    s = get_settings()
    explicit = getattr(s, "ledger_seal_key", None)
    if explicit:
        return explicit.encode()
    base = (s.secret_key or "bukkapay-dev-insecure").encode()
    return hmac.new(base, b"bukkapay-ledger-seal-v1", hashlib.sha256).digest()


def _amt(v) -> str:
    return f"{Decimal(v or 0):.2f}"


def canonical(entry_id, reference: str, kind: str, reverses_entry_id, lines: list[tuple]) -> bytes:
    """lines: (line_no, account_id, currency, debit, credit)."""
    body = {
        "v": VERSION, "id": str(entry_id), "ref": reference, "kind": kind,
        "rev": str(reverses_entry_id) if reverses_entry_id else None,
        "lines": [[int(n), str(a), c, _amt(d), _amt(cr)] for n, a, c, d, cr in sorted(lines, key=lambda x: x[0])],
    }
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode()


def sign(entry_id, reference: str, kind: str, reverses_entry_id, lines: list[tuple]) -> str:
    return hmac.new(_key(), canonical(entry_id, reference, kind, reverses_entry_id, lines), hashlib.sha256).hexdigest()


def check(seal: str | None, entry_id, reference: str, kind: str, reverses_entry_id, lines: list[tuple]) -> bool:
    if not seal:
        return False
    return hmac.compare_digest(seal, sign(entry_id, reference, kind, reverses_entry_id, lines))
