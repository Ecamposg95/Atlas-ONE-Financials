"""póliza reemitida al corregir lo pagado o cobrado (R3-02, G-núcleo)

Revision ID: 20261207_01
Revises: 20261130_03
Create Date: 2026-12-07

- ``journal_entries.correction_of_id``: en la póliza que se reemite al
  corregir fecha, monto, cuenta o concepto de un gasto pagado o un ingreso
  cobrado, apunta a la póliza original que se revirtió. Nulo en todas las
  demás. Liga la historia sin editar ni borrar nada (invariantes 11 y 17).

No toca pólizas, movimientos ni saldos existentes.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261207_01"
down_revision = "20261130_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("journal_entries") as batch:
        batch.add_column(sa.Column("correction_of_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(
            "fk_journal_entries_correction_of_id",
            "journal_entries",
            ["correction_of_id"],
            ["id"],
        )
        batch.create_index("ix_journal_entries_correction_of_id", ["correction_of_id"])


def downgrade() -> None:
    with op.batch_alter_table("journal_entries") as batch:
        batch.drop_index("ix_journal_entries_correction_of_id")
        batch.drop_constraint("fk_journal_entries_correction_of_id", type_="foreignkey")
        batch.drop_column("correction_of_id")
