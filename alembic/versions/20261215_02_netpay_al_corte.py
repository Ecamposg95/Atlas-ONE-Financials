"""NetPay al corte y comisiones bancarias (L3-3, L3-6)

Revision ID: 20261215_02
Revises: 20261214_03
Create Date: 2026-12-15

- Tabla `processor_cutoff_closes`: el cierre de un procesador a la fecha de
  corte (lo anterior al corte ya está en la apertura de los bancos).
- Cuenta 5910 «Comisiones bancarias» (EXPENSE, hija de 5000, SAT 701.10) en
  cada empresa que no la tenga. Si una empresa ya usa el 5910 para otra cosa,
  se respeta su cuenta.
- Categoría de gasto «Comisiones bancarias» en 5910.
- La categoría «Comisiones de terminal» (la comisión de NetPay) pasa de 5700
  a 5910 **hacia adelante**, sólo donde el 5910 es de gastos. Las pólizas ya
  asentadas no se reescriben (invariante 17).

No toca movimientos ni saldos.
"""

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "20261215_02"
# El lote D crea 20261215_01 desde 20261214_03. Al integrar las dos ramas,
# este down_revision se ajusta a "20261215_01" para mantener un solo head.
down_revision = "20261214_03"
branch_labels = None
depends_on = None

CODE = "5910"
NAME = "Comisiones bancarias"
SAT_CODE = "701.10"
BANK_FEES_CATEGORY = "Comisiones bancarias"
TERMINAL_FEES_CATEGORY = "Comisiones de terminal"

# Sólo donde el 5910 es una cuenta de gastos viva: si la empresa lo usa para
# otra cosa, sus categorías se quedan como están.
USABLE = (
    "EXISTS (SELECT 1 FROM accounts a WHERE a.organization_id = {org} "
    "AND a.code = :code AND a.type = 'EXPENSE' AND a.active = :active)"
)


def upgrade() -> None:
    op.create_table(
        "processor_cutoff_closes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
        sa.Column(
            "processor_account_id",
            sa.String(36),
            sa.ForeignKey("financial_accounts.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("cutoff_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id"), nullable=False),
        sa.Column("transaction_id", sa.String(36), sa.ForeignKey("financial_transactions.id"), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reversal_reason", sa.String(500), nullable=True),
        sa.Column("reversal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    organizations = bind.execute(
        sa.text(
            "SELECT o.id FROM organizations o WHERE NOT EXISTS "
            "(SELECT 1 FROM accounts a WHERE a.organization_id = o.id AND a.code = :code)"
        ),
        {"code": CODE},
    ).fetchall()
    for (organization_id,) in organizations:
        parent_id = bind.execute(
            sa.text("SELECT id FROM accounts WHERE organization_id = :org AND code = '5000'"),
            {"org": organization_id},
        ).scalar()
        bind.execute(
            sa.text(
                "INSERT INTO accounts (id, organization_id, code, name, type, parent_id, active, system, sat_code, "
                "created_at, updated_at) VALUES (:id, :org, :code, :name, 'EXPENSE', :parent, :active, :system, "
                ":sat, :now, :now)"
            ),
            {
                "id": str(uuid.uuid4()),
                "org": organization_id,
                "code": CODE,
                "name": NAME,
                "parent": parent_id,
                "active": True,
                "system": True,
                "sat": SAT_CODE,
                "now": now,
            },
        )

    targets = bind.execute(
        sa.text(
            "SELECT o.id FROM organizations o WHERE "
            + USABLE.format(org="o.id")
            + " AND NOT EXISTS (SELECT 1 FROM categories c WHERE c.organization_id = o.id "
            "AND c.kind = 'EXPENSE' AND c.name = :name)"
        ),
        {"code": CODE, "active": True, "name": BANK_FEES_CATEGORY},
    ).fetchall()
    for (organization_id,) in targets:
        bind.execute(
            sa.text(
                "INSERT INTO categories (id, organization_id, name, kind, account_code, system, active, "
                "created_at, updated_at) VALUES (:id, :org, :name, 'EXPENSE', :code, :system, :active, :now, :now)"
            ),
            {
                "id": str(uuid.uuid4()),
                "org": organization_id,
                "name": BANK_FEES_CATEGORY,
                "code": CODE,
                "system": True,
                "active": True,
                "now": now,
            },
        )
    bind.execute(
        sa.text(
            "UPDATE categories SET account_code = :code, updated_at = :now "
            "WHERE name = :name AND kind = 'EXPENSE' AND account_code = '5700' AND "
            + USABLE.format(org="categories.organization_id")
        ),
        {"code": CODE, "name": TERMINAL_FEES_CATEGORY, "now": now, "active": True},
    )


def downgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    bind.execute(
        sa.text(
            "UPDATE categories SET account_code = '5700', updated_at = :now "
            "WHERE name = :name AND kind = 'EXPENSE' AND account_code = :code"
        ),
        {"code": CODE, "name": TERMINAL_FEES_CATEGORY, "now": now},
    )
    # La categoría y la cuenta sólo se borran si son del sistema y nadie las usó.
    bind.execute(
        sa.text(
            "DELETE FROM categories WHERE name = :name AND kind = 'EXPENSE' AND system = :system "
            "AND NOT EXISTS (SELECT 1 FROM expenses e WHERE e.category_id = categories.id) "
            "AND NOT EXISTS (SELECT 1 FROM payables p WHERE p.category_id = categories.id) "
            "AND NOT EXISTS (SELECT 1 FROM recurring_rules r WHERE r.category_id = categories.id)"
        ),
        {"name": BANK_FEES_CATEGORY, "system": True},
    )
    bind.execute(
        sa.text(
            "DELETE FROM accounts WHERE code = :code AND system = :system AND NOT EXISTS "
            "(SELECT 1 FROM journal_entry_lines l WHERE l.account_id = accounts.id)"
        ),
        {"code": CODE, "system": True},
    )
    op.drop_table("processor_cutoff_closes")
