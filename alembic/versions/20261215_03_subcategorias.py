"""subcategorías de un nivel (L3-5, lote E1)

Revision ID: 20261215_03
Revises: 20261214_03
Create Date: 2026-12-15

- ``categories.parent_id``: la categoría padre de una subcategoría. Nullable:
  todas las categorías existentes quedan como de primer nivel y nada cambia
  hasta que La Fe dé de alta una subcategoría.

No toca pólizas, movimientos ni saldos: la subcategoría sólo agrupa; la cuenta
contable sigue en ``categories.account_code``.

Nota de integración: en el worktree del lote E1 esta revisión cuelga de
``20261214_03`` para poder probarse sola; el orden reservado (§6 del backlog)
la pone después de ``20261215_02`` (lote NP). Al integrar, cambiar
``down_revision`` a ``20261215_02``.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261215_03"
down_revision = "20261214_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("categories") as batch:
        batch.add_column(sa.Column("parent_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key("fk_categories_parent_id", "categories", ["parent_id"], ["id"])
        batch.create_index("ix_categories_parent_id", ["parent_id"])


def downgrade() -> None:
    with op.batch_alter_table("categories") as batch:
        batch.drop_index("ix_categories_parent_id")
        batch.drop_constraint("fk_categories_parent_id", type_="foreignkey")
        batch.drop_column("parent_id")
