"""CFDI recibido y renglones del gasto (puntos 3 y 4 de La Fe)

Revision ID: 20261219_01
Revises: 20261218_02
Create Date: 2026-12-19

- `expenses`: datos de la factura recibida (UUID, RFC del emisor, serie,
  folio, fecha y total). En PostgreSQL, índice único parcial: un UUID no se
  repite entre gastos vivos de la misma empresa.
- Tabla `expense_lines`: renglones de un gasto repartido entre categorías,
  unidades o proyectos. Los gastos existentes no tienen renglones y se
  comportan igual que antes.

No toca movimientos, pólizas ni saldos.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261219_01"
down_revision = "20261218_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("expenses", sa.Column("cfdi_uuid", sa.String(36), nullable=True))
    op.add_column("expenses", sa.Column("cfdi_issuer_rfc", sa.String(13), nullable=True))
    op.add_column("expenses", sa.Column("cfdi_series", sa.String(25), nullable=True))
    op.add_column("expenses", sa.Column("cfdi_folio", sa.String(40), nullable=True))
    op.add_column("expenses", sa.Column("cfdi_date", sa.DateTime(timezone=False), nullable=True))
    op.add_column("expenses", sa.Column("cfdi_total", sa.Numeric(14, 2), nullable=True))
    op.create_index("ix_expenses_cfdi_uuid", "expenses", ["cfdi_uuid"])
    if op.get_context().dialect.name == "postgresql":
        op.create_index(
            "uq_expenses_org_cfdi_uuid_vivo",
            "expenses",
            ["organization_id", sa.text("upper(cfdi_uuid)")],
            unique=True,
            postgresql_where=sa.text("cfdi_uuid IS NOT NULL AND status <> 'CANCELLED'"),
        )

    op.create_table(
        "expense_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("expense_id", sa.String(36), sa.ForeignKey("expenses.id"), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("subtotal", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("tax_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("category_id", sa.String(36), sa.ForeignKey("categories.id"), nullable=False),
        sa.Column("business_unit_id", sa.String(36), sa.ForeignKey("business_units.id"), nullable=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id"), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_expense_lines_organization_id", "expense_lines", ["organization_id"])
    op.create_index("ix_expense_lines_expense_id", "expense_lines", ["expense_id"])
    op.create_index("ix_expense_lines_business_unit_id", "expense_lines", ["business_unit_id"])
    op.create_index("ix_expense_lines_project_id", "expense_lines", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_expense_lines_project_id", table_name="expense_lines")
    op.drop_index("ix_expense_lines_business_unit_id", table_name="expense_lines")
    op.drop_index("ix_expense_lines_expense_id", table_name="expense_lines")
    op.drop_index("ix_expense_lines_organization_id", table_name="expense_lines")
    op.drop_table("expense_lines")
    if op.get_context().dialect.name == "postgresql":
        op.drop_index("uq_expenses_org_cfdi_uuid_vivo", table_name="expenses")
    op.drop_index("ix_expenses_cfdi_uuid", table_name="expenses")
    for column in ("cfdi_total", "cfdi_date", "cfdi_folio", "cfdi_series", "cfdi_issuer_rfc", "cfdi_uuid"):
        op.drop_column("expenses", column)
