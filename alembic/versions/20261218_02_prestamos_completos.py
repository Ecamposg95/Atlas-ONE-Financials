"""Préstamos completos (L4-7): IVA de intereses y seguro configurables

Revision ID: 20261218_02
Revises: 20261217_01
Create Date: 2026-12-18

- `loans`: folio del contrato, modo de IVA de intereses (NONE | ON_INTEREST)
  con su tasa, modo de seguro (NONE | EXPENSE | PREPAID) y seguro por cuota,
  motivo de cancelación. Los préstamos existentes quedan en NONE: se comportan
  igual que antes.
- `loan_payments`: número de cuota, IVA del interés, seguro, modo de seguro,
  estado (ACTIVE | REVERSED) y datos del reverso. Lo ya pagado queda en 0.
- Tabla `loan_insurance_accruals`: devengo mensual del seguro anticipado.
- Cuentas 1350 «Pagos anticipados» (ASSET, SAT 109.01) y 5920 «Seguros»
  (EXPENSE, SAT 601.48) en cada empresa que no las tenga.

No toca movimientos, pólizas ni saldos.
"""

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "20261218_02"
# Al integrar va después de 20261218_01 (comisión con IVA editable).
down_revision = "20261217_01"
branch_labels = None
depends_on = None

NEW_ACCOUNTS = (
    ("1350", "Pagos anticipados", "ASSET", "1000", "109.01"),
    ("5920", "Seguros", "EXPENSE", "5000", "601.48"),
)


def upgrade() -> None:
    op.add_column("loans", sa.Column("contract_folio", sa.String(100), nullable=True))
    op.add_column("loans", sa.Column("interest_vat_mode", sa.String(20), nullable=False, server_default="NONE"))
    op.add_column(
        "loans", sa.Column("interest_vat_rate", sa.Numeric(5, 4), nullable=False, server_default="0.16")
    )
    op.add_column("loans", sa.Column("insurance_mode", sa.String(20), nullable=False, server_default="NONE"))
    op.add_column("loans", sa.Column("insurance_amount", sa.Numeric(14, 2), nullable=False, server_default="0"))
    op.add_column("loans", sa.Column("cancel_reason", sa.String(500), nullable=True))

    op.add_column("loan_payments", sa.Column("installment_number", sa.Integer(), nullable=True))
    op.add_column("loan_payments", sa.Column("interest_vat", sa.Numeric(14, 2), nullable=False, server_default="0"))
    op.add_column("loan_payments", sa.Column("insurance", sa.Numeric(14, 2), nullable=False, server_default="0"))
    op.add_column(
        "loan_payments", sa.Column("insurance_mode", sa.String(20), nullable=False, server_default="NONE")
    )
    op.add_column("loan_payments", sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"))
    op.add_column("loan_payments", sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "loan_payments", sa.Column("reversed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True)
    )
    op.add_column("loan_payments", sa.Column("reversal_reason", sa.String(500), nullable=True))

    op.create_table(
        "loan_insurance_accruals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
        sa.Column("loan_id", sa.String(36), sa.ForeignKey("loans.id"), nullable=False, index=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id"), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("loan_id", "year", "month", name="uq_loan_insurance_accrual_month"),
    )

    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    for code, name, kind, parent_code, sat in NEW_ACCOUNTS:
        organizations = bind.execute(
            sa.text(
                "SELECT o.id FROM organizations o WHERE NOT EXISTS "
                "(SELECT 1 FROM accounts a WHERE a.organization_id = o.id AND a.code = :code)"
            ),
            {"code": code},
        ).fetchall()
        for (organization_id,) in organizations:
            parent_id = bind.execute(
                sa.text("SELECT id FROM accounts WHERE organization_id = :org AND code = :parent"),
                {"org": organization_id, "parent": parent_code},
            ).scalar()
            bind.execute(
                sa.text(
                    "INSERT INTO accounts (id, organization_id, code, name, type, parent_id, active, system, "
                    "sat_code, created_at, updated_at) VALUES (:id, :org, :code, :name, :type, :parent, :active, "
                    ":system, :sat, :now, :now)"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "org": organization_id,
                    "code": code,
                    "name": name,
                    "type": kind,
                    "parent": parent_id,
                    "active": True,
                    "system": True,
                    "sat": sat,
                    "now": now,
                },
            )


def downgrade() -> None:
    bind = op.get_bind()
    for code, *_ in NEW_ACCOUNTS:
        bind.execute(
            sa.text(
                "DELETE FROM accounts WHERE code = :code AND system = :system AND NOT EXISTS "
                "(SELECT 1 FROM journal_entry_lines l WHERE l.account_id = accounts.id)"
            ),
            {"code": code, "system": True},
        )
    op.drop_table("loan_insurance_accruals")
    for column in (
        "reversal_reason",
        "reversed_by",
        "reversed_at",
        "status",
        "insurance_mode",
        "insurance",
        "interest_vat",
        "installment_number",
    ):
        op.drop_column("loan_payments", column)
    for column in (
        "cancel_reason",
        "insurance_amount",
        "insurance_mode",
        "interest_vat_rate",
        "interest_vat_mode",
        "contract_folio",
    ):
        op.drop_column("loans", column)
