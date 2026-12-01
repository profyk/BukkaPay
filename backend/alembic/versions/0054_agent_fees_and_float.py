"""Cash agents earn on every customer: R10 / P10 fee on cash-in and cash-out (split 50/50 agent / BukkaPay),
and agents can top up their float by bank deposit (merchant transaction type 'deposit'). Additive; fee rules
are only added where no active rule exists for that product, country and currency.

Revision ID: 0054_agent_fees_and_float
Revises: 0053_multicurrency_payment_links
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0054_agent_fees_and_float'
down_revision: Union[str, None] = '0053_multicurrency_payment_links'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FEES = [("cash_in", "ZA", "ZAR", "10.00"), ("cash_out", "ZA", "ZAR", "10.00"),
        ("cash_in", "BW", "BWP", "10.00"), ("cash_out", "BW", "BWP", "10.00")]


def upgrade() -> None:
    op.execute("ALTER TYPE merchant_transaction_type ADD VALUE IF NOT EXISTS 'deposit'")
    op.add_column("agents", sa.Column("agent_type", sa.String(20), nullable=False, server_default="sme"))
    bind = op.get_bind()
    for product, cc, ccy, fixed in FEES:
        bind.execute(sa.text(
            "INSERT INTO fee_schedules (id, product, country_code, currency, percentage, fixed, priority, active, "
            "created_at, updated_at) SELECT gen_random_uuid(), CAST(:p AS varchar), CAST(:cc AS varchar), "
            "CAST(:ccy AS varchar), 0, CAST(:fixed AS numeric), 0, true, now(), now() "
            "WHERE EXISTS (SELECT 1 FROM countries WHERE code = CAST(:cc AS varchar)) "
            "AND EXISTS (SELECT 1 FROM currencies WHERE code = CAST(:ccy AS varchar)) "
            "AND NOT EXISTS (SELECT 1 FROM fee_schedules WHERE product = CAST(:p AS varchar) "
            "AND country_code = CAST(:cc AS varchar) AND currency = CAST(:ccy AS varchar) AND active)"),
            {"p": product, "cc": cc, "ccy": ccy, "fixed": fixed})


def downgrade() -> None:
    pass  # enum values and pricing data stay (admin edits are never undone)
