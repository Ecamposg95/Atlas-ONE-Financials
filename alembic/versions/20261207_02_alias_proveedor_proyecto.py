"""otros nombres de proveedores y proyectos; folio de la cuenta por pagar (R3-06)

Revision ID: 20261207_02
Revises: 20261130_03
Create Date: 2026-12-07

- ``vendors.aliases`` y ``projects.aliases``: lista JSON de otros nombres con
  que aparecen en los archivos ("VNSA", "Vnsa Móvil"). El importador los
  compara normalizados. Default ``[]``.
- ``payables.reference``: folio de la factura del proveedor, con índice
  (empresa, proveedor, folio) para que el importador de cuentas por pagar
  detecte duplicados.

No toca pólizas, movimientos ni saldos.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261207_02"
down_revision = "20261207_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("vendors") as batch:
        batch.add_column(sa.Column("aliases", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("aliases", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("payables") as batch:
        batch.add_column(sa.Column("reference", sa.String(length=100), nullable=True))
    op.create_index(
        "ix_payables_org_vendor_reference", "payables", ["organization_id", "vendor_id", "reference"]
    )


def downgrade() -> None:
    op.drop_index("ix_payables_org_vendor_reference", table_name="payables")
    with op.batch_alter_table("payables") as batch:
        batch.drop_column("reference")
    with op.batch_alter_table("projects") as batch:
        batch.drop_column("aliases")
    with op.batch_alter_table("vendors") as batch:
        batch.drop_column("aliases")
