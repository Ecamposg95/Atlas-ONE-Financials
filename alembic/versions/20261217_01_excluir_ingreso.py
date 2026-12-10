"""excluir un ingreso suelto de ventas (punto 12 de La Fe)

Revision ID: 20261217_01
Revises: 20261216_01
Create Date: 2026-12-17

Agrega `incomes.exclude_from_revenue` (default false) y `incomes.exclude_reason`.
Es una etiqueta de reporte, como `projects.exclude_from_revenue`: no toca
saldos ni pólizas.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261217_01"
down_revision = "20261216_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("incomes") as batch:
        batch.add_column(sa.Column("exclude_from_revenue", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("exclude_reason", sa.String(length=500), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("incomes") as batch:
        batch.drop_column("exclude_reason")
        batch.drop_column("exclude_from_revenue")
