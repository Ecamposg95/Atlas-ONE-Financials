"""cuentas de control fuera del Disponible (L3-4)

Revision ID: 20261215_01
Revises: 20261214_03
Create Date: 2026-12-15

Agrega `financial_accounts.counts_as_available` (default true). En false, la
cuenta es de control (puente o por identificar): sigue en la balanza y el
balance, pero no suma al Disponible. No toca saldos ni pólizas.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261215_01"
down_revision = "20261214_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("financial_accounts") as batch:
        batch.add_column(sa.Column("counts_as_available", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("financial_accounts") as batch:
        batch.drop_column("counts_as_available")
