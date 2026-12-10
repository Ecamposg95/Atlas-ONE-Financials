from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from app.core.company_date import organization_today
from app.domains.dashboard.period import Period, resolve_period
from app.domains.reports.service import excluded_revenue_total
from app.models.category import Category
from app.models.expense import Expense
from app.models.financial_account import (
    IN_TRANSIT_ACCOUNT_TYPES,
    LIABILITY_ACCOUNT_TYPES,
    FinancialAccount,
    available_condition,
    control_condition,
)
from app.models.organization import Organization
from app.models.payable import Payable
from app.models.receivable import Receivable
from app.models.transaction import (
    INFLOW_TYPES,
    FinancialTransaction,
    not_balance_adjustment,
    not_opening_adjustment,
)
from app.services.accounting.engine import account_type_balance
from app.services.dimensions import project_transaction_match, transaction_filters
from app.services.expense_allocation import allocation

# La categoría padre de una subcategoría (un solo nivel, L3-5).
ParentCategory = aliased(Category)


def _operation_filters(model, business_unit_id: str | None, fiscal_entity_id: str | None) -> list:
    """Filtros por dimensión sobre una operación (gasto, CxC, CxP)."""
    conditions = []
    if business_unit_id:
        conditions.append(model.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        conditions.append(model.fiscal_entity_id == fiscal_entity_id)
    return conditions


def _split_filters(split, business_unit_id: str | None, fiscal_entity_id: str | None) -> list:
    """Como `_operation_filters` para gastos, pero la unidad es la del renglón."""
    conditions = []
    if business_unit_id:
        conditions.append(split.c.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        conditions.append(Expense.fiscal_entity_id == fiscal_entity_id)
    return conditions


def outstanding(
    db: Session,
    organization_id: str,
    model,
    overdue_only: bool = False,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    today: date | None = None,
) -> Decimal:

    """Saldo pendiente (amount - amount_paid) de cuentas abiertas o parciales.

    Lo vencido se mide con la fecha de la empresa (`today`), no la del servidor."""
    query = db.query(
        func.coalesce(func.sum(model.amount), 0),
        func.coalesce(func.sum(model.amount_paid), 0),
    ).filter(
        model.organization_id == organization_id,
        model.status.in_(("OPEN", "PARTIAL")),
        *_operation_filters(model, business_unit_id, fiscal_entity_id),
    )
    if overdue_only:
        query = query.filter(model.due_date < (today or organization_today(db, organization_id)))
    total, paid = query.one()
    return Decimal(total or 0) - Decimal(paid or 0)


def _account_balances(db: Session, organization_id: str, types, business_unit_id: str | None) -> Decimal:
    """Suma de saldos. `types` es una tupla de tipos o una condición SQL ya armada."""
    condition = FinancialAccount.type.in_(types) if isinstance(types, tuple) else types
    query = db.query(func.coalesce(func.sum(FinancialAccount.current_balance), 0)).filter(
        FinancialAccount.organization_id == organization_id,
        FinancialAccount.deleted_at.is_(None),
        FinancialAccount.active.is_(True),
        condition,
    )
    # Las cajas son de una unidad; de un contribuyente no (el dinero es uno).
    if business_unit_id:
        query = query.filter(FinancialAccount.business_unit_id == business_unit_id)
    return Decimal(query.scalar() or 0)


def available_cash(db: Session, organization_id: str, business_unit_id: str | None = None) -> Decimal:
    """Efectivo disponible: sólo instrumentos de activo.

    Sumar el saldo de una tarjeta restaría deuda al efectivo y diría que tienes
    menos dinero del que tienes. Lo que trae un procesador de pagos tampoco
    cuenta: es tuyo, pero no lo puedes gastar hasta que liquide al banco. Ni
    una cuenta de control (L3-4): una cuenta puente por identificar sigue en
    los libros, pero no es dinero que se pueda gastar.
    """
    return _account_balances(db, organization_id, available_condition(), business_unit_id)


def control_total(db: Session, organization_id: str, business_unit_id: str | None = None) -> Decimal:
    """Saldo de las cuentas de control: fuera del Disponible, se muestra aparte."""
    return _account_balances(db, organization_id, control_condition(), business_unit_id)


def in_transit_total(db: Session, organization_id: str, business_unit_id: str | None = None) -> Decimal:
    """Por recibir de procesadores: cobrado con tarjeta y aún no depositado."""
    return _account_balances(db, organization_id, IN_TRANSIT_ACCOUNT_TYPES, business_unit_id)


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _shift_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, 1)


def cash_flow_series(
    db: Session,
    organization_id: str,
    granularity: str = "month",
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
) -> dict:
    """Entradas y salidas por periodo, con el desglose que alimenta el tooltip.

    `month`: últimos 6 meses. `week`: últimas 12 semanas ISO. Cada punto trae
    entradas, salidas, neto y las 3 categorías de gasto más grandes del periodo
    — el tooltip debe explicar la barra, no repetirla.
    """
    today = organization_today(db, organization_id)

    if granularity == "week":
        # Lunes de la semana actual, 12 semanas hacia atrás.
        current_start = today - timedelta(days=today.weekday())
        starts = [current_start - timedelta(weeks=offset) for offset in range(11, -1, -1)]

        def bucket_of(day: date) -> str:
            year, week, _ = day.isocalendar()
            return f"{year}-W{week:02d}"

        buckets = [(bucket_of(start), start) for start in starts]
        series_start = starts[0]
    else:
        month_starts = [_shift_months(_month_start(today), -offset) for offset in range(5, -1, -1)]

        def bucket_of(day: date) -> str:
            return day.strftime("%Y-%m")

        buckets = [(bucket_of(start), start) for start in month_starts]
        series_start = month_starts[0]

    points: dict[str, dict] = {
        key: {
            "bucket": key,
            "start": start,
            "inflows": Decimal("0"),
            "outflows": Decimal("0"),
        }
        for key, start in buckets
    }

    rows = (
        db.query(
            FinancialTransaction.date,
            FinancialTransaction.transaction_type,
            FinancialTransaction.amount,
        )
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.status == "ACTIVE",
            FinancialTransaction.date >= series_start,
            # Un ajuste de apertura (o una regularización contra patrimonio) no
            # es dinero que entró ni salió en el mes.
            not_balance_adjustment(),
            *transaction_filters(business_unit_id, fiscal_entity_id),
        )
        .all()
    )
    for row_date, transaction_type, amount in rows:
        key = bucket_of(row_date)
        if key not in points:
            continue
        amount = Decimal(amount or 0)
        if transaction_type in INFLOW_TYPES:
            points[key]["inflows"] += amount
        else:
            points[key]["outflows"] += amount

    # Top categorías de gasto PAGADO por periodo: una sola consulta agregada.
    # Sin IVA (`subtotal`), igual que el estado de resultados y `category_series`.
    # Punto 3: un gasto repartido suma en la categoría y unidad de cada renglón.
    split = allocation(organization_id)
    expense_rows = (
        db.query(Expense.date, func.coalesce(ParentCategory.name, Category.name), split.c.subtotal)
        .select_from(Expense)
        .join(split, split.c.expense_id == Expense.id)
        .join(Category, Category.id == split.c.category_id)
        # Una subcategoría suma en su categoría (L3-5).
        .outerjoin(ParentCategory, ParentCategory.id == Category.parent_id)
        .filter(
            Expense.organization_id == organization_id,
            Expense.status == "PAID",
            Expense.date >= series_start,
            *_split_filters(split, business_unit_id, fiscal_entity_id),
        )
        .all()
    )
    by_bucket_category: dict[str, dict[str, Decimal]] = {}
    for row_date, category_name, amount in expense_rows:
        key = bucket_of(row_date)
        if key not in points:
            continue
        bucket = by_bucket_category.setdefault(key, {})
        bucket[category_name] = bucket.get(category_name, Decimal("0")) + Decimal(amount or 0)

    ordered = []
    for key, _start in buckets:
        top = sorted(
            by_bucket_category.get(key, {}).items(), key=lambda item: item[1], reverse=True
        )[:3]
        point = points[key]
        ordered.append(
            {
                **point,
                "net": point["inflows"] - point["outflows"],
                "top_expense_categories": [
                    {"category": name, "amount": amount} for name, amount in top
                ],
            }
        )

    return {"granularity": granularity, "points": ordered}


