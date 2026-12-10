"""quién reabre meses y ejercicios (punto 8 de La Fe)

Revision ID: 20261216_01
Revises: 20261215_03
Create Date: 2026-12-16

Agrega `organization_members.can_reopen_periods` (default false). Si en una
empresa nadie la tiene, reabre cualquier rol contable, como hasta ahora. En
cuanto alguien la tiene, sólo reabren quienes la tengan (y un rol contable).
No toca saldos ni pólizas.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261216_01"
down_revision = "20261215_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("organization_members") as batch:
        batch.add_column(sa.Column("can_reopen_periods", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("organization_members") as batch:
        batch.drop_column("can_reopen_periods")
