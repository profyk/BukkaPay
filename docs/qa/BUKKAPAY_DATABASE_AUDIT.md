# Database audit (checkpoint 1, 2026-12-04/05)

PostgreSQL on Supabase (pooler 6543), SQLAlchemy models + Alembic. Audit ran on local Postgres 18 databases
built from the models and from the migrations. **Production was not accessed.**

## Inventory

| Object | Count |
|---|---|
| Tables | 159 |
| Migrations | 67 (`0001_core_users_wallets` … `0067_fk_lookup_indexes`), linear |
| Indexes | 432 (+10 added) |
| Foreign keys | 280 |
| Check constraints | 174 |
| Triggers (non-internal) | 18 — ledger guards (balances only via postings, append-only journal, balanced lines), admin guard |
| Functions | 11 — incl. `bukkapay_enable_rls()` |

## Integrity controls (verified)

- Money columns `NUMERIC(14,2)`/ledger amounts, Decimal in code; check constraints on positive amounts, statuses,
  enums; unique provider references (`uq_funding_provider_ref`), unique webhook event ids, unique idempotency keys.
- Balances and campaign escrow can only change through ledger postings (trigger raises otherwise).
- Journal append-only; HMAC seal per entry.
- RLS on every table, no API-role grants (`tests/test_rls.py`).
- Whole-ledger invariants hold (13 checks) — [PAYMENT_AND_LEDGER](BUKKAPAY_PAYMENT_AND_LEDGER_AUDIT.md).

## Findings

| # | Finding | Action |
|---|---|---|
| D1 | 123 single-column foreign keys without an index; 10 back real lookups (a wallet's transfers, card holds, payouts, top-ups, withdrawals, marketplace orders, card disputes) | **Fixed**: migration `0067_fk_lookup_indexes` (`CREATE INDEX IF NOT EXISTS`, reversible) + `app/models/perf_indexes.py`; rehearsed up → down → up |
| D2 | The remaining unindexed FKs mostly point at journal entries (append-only, looked up by own id) or small admin tables | Left as is (documented in `perf_indexes.py`) |
| D3 | Migration 0063 had a bind-type bug that would have failed the production deploy | **Fixed** before release (rehearsal) |
| D4 | `account_fee_charges` table exists but nothing writes to it (retired customer-plans feature) | Documented; endpoint fixed so it no longer 500s |
| D5 | Postgres enum values can't be dropped: 0066's `paynow` payment method stays on downgrade | Documented in the migration |

## Migration safety rules (in force)

Additive only (new tables/columns/indexes, data inserts guarded by `NOT EXISTS`), each ends with `rls.ENABLE`,
rehearsed upgrade → downgrade → upgrade with a schema diff against the models before pushing (main auto-deploys
and migrates). No destructive migration was written or run.

## Not verified

- Production row counts, bloat, slow queries (`pg_stat_statements`), orphaned rows — needs read access.
  Suggested first checks with a read-only user: `backend/scripts/check_ledger_invariants.py`, then orphan queries
  per FK with `ON DELETE SET NULL`.
