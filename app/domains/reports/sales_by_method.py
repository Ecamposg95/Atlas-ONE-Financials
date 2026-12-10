"""L4-9: ventas por unidad y forma de cobro.

Débito y crédito pasan por el mismo procesador (NetPay): el saldo del procesador
y sus liquidaciones no distinguen tarjeta. Lo que distingue es la forma de cobro
del movimiento (`FinancialTransaction.payment_method`), que se captura en el
ingreso o la trae el reporte de ventas de Toronja. Este reporte la suma por
unidad sobre los ingresos cobrados del rango; no toca el libro.
"""

from __future__ import annotations

from datetime import date as date_type
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.business_unit import BusinessUnit
from app.models.income import Income
from app.models.transaction import FinancialTransaction

# Columnas del reporte, en orden. `TARJETA` es lo que Toronja importaba antes del
# 10-dic sin distinguir débito de crédito.
METHOD_COLUMNS: tuple[tuple[str, str], ...] = (
    ("cash", "Efectivo"),
    ("debit_card", "Tarjeta de débito"),
    ("credit_card", "Tarjeta de crédito"),
    ("card", "Tarjeta sin distinguir"),
    ("transfer", "Transferencia"),
    ("payment_link", "Liga de pago"),
    ("other", "Otra"),
    ("unidentified", "Sin identificar"),
)

_METHOD_TO_COLUMN = {
    "EFECTIVO": "cash",
    "TARJETA_DEBITO": "debit_card",
    "TARJETA_CREDITO": "credit_card",
    "TARJETA": "card",
    "TRANSFERENCIA": "transfer",
    "PASARELA": "payment_link",
}


def method_column(payment_method: str | None) -> str:
    if not payment_method:
        return "unidentified"
    return _METHOD_TO_COLUMN.get(payment_method, "other")


def sales_by_unit_and_method(
    db: Session,
    organization_id: str,
    start: date_type,
    end: date_type,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    exclude_project_ids: list[str] | None = None,
    exclude_flagged_incomes: bool = False,
) -> dict:
    """Ingresos cobrados del rango (por fecha del ingreso) por unidad y forma de cobro.

    `exclude_flagged_incomes` deja fuera los ingresos marcados «Excluido de
    ventas» (L4-12), igual que los proyectos excluidos."""
    # La forma de cobro del movimiento vigente: una corrección reemite el cobro
    # con la misma forma, así que se toma el más reciente.
    method = (
        select(FinancialTransaction.payment_method)
        .where(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type == "income",
            FinancialTransaction.source_id == Income.id,
            FinancialTransaction.transaction_type == "INCOME",
        )
        .order_by(FinancialTransaction.created_at.desc())
        .limit(1)
        .correlate(Income)
        .scalar_subquery()
    )
    query = db.query(Income.business_unit_id, Income.amount, method.label("method")).filter(
        Income.organization_id == organization_id,
        Income.status == "PAID",
        Income.date >= start,
        Income.date <= end,
    )
    if business_unit_id:
        query = query.filter(Income.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        query = query.filter(Income.fiscal_entity_id == fiscal_entity_id)
    if exclude_project_ids:
        query = query.filter((Income.project_id.is_(None)) | (Income.project_id.notin_(exclude_project_ids)))
    if exclude_flagged_incomes:
        query = query.filter(Income.exclude_from_revenue.is_(False))

    zero = Decimal("0.00")
    by_unit: dict[str | None, dict[str, Decimal]] = {}
    for unit_id, amount, payment_method in query.all():
        row = by_unit.setdefault(unit_id, {key: zero for key, _ in METHOD_COLUMNS})
        column = method_column(payment_method)
        row[column] = row[column] + Decimal(amount)

    names = {
        unit.id: (unit.name, unit.sort_order or 0)
        for unit in db.query(BusinessUnit).filter(BusinessUnit.organization_id == organization_id).all()
    }

    def order(unit_id: str | None) -> tuple:
        if unit_id is None:
            return (1, 0, "")
        name, sort_order = names.get(unit_id, ("", 0))
        return (0, sort_order, name.lower())

    units = []
    totals = {key: zero for key, _ in METHOD_COLUMNS}
    for unit_id in sorted(by_unit, key=order):
        amounts = by_unit[unit_id]
        for key in totals:
            totals[key] += amounts[key]
        units.append(
            {
                "business_unit_id": unit_id,
                "name": names.get(unit_id, ("Sin unidad", 0))[0] if unit_id else "Sin unidad",
                **{key: str(value) for key, value in amounts.items()},
                "total": str(sum(amounts.values(), zero)),
            }
        )
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "columns": [{"key": key, "label": label} for key, label in METHOD_COLUMNS],
        "units": units,
        "totals": {**{key: str(value) for key, value in totals.items()}, "total": str(sum(totals.values(), zero))},
    }