def tracking_start(db: Session, organization_id: str) -> date | None:
    """Desde cuándo lleva la empresa sus números en Atlas: la fecha de corte
    (apertura) si la fijó; si no, su primer ingreso o gasto registrado. Antes
    de esa fecha el libro sólo tiene lo que alguien capturó de muestra o de
    arrastre, no un mes completo."""
    opening = db.query(Organization.opening_date).filter(Organization.id == organization_id).scalar()
    if opening is not None:
        return opening
    return (
        db.query(func.min(FinancialTransaction.date))
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.status == "ACTIVE",
            FinancialTransaction.transaction_type.in_(("INCOME", "EXPENSE")),
            not_opening_adjustment(),
        )
        .scalar()
    )


def comparison_status(period: Period, start: date | None) -> dict:
    """¿Se vale comparar el periodo con el anterior? No, si el anterior cae
    completo o en su mayoría antes de que la empresa empezara en Atlas: «+$833
    mil contra $45 mil» o «+127 %» sólo dirían que antes no se registraba.

    `reason`: `before_start` (el periodo anterior es previo al arranque) o
    null. Que la base sea cero lo resuelve la UI: es la misma regla por cifra."""
    if start is None or period.previous_start >= start:
        return {"available": True, "reason": None, "tracking_start": start}
    previous_days = (period.previous_end - period.previous_start).days + 1
    days_before = (min(period.previous_end, start - timedelta(days=1)) - period.previous_start).days + 1
    if days_before * 2 > previous_days:
        return {"available": False, "reason": "before_start", "tracking_start": start}
    return {"available": True, "reason": None, "tracking_start": start}


