"""Grupos de proveedores y la vista de gastos por grupo (R2·HU-08.b).

Un grupo es una etiqueta libre del proveedor ("Laboratorios de referencia"):
no cambia cuentas ni pólizas, sólo agrupa para filtrar y sumar. La vista suma,
por proveedor del grupo, lo que se gastó en un periodo y una sucursal:

- Gastos (``expenses``) por su fecha, sin los cancelados.
- Cuentas por pagar (``payables``) por su fecha de registro, sin las canceladas.

Cada compra cuenta una sola vez: pagar una cuenta por pagar no crea un gasto
(el gasto se reconoce al registrarla), así que sumar ambas no duplica. Los
pagos de cuentas por pagar no se suman aparte; sólo se informa el saldo pendiente.
"""

from __future__ import annotations

import calendar
from datetime import date as date_type
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.database import get_db
from app.models.business_unit import BusinessUnit
from app.models.contact import Vendor
from app.models.expense import Expense
from app.models.payable import Payable
from app.security.deps import get_current_org_id

# El grupo que pidió La Fe; la vista lo propone primero si existe.
REFERENCE_LABS_GROUP = "Laboratorios de referencia"

# Más proveedores que esto en un filtro no los elige una persona.
MAX_VENDOR_FILTER = 100


def clean_group(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def normalize_vendor_group(db: Session, org_id: str, changes: dict) -> dict:
    """Limpia el grupo y reutiliza la escritura de uno que ya exista en la
    empresa ("laboratorios de referencia" → "Laboratorios de referencia"): así
    un grupo no se parte en dos por una mayúscula."""
    if "group_name" not in changes:
        return changes
    group = clean_group(changes["group_name"])
    if group is not None:
        existing = (
            db.query(Vendor.group_name)
            .filter(
                Vendor.organization_id == org_id,
                Vendor.group_name.is_not(None),
                func.lower(Vendor.group_name) == group.lower(),
            )
            .first()
        )
        if existing is not None:
            group = existing[0]
    changes["group_name"] = group
    return changes


def vendors_in_group(org_id: str, group: str):
    """Subconsulta de ids de proveedores del grupo. Incluye a los dados de baja:
    sus gastos siguen siendo del grupo."""
    return select(Vendor.id).where(
        Vendor.organization_id == org_id,
        func.lower(Vendor.group_name) == group.strip().lower(),
    )


def check_vendor_ids(vendor_ids: list[str]) -> list[str]:
    """Ids únicos y en orden; 400 en español si el filtro no es razonable."""
    unique = list(dict.fromkeys(item.strip() for item in vendor_ids if item and item.strip()))
    if len(unique) > MAX_VENDOR_FILTER:
        raise HTTPException(
            status_code=400, detail=f"Elige como máximo {MAX_VENDOR_FILTER} proveedores a la vez."
        )
    if any(len(item) > 36 for item in unique):
        raise HTTPException(status_code=400, detail="Un proveedor del filtro no es válido.")
    return unique


router = APIRouter(prefix="/vendor-groups", tags=["vendors"])


class VendorGroupRead(BaseModel):
    name: str
    vendor_count: int


class VendorGroupLine(BaseModel):
    vendor_id: str
    name: str
    active: bool
    expenses_total: Decimal
    expenses_count: int
    payables_total: Decimal
    payables_count: int
    payables_balance: Decimal
    total: Decimal


class VendorGroupTotals(BaseModel):
    expenses_total: Decimal
    expenses_count: int
    payables_total: Decimal
    payables_count: int
    payables_balance: Decimal
    total: Decimal


class VendorGroupSummary(BaseModel):
    group: str
    start: date_type
    end: date_type
    business_unit_id: str | None
    business_unit_name: str | None
    items: list[VendorGroupLine]
    totals: VendorGroupTotals


@router.get("", response_model=list[VendorGroupRead])
def list_vendor_groups(
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Los grupos en uso, con cuántos proveedores vigentes tienen."""
    rows = (
        db.query(Vendor.group_name, func.count(Vendor.id))
        .filter(
            Vendor.organization_id == org_id,
            Vendor.group_name.is_not(None),
            Vendor.deleted_at.is_(None),
        )
        .group_by(Vendor.group_name)
        .order_by(Vendor.group_name)
        .all()
    )
    return [VendorGroupRead(name=name, vendor_count=count) for name, count in rows]


def _month_range(today: date_type) -> tuple[date_type, date_type]:
    last_day = calendar.monthrange(today.year, today.month)[1]
    return today.replace(day=1), today.replace(day=last_day)


@router.get("/summary", response_model=VendorGroupSummary)
def vendor_group_summary(
    group: str = Query(min_length=1, max_length=80),
    start: date_type | None = None,
    end: date_type | None = None,
    business_unit_id: str | None = Query(default=None, max_length=36),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Lo gastado con cada proveedor del grupo en el periodo y la sucursal.
    Sin fechas, el mes en curso de la empresa."""
    if start is None and end is None:
        start, end = _month_range(organization_today(db, org_id))
    elif start is None or end is None:
        raise HTTPException(status_code=400, detail="Indica el inicio y el fin del periodo.")
    if start > end:
        raise HTTPException(status_code=400, detail="El inicio del periodo es posterior al fin.")

    unit_name = None
    if business_unit_id:
        unit = (
            db.query(BusinessUnit.name)
            .filter(BusinessUnit.id == business_unit_id, BusinessUnit.organization_id == org_id)
            .first()
        )
        if unit is None:
            raise HTTPException(status_code=404, detail="La sucursal no existe.")
        unit_name = unit[0]

    members = vendors_in_group(org_id, group)

    expense_query = db.query(
        Expense.vendor_id, func.coalesce(func.sum(Expense.amount), 0), func.count(Expense.id)
    ).filter(
        Expense.organization_id == org_id,
        Expense.vendor_id.in_(members),
        Expense.status != "CANCELLED",
        Expense.date >= start,
        Expense.date <= end,
    )
    payable_query = db.query(
        Payable.vendor_id,
        func.coalesce(func.sum(Payable.amount), 0),
        func.count(Payable.id),
        func.coalesce(func.sum(Payable.amount - Payable.amount_paid), 0),
    ).filter(
        Payable.organization_id == org_id,
        Payable.vendor_id.in_(members),
        Payable.status != "CANCELLED",
        Payable.date >= start,
        Payable.date <= end,
    )
    if business_unit_id:
        expense_query = expense_query.filter(Expense.business_unit_id == business_unit_id)
        payable_query = payable_query.filter(Payable.business_unit_id == business_unit_id)
    expenses = {row[0]: (Decimal(row[1]), int(row[2])) for row in expense_query.group_by(Expense.vendor_id)}
    payables = {
        row[0]: (Decimal(row[1]), int(row[2]), Decimal(row[3])) for row in payable_query.group_by(Payable.vendor_id)
    }

    vendors = (
        db.query(Vendor)
        .filter(Vendor.organization_id == org_id, Vendor.id.in_(members))
        .order_by(Vendor.name)
        .all()
    )
    zero = Decimal("0.00")
    items: list[VendorGroupLine] = []
    for vendor in vendors:
        spent, spent_count = expenses.get(vendor.id, (zero, 0))
        owed, owed_count, balance = payables.get(vendor.id, (zero, 0, zero))
        active = vendor.deleted_at is None
        # Un proveedor dado de baja sólo aparece si tuvo movimiento en el periodo.
        if not active and spent_count == 0 and owed_count == 0:
            continue
        items.append(
            VendorGroupLine(
                vendor_id=vendor.id,
                name=vendor.name,
                active=active,
                expenses_total=spent,
                expenses_count=spent_count,
                payables_total=owed,
                payables_count=owed_count,
                payables_balance=balance,
                total=spent + owed,
            )
        )
    items.sort(key=lambda line: (-line.total, line.name.lower()))
    totals = VendorGroupTotals(
        expenses_total=sum((line.expenses_total for line in items), zero),
        expenses_count=sum(line.expenses_count for line in items),
        payables_total=sum((line.payables_total for line in items), zero),
        payables_count=sum(line.payables_count for line in items),
        payables_balance=sum((line.payables_balance for line in items), zero),
        total=sum((line.total for line in items), zero),
    )
    group_label = vendors[0].group_name if vendors else clean_group(group) or group
    return VendorGroupSummary(
        group=group_label,
        start=start,
        end=end,
        business_unit_id=business_unit_id,
        business_unit_name=unit_name,
        items=items,
        totals=totals,
    )
