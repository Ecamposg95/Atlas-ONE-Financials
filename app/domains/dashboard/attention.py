"""Inicio «Lo que pide atención hoy»: los pendientes que no esperan.

Sólo lee y sólo cuenta: cuentas por pagar vencidas o por vencer, operaciones
con el IVA sin clasificar, operaciones con fecha futura y meses terminados que
siguen sin cerrar. Las cajas sin entregar ya tienen su endpoint
(`/cash-cuts/pending`) y la UI las junta aquí.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.services.due_soon import organization_due_soon_days
from app.models.expense import Expense
from app.models.income import Income
from app.models.organization import ACCOUNTING_ROLES, OrganizationMember
from app.models.payable import Payable
from app.models.period import PeriodLock

ZERO = Decimal("0.00")
# Sin anticipación configurada (HU-09.d), Inicio avisa con una semana.
UPCOMING_DAYS = 7
# Un tope para no listar años de meses abiertos en una empresa recién migrada.
MAX_MONTHS_BACK = 24


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(ZERO)


def _payables(db: Session, organization_id: str, today: date) -> dict:
    upcoming_days = organization_due_soon_days(db, organization_id) or UPCOMING_DAYS
    horizon = today + timedelta(days=upcoming_days)
    rows = (
        db.query(Payable.due_date, Payable.amount, Payable.amount_paid)
        .filter(
            Payable.organization_id == organization_id,
            Payable.status.in_(("OPEN", "PARTIAL")),
            Payable.due_date <= horizon,
        )
        .all()
    )
    overdue_count = upcoming_count = 0
    overdue_amount = upcoming_amount = ZERO
    for due_date, amount, paid in rows:
        balance = _money(Decimal(amount or 0) - Decimal(paid or 0))
        if balance <= 0:
            continue
        if due_date < today:
            overdue_count += 1
            overdue_amount += balance
        else:
            upcoming_count += 1
            upcoming_amount += balance
    return {
        "overdue_count": overdue_count,
        "overdue_amount": _money(overdue_amount),
        "upcoming_count": upcoming_count,
        "upcoming_amount": _money(upcoming_amount),
        "upcoming_days": upcoming_days,
    }


def _count(db: Session, model, organization_id: str, *conditions) -> int:
    return (
        db.query(func.count(model.id))
        .filter(model.organization_id == organization_id, model.status != "CANCELLED", *conditions)
        .scalar()
        or 0
    )


def _first_day(db: Session, model, organization_id: str) -> date | None:
    return (
        db.query(func.min(model.date))
        .filter(model.organization_id == organization_id, model.status != "CANCELLED")
        .scalar()
    )


def _open_months(db: Session, organization_id: str, today: date) -> dict:
    """Meses ya terminados, desde la primera operación, que no están cerrados."""
    firsts = [d for d in (_first_day(db, Income, organization_id), _first_day(db, Expense, organization_id)) if d]
    last_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    if not firsts:
        return {"count": 0, "oldest": None}
    start = min(firsts).replace(day=1)
    floor = last_month
    for _ in range(MAX_MONTHS_BACK - 1):
        floor = (floor - timedelta(days=1)).replace(day=1)
    start = max(start, floor)
    closed = {
        (year, month)
        for year, month in db.query(PeriodLock.year, PeriodLock.month).filter(
            PeriodLock.organization_id == organization_id,
            PeriodLock.reopened_at.is_(None),
        )
    }
    open_months: list[date] = []
    cursor = start
    while cursor <= last_month:
        if (cursor.year, cursor.month) not in closed:
            open_months.append(cursor)
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return {"count": len(open_months), "oldest": open_months[0] if open_months else None}


def attention(db: Session, organization_id: str, membership: OrganizationMember, today: date | None = None) -> dict:
    today = today or organization_today(db, organization_id)
    return {
        "today": today,
        "payables": _payables(db, organization_id, today),
        "unclassified": {
            "income_count": _count(db, Income, organization_id, Income.tax_treatment == "UNCLASSIFIED"),
            "expense_count": _count(db, Expense, organization_id, Expense.tax_treatment == "UNCLASSIFIED"),
        },
        "future_dated": {
            "income_count": _count(db, Income, organization_id, Income.date > today),
            "expense_count": _count(db, Expense, organization_id, Expense.date > today),
        },
        "open_months": _open_months(db, organization_id, today),
        "can_close_months": membership.role in ACCOUNTING_ROLES,
    }
