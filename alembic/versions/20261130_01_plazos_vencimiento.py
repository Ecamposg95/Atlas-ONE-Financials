"""plazo de vencimiento en recurrentes y anticipación de "por vencer" (R2·HU-09.c, .d)

Revision ID: 20261130_01
Revises: 20261127_01
Create Date: 2026-11-30

- ``recurring_rules.due_days``: días después del día de la regla en que vence
  lo que genera. Nulo = sin plazo (el borrador sigue siendo un gasto o ingreso
  pendiente, como hasta hoy).
- ``organizations.due_soon_days``: cuántos días hacia adelante cuenta "por
  vencer". Nulo = la semana en curso, como hasta hoy.

No toca pólizas, movimientos ni saldos.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261130_01"
down_revision = "20261127_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("recurring_rules") as batch:
        batch.add_column(sa.Column("due_days", sa.Integer(), nullable=True))
    with op.batch_alter_table("organizations") as batch:
        batch.add_column(sa.Column("due_soon_days", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("organizations") as batch:
        batch.drop_column("due_soon_days")
    with op.batch_alter_table("recurring_rules") as batch:
        batch.drop_column("due_days")