def snapshot_comparison(base: date, start: date | None) -> dict:
    """¿Se vale comparar una foto (saldo, patrimonio, días de cobro) contra la
    que había en `base`? No, si `base` es de antes de que la empresa empezara
    en Atlas: ese día el libro aún no tenía sus saldos y la diferencia sólo
    repetiría la cifra de hoy («+772 %»). Misma forma que `comparison_status`."""
    if start is None or base >= start:
        return {"available": True, "reason": None, "tracking_start": start}
    return {"available": False, "reason": "before_start", "tracking_start": start}


def summary(
    db: Session,
    organization_id: str,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    period: Period | None = None,
    exclude_project_ids: list[str] | None = None,
    exclude_flagged_incomes: bool = False,
) -> dict:
    """El tablero de Inicio. Con unidad o contribuyente, cada cifra es sólo de
    esa dimensión; sin ellos, el negocio completo, como siempre.

    Las cifras de periodo (`monthly_*`, `previous_*`, `expense_categories`)
    siguen `period` (HU-10.a; por defecto, el mes en curso). Los saldos (dinero,
    tarjetas, cartera) son de hoy y las series de 6 meses no cambian: el nombre
    `monthly_*` se conserva por compatibilidad."""
    today = organization_today(db, organization_id)
    period = period or resolve_period(today)
    dims = {"business_unit_id": business_unit_id, "fiscal_entity_id": fiscal_entity_id}

    cash = available_cash(db, organization_id, business_unit_id)
    in_transit = in_transit_total(db, organization_id, business_unit_id)
    control = control_total(db, organization_id, business_unit_id)
    card_debt = _account_balances(db, organization_id, LIABILITY_ACCOUNT_TYPES, business_unit_id)

    monthly_revenue = account_type_balance(
        db, organization_id, "REVENUE", start=period.start, end=period.end, **dims
    )
    monthly_expenses = account_type_balance(
        db, organization_id, "EXPENSE", start=period.start, end=period.end, **dims
    )

    # El periodo anterior de la misma duración (hasta el mismo día) para comparar
    # peras con peras: 10 días de este mes contra 30 del anterior sería engañoso.
    previous_end = period.previous_end
    previous_revenue = account_type_balance(
        db, organization_id, "REVENUE", start=period.previous_start, end=previous_end, **dims
    )
    previous_expenses = account_type_balance(
        db, organization_id, "EXPENSE", start=period.previous_start, end=previous_end, **dims
    )
    # R3-12: lo de proyectos fuera de ingresos no es venta del negocio.
    # L4-12: tampoco los ingresos sueltos marcados «Excluido de ventas».
    excluded = list(exclude_project_ids or [])
    flagged = exclude_flagged_incomes
    excluded_revenue = excluded_revenue_total(
        db, organization_id, excluded, period.start, period.end, flagged_incomes=flagged, **dims
    )
    monthly_revenue -= excluded_revenue
    previous_revenue -= excluded_revenue_total(
        db, organization_id, excluded, period.previous_start, previous_end, flagged_incomes=flagged, **dims
    )

    # Series de 6 meses desde movimientos
    series_start = _shift_months(today, -5)
    rows = (
        db.query(
            FinancialTransaction.date,
            FinancialTransaction.transaction_type,
            FinancialTransaction.amount,
        )
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.status == "ACTIVE",
            FinancialTransaction.date >= series_start,
            # Un ajuste de apertura (o una regularización contra patrimonio) no
            # es dinero que entró ni salió en el mes.
            not_balance_adjustment(),
            *transaction_filters(business_unit_id, fiscal_entity_id),
        )
        .all()
    )
    months: list[str] = []
    cursor = series_start
    while cursor <= today:
        months.append(cursor.strftime("%Y-%m"))
        cursor = _shift_months(cursor, 1)

    flow: dict[str, dict[str, Decimal]] = {m: {"inflows": Decimal("0"), "outflows": Decimal("0")} for m in months}
    operations: dict[str, dict[str, Decimal]] = {m: {"revenue": Decimal("0"), "expenses": Decimal("0")} for m in months}
    for row_date, transaction_type, amount in rows:
        key = row_date.strftime("%Y-%m")
        if key not in flow:
            continue
        amount = Decimal(amount or 0)
        if transaction_type in INFLOW_TYPES:
            flow[key]["inflows"] += amount
        else:
            flow[key]["outflows"] += amount
        if transaction_type == "INCOME":
            operations[key]["revenue"] += amount
        elif transaction_type == "EXPENSE":
            operations[key]["expenses"] += amount
    if excluded or flagged:
        excluded_rows = (
            db.query(FinancialTransaction.date, FinancialTransaction.amount)
            .filter(
                FinancialTransaction.organization_id == organization_id,
                FinancialTransaction.status == "ACTIVE",
                FinancialTransaction.transaction_type == "INCOME",
                FinancialTransaction.date >= series_start,
                not_opening_adjustment(),
                project_transaction_match(excluded, flagged_incomes=flagged),
                *transaction_filters(business_unit_id, fiscal_entity_id),
            )
            .all()
        )
        for row_date, amount in excluded_rows:
            key = row_date.strftime("%Y-%m")
            if key in operations:
                operations[key]["revenue"] -= Decimal(amount or 0)

    # Distribución de gastos pagados del periodo por categoría, sin IVA como el estado de resultados.
    # Las subcategorías suman en su categoría, como el reporte de gasto por categoría.
    category_name = func.coalesce(ParentCategory.name, Category.name)
    split = allocation(organization_id)
    expense_categories = (
        db.query(
            category_name,
            func.coalesce(func.sum(split.c.subtotal), 0),
        )
        .select_from(Expense)
        .join(split, split.c.expense_id == Expense.id)
        .join(Category, Category.id == split.c.category_id)
        .outerjoin(ParentCategory, ParentCategory.id == Category.parent_id)
        .filter(
            Expense.organization_id == organization_id,
            Expense.status == "PAID",
            Expense.date >= period.start,
            Expense.date <= period.end,
            *_split_filters(split, business_unit_id, fiscal_entity_id),
        )
        .group_by(category_name)
        .order_by(func.sum(split.c.subtotal).desc())
        .all()
    )

    return {
        "period": period.as_dict(),
        "cash": cash,
        "in_transit_total": in_transit,
        "control_total": control,
        "card_debt": card_debt,
        "monthly_revenue": monthly_revenue,
        "monthly_expenses": monthly_expenses,
        "monthly_profit": monthly_revenue - monthly_expenses,
        "excluded_revenue": excluded_revenue,
        "excluded_project_ids": excluded,
        "previous_revenue": previous_revenue,
        "previous_expenses": previous_expenses,
        "previous_profit": previous_revenue - previous_expenses,
        "previous_period_end": previous_end,
        "comparison": comparison_status(period, tracking_start(db, organization_id)),
        "receivables": outstanding(db, organization_id, Receivable, **dims),
        "overdue_receivables": outstanding(db, organization_id, Receivable, overdue_only=True, today=today, **dims),
        "payables": outstanding(db, organization_id, Payable, **dims),
        "cash_flow": [
            {"month": m, "inflows": flow[m]["inflows"], "outflows": flow[m]["outflows"]} for m in months
        ],
        "revenue_vs_expenses": [
            {"month": m, "revenue": operations[m]["revenue"], "expenses": operations[m]["expenses"]} for m in months
        ],
        "expense_categories": [
            {"category": name, "amount": Decimal(amount or 0)} for name, amount in expense_categories
        ],
    }
