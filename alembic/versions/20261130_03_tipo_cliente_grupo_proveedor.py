"""cliente Particular o Empresa y grupo de proveedores (R2·HU-18.a, HU-08.b)

Revision ID: 20261130_03
Revises: 20261130_01
Create Date: 2026-11-30

- ``customers.person_type``: ``INDIVIDUAL`` (Particular, persona física) o
  ``COMPANY`` (Empresa, persona moral). Los clientes existentes se infieren del
  RFC: 12 caracteres = Empresa, 13 = Particular (el genérico XAXX010101000 y el
  de extranjero XEXX010101000 tienen 13, quedan como Particular). Sin RFC queda
  nulo: "sin definir" hasta que alguien lo elija al editar.
- ``vendors.group_name``: etiqueta libre del grupo del proveedor
  ("Laboratorios de referencia"). Nulo = sin grupo.

No toca pólizas, movimientos ni saldos.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261130_03"
down_revision = "20261130_01"
branch_labels = None
depends_on = None

# 12 caracteres = persona moral (Empresa); 13 = persona física (Particular).
BACKFILL_SQL = (
    "UPDATE customers SET person_type = CASE "
    "WHEN length(trim(tax_id)) = 12 THEN 'COMPANY' "
    "WHEN length(trim(tax_id)) = 13 THEN 'INDIVIDUAL' END "
    "WHERE tax_id IS NOT NULL AND person_type IS NULL"
)


def upgrade() -> None:
    with op.batch_alter_table("customers") as batch:
        batch.add_column(sa.Column("person_type", sa.String(length=12), nullable=True))
    with op.batch_alter_table("vendors") as batch:
        batch.add_column(sa.Column("group_name", sa.String(length=80), nullable=True))
    op.execute(BACKFILL_SQL)
    op.create_index("ix_vendors_org_group", "vendors", ["organization_id", "group_name"])


def downgrade() -> None:
    op.drop_index("ix_vendors_org_group", table_name="vendors")
    with op.batch_alter_table("vendors") as batch:
        batch.drop_column("group_name")
    with op.batch_alter_table("customers") as batch:
        batch.drop_column("person_type")
