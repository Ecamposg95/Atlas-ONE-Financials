"""la conciliación crea traspasos y liquidaciones desde el renglón (R3-14)

Revision ID: 20261214_01
Revises: 20261207_03
Create Date: 2026-12-14

- ``bank_statement_lines.resolution``: cómo se resolvió un renglón ligado. MATCH = se ligó con movimientos que ya
  existían; TRANSFER = el renglón creó un traspaso; SETTLEMENT = el renglón creó una liquidación de procesador.
- ``source_type`` / ``source_id``: la operación que el renglón creó (``transfer`` + grupo del traspaso, o
  ``settlement`` + id de la liquidación). Deshacer el renglón la revierte con pólizas espejo.

Los renglones ya ligados quedan como MATCH. No toca pólizas, movimientos ni saldos.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261214_01"
down_revision = "20261207_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("bank_statement_lines") as batch:
        batch.add_column(sa.Column("resolution", sa.String(20), nullable=True))
        batch.add_column(sa.Column("source_type", sa.String(30), nullable=True))
        batch.add_column(sa.Column("source_id", sa.String(36), nullable=True))
    op.execute("UPDATE bank_statement_lines SET resolution = 'MATCH' WHERE status = 'MATCHED'")


def downgrade() -> None:
    with op.batch_alter_table("bank_statement_lines") as batch:
        batch.drop_column("source_id")
        batch.drop_column("source_type")
        batch.drop_column("resolution")
