"""cuenta 4300 Otros ingresos; el sobrante de caja deja de ser venta (R3-13)

Revision ID: 20261214_03
Revises: 20261214_02
Create Date: 2026-12-14

- Crea la cuenta 4300 «Otros ingresos» (REVENUE, hija de 4000, SAT 403.01) en
  cada empresa que no la tenga. Si una empresa ya usa el 4300 para otra cosa,
  se respeta su cuenta.
- La categoría de ingreso «Diferencias de caja» (el sobrante del corte) pasa de
  4100 Ventas a 4300 **hacia adelante**, sólo donde el 4300 es de ingresos. Las
  pólizas ya asentadas no se reescriben (invariante 17): quien quiera
  reclasificar lo pasado lo hace con una póliza de diario.

No toca movimientos ni saldos.
"""

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "20261214_03"
down_revision = "20261214_02"
branch_labels = None
depends_on = None

CODE = "4300"
NAME = "Otros ingresos"
SAT_CODE = "403.01"
CATEGORY = "Diferencias de caja"


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    organizations = bind.execute(
        sa.text(
            "SELECT o.id FROM organizations o WHERE NOT EXISTS "
            "(SELECT 1 FROM accounts a WHERE a.organization_id = o.id AND a.code = :code)"
        ),
        {"code": CODE},
    ).fetchall()
    for (organization_id,) in organizations:
        parent_id = bind.execute(
            sa.text("SELECT id FROM accounts WHERE organization_id = :org AND code = '4000'"),
            {"org": organization_id},
        ).scalar()
        bind.execute(
            sa.text(
                "INSERT INTO accounts (id, organization_id, code, name, type, parent_id, active, system, sat_code, "
                "created_at, updated_at) VALUES (:id, :org, :code, :name, 'REVENUE', :parent, :active, :system, "
                ":sat, :now, :now)"
            ),
            {
                "id": str(uuid.uuid4()),
                "org": organization_id,
                "code": CODE,
                "name": NAME,
                "parent": parent_id,
                "active": True,
                "system": True,
                "sat": SAT_CODE,
                "now": now,
            },
        )
    bind.execute(
        sa.text(
            "UPDATE categories SET account_code = :code, updated_at = :now "
            "WHERE name = :name AND kind = 'INCOME' AND account_code = '4100' AND EXISTS "
            "(SELECT 1 FROM accounts a WHERE a.organization_id = categories.organization_id "
            "AND a.code = :code AND a.type = 'REVENUE' AND a.active = :active)"
        ),
        {"code": CODE, "name": CATEGORY, "now": now, "active": True},
    )


def downgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    bind.execute(
        sa.text(
            "UPDATE categories SET account_code = '4100', updated_at = :now "
            "WHERE name = :name AND kind = 'INCOME' AND account_code = :code"
        ),
        {"code": CODE, "name": CATEGORY, "now": now},
    )
    # La cuenta sólo se borra si es la del sistema y nadie la usó.
    bind.execute(
        sa.text(
            "DELETE FROM accounts WHERE code = :code AND system = :system AND NOT EXISTS "
            "(SELECT 1 FROM journal_entry_lines l WHERE l.account_id = accounts.id)"
        ),
        {"code": CODE, "system": True},
    )
