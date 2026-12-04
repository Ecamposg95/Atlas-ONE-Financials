"""novedades vistas por usuario (R3-16)

Revision ID: 20261207_03
Revises: 20261130_03
Create Date: 2026-12-07

- ``users.last_seen_release``: fecha de la nota de ``novedades/`` más reciente que el usuario ya vio. Nulo = no
  ha visto ninguna; la app le enseña las novedades la primera vez.

No toca pólizas, movimientos ni saldos.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261207_03"
down_revision = "20261130_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("last_seen_release", sa.Date(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("last_seen_release")
