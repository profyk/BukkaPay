"""Sponsor-bank rail (ISO 20022): bank_accounts, bank_payment_files, bank_file_imports, payouts.bank_file_id.
Additive; RLS on. Nothing is used until BANK_RAIL_COUNTRIES is set and a payouts bank account is added.

Revision ID: 0077_bank_rail
Revises: 0076_pos_connect
Create Date: 2026-12-08
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0077_bank_rail'
down_revision: Union[str, None] = '0076_pos_connect'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)
GEN = sa.text("gen_random_uuid()")
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "bank_accounts",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("custodian_id", UUID, sa.ForeignKey("custodians.id"), nullable=False),
        sa.Column("purpose", sa.String(14), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("account_name", sa.Text(), nullable=False),
        sa.Column("account_number", sa.String(40), nullable=False),
        sa.Column("bank_bic", sa.String(11)),
        sa.Column("branch_code", sa.String(20)),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.UniqueConstraint("account_number", "currency", name="uq_bank_account_number"),
        sa.CheckConstraint("purpose IN ('payouts', 'safeguarding', 'collections')", name="ck_bank_account_purpose"),
        sa.CheckConstraint("status IN ('active','inactive')", name="ck_bank_account_status"),
    )
    op.create_index("ix_bank_accounts_custodian_id", "bank_accounts", ["custodian_id"])
    op.create_table(
        "bank_payment_files",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("bank_account_id", UUID, sa.ForeignKey("bank_accounts.id"), nullable=False),
        sa.Column("message_id", sa.String(35), nullable=False, unique=True),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("payout_count", sa.Integer(), nullable=False),
        sa.Column("control_sum", sa.Numeric(18, 2), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="created"),
        sa.Column("xml", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("downloaded_at", TS),
        sa.Column("status_reported_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("status IN ('created', 'accepted', 'partially_accepted', 'rejected', 'completed')",
                           name="ck_bank_file_status"),
    )
    op.create_index("ix_bank_payment_files_bank_account_id", "bank_payment_files", ["bank_account_id"])
    op.create_table(
        "bank_file_imports",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("bank_account_id", UUID, sa.ForeignKey("bank_accounts.id")),
        sa.Column("message_id", sa.String(35)),
        sa.Column("sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("summary", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("imported_by", sa.String(120), nullable=False),
        sa.Column("statement_date", TS),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("kind IN ('pain002','camt053')", name="ck_bank_import_kind"),
    )
    op.add_column("payouts", sa.Column("bank_file_id", UUID, sa.ForeignKey("bank_payment_files.id")))
    op.create_index("ix_payouts_bank_file_id", "payouts", ["bank_file_id"])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_index("ix_payouts_bank_file_id", table_name="payouts")
    op.drop_column("payouts", "bank_file_id")
    op.drop_table("bank_file_imports")
    op.drop_index("ix_bank_payment_files_bank_account_id", table_name="bank_payment_files")
    op.drop_table("bank_payment_files")
    op.drop_index("ix_bank_accounts_custodian_id", table_name="bank_accounts")
    op.drop_table("bank_accounts")
