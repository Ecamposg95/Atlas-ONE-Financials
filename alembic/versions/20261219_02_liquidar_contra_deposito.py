"""Liquidar contra un movimiento que ya está en el banco (NP4)

Revision ID: 20261219_02
Revises: 20261218_02
Create Date: 2026-12-19

Agrega a `processor_settlements` la liga con el movimiento bancario que ya
existía (`linked_transaction_id`, `link_kind`), la venta duplicada que se
canceló (`cancelled_income_id`), el motivo y la venta reemitida si la
liquidación se cancela (`restored_income_id`). Todo nullable: las
liquidaciones existentes crearon su propio traspaso y quedan igual.

Al integrar con 20261219_01 (otro lote), `down_revision` pasa a "20261219_01".
"""

import sqlalchemy as sa
from alembic import op

revision = "20261219_02"
down_revision = "20261218_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("processor_settlements") as batch:
        batch.add_column(sa.Column("linked_transaction_id", sa.String(36), nullable=True))
        batch.add_column(sa.Column("link_kind", sa.String(30), nullable=True))
        batch.add_column(sa.Column("cancelled_income_id", sa.String(36), nullable=True))
        batch.add_column(sa.Column("link_reason", sa.String(500), nullable=True))
        batch.add_column(sa.Column("restored_income_id", sa.String(36), nullable=True))
        batch.create_foreign_key(
            "fk_processor_settlements_linked_transaction",
            "financial_transactions",
            ["linked_transaction_id"],
            ["id"],
        )
        batch.create_foreign_key(
            "fk_processor_settlements_cancelled_income", "incomes", ["cancelled_income_id"], ["id"]
        )
        batch.create_foreign_key(
            "fk_processor_settlements_restored_income", "incomes", ["restored_income_id"], ["id"]
        )
    op.create_index(
        "ix_processor_settlements_linked_transaction_id", "processor_settlements", ["linked_transaction_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_processor_settlements_linked_transaction_id", table_name="processor_settlements")
    with op.batch_alter_table("processor_settlements") as batch:
        batch.drop_constraint("fk_processor_settlements_restored_income", type_="foreignkey")
        batch.drop_constraint("fk_processor_settlements_cancelled_income", type_="foreignkey")
        batch.drop_constraint("fk_processor_settlements_linked_transaction", type_="foreignkey")
        batch.drop_column("restored_income_id")
        batch.drop_column("link_reason")
        batch.drop_column("cancelled_income_id")
        batch.drop_column("link_kind")
        batch.drop_column("linked_transaction_id")
