"""IVA de la comisión del procesador, por omisión por procesador (NP3b)

Revision ID: 20261218_01
Revises: 20261217_01
Create Date: 2026-12-18

Agrega `financial_accounts.fee_tax_rate` (0 por omisión = «sin desglose», como
hasta ahora). Cada liquidación elige su tratamiento al registrarse; lo ya
asentado no cambia.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261218_01"
down_revision = "20261217_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("financial_accounts") as batch:
        batch.add_column(sa.Column("fee_tax_rate", sa.Numeric(5, 4), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("financial_accounts") as batch:
        batch.drop_column("fee_tax_rate")
