"""proyecto fuera de los ingresos (R3-12)

Revision ID: 20261214_02
Revises: 20261214_01
Create Date: 2026-12-14

- ``projects.exclude_from_revenue``: el proyecto no cuenta como venta en el
  estado de resultados, Inicio ni la serie de ventas (dinero de paso, un
  proyecto de terceros). Default ``false``: nada cambia hasta que alguien lo
  marque.

No toca pólizas, movimientos ni saldos.

Nota de integración: en el worktree del lote R2+R3 esta revisión cuelga de
``20261207_03`` para poder probarse sola; el orden reservado (§6 del backlog)
la pone después de ``20261214_01`` (lote C). Al integrar, cambiar
``down_revision`` a ``20261214_01``.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261214_02"
down_revision = "20261207_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("exclude_from_revenue", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("exclude_from_revenue")
