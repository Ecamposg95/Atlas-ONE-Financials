"""Reportes financieros — SIEMPRE derivados del ledger, nunca almacenados."""

from __future__ import annotations

from datetime import date as date_type
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.models.accounting import Account, DEBIT_NORMAL_TYPES, JournalEntry, JournalEntryLine
from app.models.financial_account import FinancialAccount
from app.models.income import Income
from app.models.transaction import (
    EQUITY_REGULARIZATION_SOURCE,
    INFLOW_TYPES,
    FinancialTransaction,
    not_balance_adjustment,
)
from app.services.accounting.engine import account_type_balance, not_year_close
from app.models.organization import Organization
from app.services.dimensions import entry_filters, project_entry_match, transaction_filters


def _lines_by_account(
    db: Session,
    organization_id: str,
    account_types: tuple[str, ...],
    start: date_type | None = None,
    end: date_type | None = None,
    include_closing: bool = False,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    conditions: list | None = None,
) -> list[dict]:
    """Saldo por cuenta de los tipos pedidos. Sin `include_closing` ignora las
    pólizas de cierre anual: el estado de resultados de un año cerrado sigue
    mostrando sus ventas y sus gastos. Unidad y entidad filtran la póliza."""
    query = (
        db.query(
            Account.code,
            Account.name,
            Account.type,
            func.coalesce(func.sum(JournalEntryLine.debit), 0).label("debit"),
            func.coalesce(func.sum(JournalEntryLine.credit), 0).label("credit"),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .filter(
            Account.organization_id == organization_id,
            JournalEntry.status == "POSTED",
            Account.type.in_(account_types),
            *entry_filters(business_unit_id, fiscal_entity_id),
            *(conditions or []),
        )
        .group_by(Account.code, Account.name, Account.type)
        .order_by(Account.code)
    )
    if not include_closing:
        query = query.filter(not_year_close())
    if start is not None:
        query = query.filter(JournalEntry.date >= start)
    if end is not None:
        query = query.filter(JournalEntry.date <= end)

    rows = []
    for code, name, account_type, debit, credit in query.all():
        debit = Decimal(debit or 0)
        credit = Decimal(credit or 0)
        balance = debit - credit if account_type in DEBIT_NORMAL_TYPES else credit - debit
        if balance == 0:
            continue
        rows.append({"code": code, "name": name, "type": account_type, "amount": balance})
    return rows


def profit_loss(
    db: Session,
    organization_id: str,
    start: date_type,
    end: date_type,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    exclude_project_ids: list[str] | None = None,
    exclude_flagged_incomes: bool = False,
) -> dict:
    dims = {"business_unit_id": business_unit_id, "fiscal_entity_id": fiscal_entity_id}
    ledger_revenue = _lines_by_account(db, organization_id, ("REVENUE",), start, end, **dims)
    expense_lines = _lines_by_account(db, organization_id, ("EXPENSE",), start, end, **dims)
    excluded_lines = excluded_revenue_lines(
        db, organization_id, exclude_project_ids or [], start, end, flagged_incomes=exclude_flagged_incomes, **dims
    )
    excluded_incomes = (
        excluded_income_summary(db, organization_id, start, end, **dims)
        if exclude_flagged_incomes
        else {"count": 0, "total": Decimal("0")}
    )
    revenue_lines = _subtract_lines(ledger_revenue, excluded_lines)
    total_revenue = sum((row["amount"] for row in revenue_lines), Decimal("0"))
    total_excluded = sum((row["amount"] for row in excluded_lines), Decimal("0"))
    total_expenses = sum((row["amount"] for row in expense_lines), Decimal("0"))
    return {
        "start": start,
        "end": end,
        "revenue": revenue_lines,
        "expenses": expense_lines,
        "total_revenue": total_revenue,
        "total_expenses": total_expenses,
        "net_profit": total_revenue - total_expenses,
        # R3-12: lo que se quitó por proyecto. Ingresos + excluido = la balanza.
        "excluded_project_ids": list(exclude_project_ids or []),
        "excluded_revenue": excluded_lines,
        "total_excluded": total_excluded,
        # L4-12: ingresos sueltos marcados fuera de ventas (ya van en `excluded_revenue`).
        "excluded_incomes_count": excluded_incomes["count"],
        "excluded_incomes_total": excluded_incomes["total"],
    }


def excluded_revenue_lines(
    db: Session,
    organization_id: str,
    project_ids: list[str],
    start: date_type | None,
    end: date_type | None,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    flagged_incomes: bool = False,
) -> list[dict]:
    """Ingresos por cuenta que vienen de esos proyectos (ingresos y cuentas por
    cobrar, con sus reversos) y, con `flagged_incomes`, de los ingresos marcados
    fuera de ventas (L4-12). Sin nada que excluir, nada."""
    if not project_ids and not flagged_incomes:
        return []
    return _lines_by_account(
        db,
        organization_id,
        ("REVENUE",),
        start,
        end,
        business_unit_id=business_unit_id,
        fiscal_entity_id=fiscal_entity_id,
        conditions=[project_entry_match(project_ids, flagged_incomes=flagged_incomes)],
    )


def excluded_income_summary(
    db: Session,
    organization_id: str,
    start: date_type | None,
    end: date_type | None,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
) -> dict:
    """Cuántos ingresos cobrados del periodo están marcados fuera de ventas y
    por cuánto (subtotal, lo que llega a ingresos). Para la nota del reporte."""
    query = db.query(func.count(Income.id), func.coalesce(func.sum(Income.subtotal), 0)).filter(
        Income.organization_id == organization_id,
        Income.exclude_from_revenue.is_(True),
        Income.status == "PAID",
    )
    if start is not None:
        query = query.filter(Income.date >= start)
    if end is not None:
        query = query.filter(Income.date <= end)
    if business_unit_id:
        query = query.filter(Income.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        query = query.filter(Income.fiscal_entity_id == fiscal_entity_id)
    count, total = query.one()
    return {"count": int(count or 0), "total": Decimal(total or 0)}


def excluded_revenue_total(
    db: Session,
    organization_id: str,
    project_ids: list[str],
    start: date_type | None,
    end: date_type | None,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    flagged_incomes: bool = False,
) -> Decimal:
    lines = excluded_revenue_lines(
        db,
        organization_id,
        project_ids,
        start,
        end,
        business_unit_id=business_unit_id,
        fiscal_entity_id=fiscal_entity_id,
        flagged_incomes=flagged_incomes,
    )
    return sum((row["amount"] for row in lines), Decimal("0"))


def _subtract_lines(lines: list[dict], minus: list[dict]) -> list[dict]:
    """Resta por cuenta; una cuenta que queda en cero desaparece, como en el libro."""
    if not minus:
        return lines
    removed = {row["code"]: row["amount"] for row in minus}
    result = []
    for row in lines:
        amount = row["amount"] - removed.get(row["code"], Decimal("0"))
        if amount != 0:
            result.append({**row, "amount": amount})
    return result


def balance_sheet(
    db: Session,
    organization_id: str,
    as_of: date_type,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
) -> dict:
    # El balance es el libro: incluye las pólizas de cierre. Tras cerrar un año,
    # 3200 trae su resultado y "3999" sólo muestra lo que aún no se cierra.
    dims = {"business_unit_id": business_unit_id, "fiscal_entity_id": fiscal_entity_id}
    assets = _lines_by_account(db, organization_id, ("ASSET",), end=as_of, include_closing=True, **dims)
    liabilities = _lines_by_account(db, organization_id, ("LIABILITY",), end=as_of, include_closing=True, **dims)
    equity = _lines_by_account(db, organization_id, ("EQUITY",), end=as_of, include_closing=True, **dims)

    total_assets = sum((row["amount"] for row in assets), Decimal("0"))
    total_liabilities = sum((row["amount"] for row in liabilities), Decimal("0"))
    total_equity_accounts = sum((row["amount"] for row in equity), Decimal("0"))

    # Resultado del ejercicio (ingresos - gastos) vive en capital hasta el cierre.
    revenue = account_type_balance(db, organization_id, "REVENUE", end=as_of, include_closing=True, **dims)
    expenses = account_type_balance(db, organization_id, "EXPENSE", end=as_of, include_closing=True, **dims)
    period_result = revenue - expenses
    if period_result != 0:
        equity = [*equity, {"code": "3999", "name": "Resultado del periodo", "type": "EQUITY", "amount": period_result}]
    total_equity = total_equity_accounts + period_result

    return {
        "as_of": as_of,
        "assets": assets,
        "liabilities": liabilities,
        "equity": equity,
        "total_assets": total_assets,
        "total_liabilities": total_liabilities,
        "total_equity": total_equity,
        "balanced": total_assets == total_liabilities + total_equity,
    }


def cash_flow(
    db: Session,
    organization_id: str,
    start: date_type,
    end: date_type,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
) -> dict:
    def _flows(until: date_type | None, since: date_type | None) -> tuple[Decimal, Decimal]:
        query = db.query(
            FinancialTransaction.transaction_type,
            func.coalesce(func.sum(FinancialTransaction.amount), 0),
        ).filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.status == "ACTIVE",
            # El ajuste de apertura ya viaja en `opening_balance`; contarlo aquí lo
            # duplicaría. La regularización contra patrimonio va en su renglón.
            not_balance_adjustment(),
            *transaction_filters(business_unit_id, fiscal_entity_id),
        )
        if since is not None:
            query = query.filter(FinancialTransaction.date >= since)
        if until is not None:
            query = query.filter(FinancialTransaction.date <= until)
        inflows = Decimal("0")
        outflows = Decimal("0")
        for transaction_type, amount in query.group_by(FinancialTransaction.transaction_type).all():
            if transaction_type in INFLOW_TYPES:
                inflows += Decimal(amount or 0)
            else:
                outflows += Decimal(amount or 0)
        return inflows, outflows

    def _adjustments(until: date_type | None, since: date_type | None) -> Decimal:
        """Neto de las regularizaciones contra patrimonio (L4-5): cambian el
        dinero en su fecha, pero no son entrada ni salida de la operación."""
        query = db.query(
            FinancialTransaction.transaction_type,
            func.coalesce(func.sum(FinancialTransaction.amount), 0),
        ).filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.status == "ACTIVE",
            FinancialTransaction.source_type == EQUITY_REGULARIZATION_SOURCE,
            *transaction_filters(business_unit_id, fiscal_entity_id),
        )
        if since is not None:
            query = query.filter(FinancialTransaction.date >= since)
        if until is not None:
            query = query.filter(FinancialTransaction.date <= until)
        net = Decimal("0")
        for transaction_type, amount in query.group_by(FinancialTransaction.transaction_type).all():
            net += Decimal(amount or 0) if transaction_type in INFLOW_TYPES else -Decimal(amount or 0)
        return net

    opening_query = db.query(func.coalesce(func.sum(FinancialAccount.opening_balance), 0)).filter(
        FinancialAccount.organization_id == organization_id,
        FinancialAccount.deleted_at.is_(None),
    )
    # Los saldos iniciales son de las cajas: por unidad, sólo las suyas; por
    # entidad no hay forma de repartirlos, así que no se cuentan.
    if business_unit_id:
        opening_query = opening_query.filter(FinancialAccount.business_unit_id == business_unit_id)
    opening_from_accounts = Decimal((opening_query.scalar() if not fiscal_entity_id else 0) or 0)
    # Los saldos iniciales existen desde la fecha de corte. Un periodo que
    # empieza antes no los trae al inicio: si el corte cae dentro, entran ese
    # día (`opening_in_period`); si cae después, no cuentan.
    organization = db.get(Organization, organization_id)
    cutoff = organization.opening_date if organization else None
    opening_at_start = opening_from_accounts
    opening_in_period = Decimal("0")
    if cutoff is not None and cutoff > start:
        opening_at_start = Decimal("0")
        if cutoff <= end:
            opening_in_period = opening_from_accounts
    inflows_before, outflows_before = _flows(until=None, since=None)
    # opening = saldos iniciales + neto de movimientos ANTERIORES al periodo
    inflows_pre, outflows_pre = _flows(until=None, since=start)
    net_before_period = (inflows_before - outflows_before) - (inflows_pre - outflows_pre)
    adjustments_before = _adjustments(until=None, since=None) - _adjustments(until=None, since=start)
    opening_cash = opening_at_start + net_before_period + adjustments_before

    inflows, outflows = _flows(until=end, since=start)
    adjustments = _adjustments(until=end, since=start)
    return {
        "start": start,
        "end": end,
        "opening_cash": opening_cash,
        "opening_in_period": opening_in_period,
        "opening_date": cutoff,
        "inflows": inflows,
        "outflows": outflows,
        # Regularizaciones contra patrimonio del periodo (neto, con signo).
        "equity_adjustments": adjustments,
        "closing_cash": opening_cash + opening_in_period + inflows - outflows + adjustments,
    }


def vat_report(
    db: Session,
    organization_id: str,
    start: date_type,
    end: date_type,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
) -> dict:
    """IVA del periodo por flujo de efectivo: sólo lo cobrado y lo pagado se declara.
    Por contribuyente es el insumo de su declaración; por unidad, informativo."""
    from app.services.accounting.coa import (
        CODE_VAT_CHARGED_COLLECTED,
        CODE_VAT_CHARGED_PENDING,
        CODE_VAT_CREDITABLE_PAID,
        CODE_VAT_CREDITABLE_PENDING,
    )

    def movement(code: str, since: date_type | None, until: date_type) -> Decimal:
        """Saldo neto de una cuenta de IVA en el periodo (naturaleza de la cuenta)."""
        query = (
            db.query(
                func.coalesce(func.sum(JournalEntryLine.debit), 0),
                func.coalesce(func.sum(JournalEntryLine.credit), 0),
            )
            .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
            .join(Account, Account.id == JournalEntryLine.account_id)
            .filter(
                JournalEntry.organization_id == organization_id,
                JournalEntry.status == "POSTED",
                Account.code == code,
                JournalEntry.date <= until,
                *entry_filters(business_unit_id, fiscal_entity_id),
            )
        )
        if since is not None:
            query = query.filter(JournalEntry.date >= since)
        debit, credit = query.one()
        debit, credit = Decimal(debit or 0), Decimal(credit or 0)
        # 2190/2191 son pasivo (naturaleza acreedora); 1190/1191 activo (deudora).
        return credit - debit if code.startswith("2") else debit - credit

    from app.services.accounting.coa import CODE_ISR_WITHHELD, CODE_VAT_WITHHELD

    charged = movement(CODE_VAT_CHARGED_COLLECTED, start, end)
    creditable = movement(CODE_VAT_CREDITABLE_PAID, start, end)
    difference = charged - creditable
    by_treatment = {
        "expenses": _treatment_breakdown(db, organization_id, "expense", start, end, business_unit_id, fiscal_entity_id),
        "income": _treatment_breakdown(db, organization_id, "income", start, end, business_unit_id, fiscal_entity_id),
    }

    return {
        "start": start,
        "end": end,
        "vat_charged": charged,
        "vat_creditable": creditable,
        "difference": difference,
        "to_pay": difference if difference > 0 else Decimal("0"),
        "in_favor": -difference if difference < 0 else Decimal("0"),
        # Informativos: aún no se declaran porque no se han cobrado/pagado.
        "vat_pending_collection": movement(CODE_VAT_CHARGED_PENDING, None, end),
        "vat_pending_payment": movement(CODE_VAT_CREDITABLE_PENDING, None, end),
        # R2·HU-05: retenciones hechas a proveedores en el periodo (se enteran al SAT).
        "isr_withheld": movement(CODE_ISR_WITHHELD, start, end),
        "vat_withheld": movement(CODE_VAT_WITHHELD, start, end),
        # Base de lo pagado y cobrado de contado, por tratamiento de IVA. No
        # incluye abonos a cuentas por pagar o cobrar (su IVA sí está arriba).
        "by_treatment": by_treatment,
        "unclassified_count": sum(
            row["operations"] for side in by_treatment.values() for row in side if row["treatment"] == "UNCLASSIFIED"
        ),
    }


TREATMENT_ORDER = ("TAXED", "ZERO_RATED", "EXEMPT", "NOT_OBJECT", "UNCLASSIFIED")


def _treatment_breakdown(
    db: Session,
    organization_id: str,
    kind: str,
    start: date_type,
    end: date_type,
    business_unit_id: str | None,
    fiscal_entity_id: str | None,
) -> list[dict]:
    from app.models.expense import Expense
    from app.models.income import Income

    model = Expense if kind == "expense" else Income
    query = db.query(
        model.tax_treatment,
        model.tax_rate,
        func.count(model.id),
        func.coalesce(func.sum(model.subtotal), 0),
        func.coalesce(func.sum(model.tax_amount), 0),
    ).filter(
        model.organization_id == organization_id,
        model.status == "PAID",
        model.date >= start,
        model.date <= end,
    )
    if business_unit_id:
        query = query.filter(model.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        query = query.filter(model.fiscal_entity_id == fiscal_entity_id)
    rows = query.group_by(model.tax_treatment, model.tax_rate).all()
    result = [
        {
            "treatment": treatment,
            "rate": Decimal(rate),
            "operations": int(count),
            "base": Decimal(base),
            "tax": Decimal(tax),
        }
        for treatment, rate, count, base, tax in rows
    ]
    order = {treatment: index for index, treatment in enumerate(TREATMENT_ORDER)}
    return sorted(result, key=lambda row: (order.get(row["treatment"], 99), -row["rate"]))


def _recurring_assumptions(
    db: Session, organization_id: str, today: date_type, horizon: date_type
) -> list[dict]:
    """Lo que las reglas recurrentes harían en el horizonte: un SUPUESTO.

    Una regla no registra nada (sólo propone un borrador que alguien aprueba),
    así que su monto no es un compromiso todavía. Se cuenta cada mes que aún no
    tiene un borrador aprobado o rechazado: el aprobado ya es una operación
    registrada (cuenta por pagar/cobrar o dinero movido) y el rechazado es una
    decisión humana. Un borrador que espera aprobación sigue siendo supuesto.
    """
    import calendar

    from app.domains.recurring.service import has_due_terms, origin_key
    from app.models.agent import AgentProposal
    from app.models.recurring import RecurringRule

    rules = (
        db.query(RecurringRule)
        .filter(RecurringRule.organization_id == organization_id, RecurringRule.status == "ACTIVE")
        .order_by(RecurringRule.day_of_month, RecurringRule.created_at)
        .all()
    )
    if not rules:
        return []
    # Desde el mes anterior: una regla con plazo de este mes pasado aún puede vencer.
    months: list[tuple[int, int]] = []
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    while (year, month) <= (horizon.year, horizon.month):
        months.append((year, month))
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    keys = [origin_key(rule.id, y, m) for rule in rules for (y, m) in months]
    settled = {
        origin
        for (origin,) in db.query(AgentProposal.origin).filter(
            AgentProposal.organization_id == organization_id,
            AgentProposal.origin.in_(keys),
            AgentProposal.status != "PROPOSED",
        )
    }
    items: list[dict] = []
    for rule in rules:
        sign = Decimal("1") if rule.kind == "INCOME" else Decimal("-1")
        for y, m in months:
            if origin_key(rule.id, y, m) in settled:
                continue
            nominal = date_type(y, m, min(rule.day_of_month, calendar.monthrange(y, m)[1]))
            due = nominal + timedelta(days=rule.due_days) if has_due_terms(rule) else nominal
            # Del mes anterior sólo cuenta lo que vence de hoy en adelante; lo
            # de este mes que ya pasó y no se registró, se asume para hoy.
            if (y, m) < (today.year, today.month) and due < today:
                continue
            when = max(due, today)
            if when > horizon:
                continue
            items.append(
                {
                    "date": when,
                    "change": Decimal(rule.amount) * sign,
                    "description": rule.description,
                    "basis": "assumption",
                    "source": "recurring",
                    "source_id": rule.id,
                    "assumption": "Regla recurrente: aún no es una operación registrada.",
                }
            )
    items.sort(key=lambda item: item["date"])
    return items


def cash_projection(db: Session, organization_id: str, days: int = 90) -> dict:
    """Proyección de liquidez con lo YA comprometido: no es un pronóstico.

    Parte del efectivo disponible de hoy y camina hacia adelante sumando los
    cobros esperados y restando los pagos comprometidos en su fecha de
    vencimiento. Lo vencido se considera exigible de inmediato.

    R1·HU-22.a · Registrado vs. supuestos. Cada punto dice su base:
    - `registered`: saldos de cuentas disponibles, cuentas por cobrar y por
      pagar abiertas. Son las únicas que mueven `points`, `projected_cash` y
      `shortfall_date` (la cuenta de siempre, sin cambios).
    - `assumption`: lo que todavía no está registrado (hoy, los meses de las
      reglas recurrentes sin borrador aprobado). Viven aparte en
      `assumptions`, con su propia línea `assumptions.points` que parte de la
      registrada; nunca se mezclan con lo disponible ni adelantan la alerta.
    """
    from app.core.company_date import organization_today
    from app.models.financial_account import FinancialAccount, available_condition
    from app.models.payable import Payable
    from app.models.receivable import Receivable

    today = organization_today(db, organization_id)
    horizon = today + timedelta(days=days)

    # Se parte de lo disponible: lo que un procesador aún no deposita no se
    # puede gastar mañana.
    opening = Decimal(
        db.query(func.coalesce(func.sum(FinancialAccount.current_balance), 0))
        .filter(
            FinancialAccount.organization_id == organization_id,
            FinancialAccount.deleted_at.is_(None),
            FinancialAccount.active.is_(True),
            available_condition(),
        )
        .scalar()
        or 0
    )

    def pending(model, sign: int, source: str) -> list[dict]:
        rows = (
            db.query(model.id, model.due_date, model.amount, model.amount_paid, model.description)
            .filter(
                model.organization_id == organization_id,
                model.status.in_(("OPEN", "PARTIAL")),
                model.due_date <= horizon,
            )
            .all()
        )
        items = []
        for item_id, due_date, amount, paid, description in rows:
            balance = Decimal(amount) - Decimal(paid)
            if balance <= 0:
                continue
            # Lo vencido ya es exigible: se coloca en el día de hoy.
            items.append(
                {
                    "date": max(due_date, today),
                    "change": balance * sign,
                    "description": description,
                    "source": source,
                    "source_id": item_id,
                }
            )
        return items

    movements = pending(Receivable, 1, "receivable") + pending(Payable, -1, "payable")
    movements.sort(key=lambda item: item["date"])

    balance = opening
    points: list[dict] = [
        {"date": today, "balance": balance, "change": Decimal("0"), "basis": "registered", "source": "opening"}
    ]
    shortfall: date_type | None = None
    inflows = Decimal("0")
    outflows = Decimal("0")

    for movement in movements:
        change = movement["change"]
        balance += change
        if change > 0:
            inflows += change
        else:
            outflows += -change
        if shortfall is None and balance < 0:
            shortfall = movement["date"]
        # El concepto viaja con el punto: la agenda de compromisos del terminal
        # necesita decir QUÉ vence, no sólo cuánto queda; el origen, de dónde sale.
        points.append({**movement, "balance": balance, "basis": "registered"})

    # Supuestos: aparte. Su línea suma lo registrado y lo supuesto por fecha,
    # para que la UI la dibuje distinta y nunca reemplace a la registrada.
    assumed = _recurring_assumptions(db, organization_id, today, horizon)
    assumed_in = sum((item["change"] for item in assumed if item["change"] > 0), Decimal("0"))
    assumed_out = sum((-item["change"] for item in assumed if item["change"] < 0), Decimal("0"))
    combined_points: list[dict] = []
    combined_shortfall: date_type | None = None
    if assumed:
        running = opening
        merged = sorted(
            [(m["date"], 0, m["change"]) for m in movements] + [(a["date"], 1, a["change"]) for a in assumed],
            key=lambda item: (item[0], item[1]),
        )
        combined_points.append({"date": today, "balance": running})
        for when, _order, change in merged:
            running += change
            if combined_shortfall is None and running < 0:
                combined_shortfall = when
            combined_points.append({"date": when, "balance": running})
    assumption_items = []
    running_assumed = Decimal("0")
    for item in assumed:
        running_assumed += item["change"]
        assumption_items.append({**item, "cumulative": running_assumed})

    return {
        "start": today,
        "end": horizon,
        "opening_cash": opening,
        "expected_inflows": inflows,
        "expected_outflows": outflows,
        "projected_cash": balance,
        # El día en que el dinero no alcanza: la alerta que nadie más da.
        "shortfall_date": shortfall,
        "points": points,
        # R1·HU-22.a: los dos totales, por separado.
        "registered": {
            "opening_cash": opening,
            "inflows": inflows,
            "outflows": outflows,
            "projected_cash": balance,
            "shortfall_date": shortfall,
        },
        "assumptions": {
            "items": assumption_items,
            "inflows": assumed_in,
            "outflows": assumed_out,
            "net": assumed_in - assumed_out,
            # Registrado + supuestos: sólo como escenario, nunca como disponible.
            "projected_cash_with_assumptions": balance + assumed_in - assumed_out,
            "shortfall_date_with_assumptions": combined_shortfall if assumed else shortfall,
            "points": combined_points,
            "explanation": (
                "Los supuestos son montos que aún no están registrados como operaciones: "
                "las reglas recurrentes de los meses que todavía no tienen un borrador "
                "aprobado. No cuentan como dinero disponible ni mueven la alerta de faltante."
            ),
        },
    }


# Tramos de antigüedad medidos desde el vencimiento. "Por vencer" es lo que
# todavía no es exigible: mezclarlo con lo vencido esconde el problema real.
AGING_BUCKETS = (
    ("Por vencer", 0),
    ("1-30", 30),
    ("31-60", 60),
    ("61-90", 90),
    ("+90", None),
)


def _average_days_as_of(
    db: Session,
    organization_id: str,
    model,
    collection_type: str,
    as_of: date_type,
) -> int | None:
    """Antigüedad promedio como estaba la cartera en `as_of`.

    Se reconstruye desde los movimientos: el saldo de entonces es el monto menos
    los cobros con fecha ≤ as_of. Una cuenta ya liquidada hoy cuenta si estaba
    abierta entonces; una emitida después, no existe en la foto.
    """
    from datetime import datetime, time, timezone

    from app.models.transaction import FinancialTransaction

    as_of_end = datetime.combine(as_of, time.max, tzinfo=timezone.utc)

    rows = (
        db.query(model.id, model.due_date, model.amount, model.cancelled_at)
        .filter(
            model.organization_id == organization_id,
            model.date <= as_of,
        )
        .all()
    )
    if not rows:
        # Sin cartera entonces no hay base: None, que no es lo mismo que 0 días.
        return None

    collected = dict(
        db.query(
            FinancialTransaction.source_id,
            func.coalesce(func.sum(FinancialTransaction.amount), 0),
        )
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.transaction_type == collection_type,
            FinancialTransaction.status == "ACTIVE",
            FinancialTransaction.date <= as_of,
        )
        .group_by(FinancialTransaction.source_id)
        .all()
    )

    weighted = Decimal("0")
    total = Decimal("0")
    for row_id, due_date, amount, cancelled_at in rows:
        if cancelled_at is not None:
            cancelled = cancelled_at if cancelled_at.tzinfo else cancelled_at.replace(tzinfo=timezone.utc)
            if cancelled <= as_of_end:
                continue
        balance = Decimal(amount) - Decimal(collected.get(row_id, 0))
        if balance <= 0:
            continue
        days_late = max((as_of - due_date).days, 0)
        weighted += Decimal(days_late) * balance
        total += balance

    return int(weighted / total) if total > 0 else None


def aging_report(db: Session, organization_id: str, kind: str = "receivable") -> dict:
    """Antigüedad de saldos por contraparte, más los días promedio de cobro.

    `kind` es "receivable" (quién te debe) o "payable" (a quién le debes). Los
    tramos se miden desde el vencimiento: lo que aún no vence cae en 0-30 con
    días 0, porque todavía no es antigüedad.
    """
    from app.models.contact import Customer, Vendor
    from app.models.payable import Payable
    from app.models.receivable import Receivable

    if kind == "payable":
        model, contact_model, contact_field = Payable, Vendor, Payable.vendor_id
    else:
        model, contact_model, contact_field = Receivable, Customer, Receivable.customer_id

    today = date_type.today()

    rows = (
        db.query(
            contact_field,
            contact_model.name,
            model.due_date,
            model.date,
            model.amount,
            model.amount_paid,
        )
        .join(contact_model, contact_model.id == contact_field)
        .filter(
            model.organization_id == organization_id,
            model.status.in_(("OPEN", "PARTIAL")),
        )
        .all()
    )

    by_contact: dict[str, dict] = {}
    totals = {label: Decimal("0") for label, _limit in AGING_BUCKETS}
    grand_total = Decimal("0")
    overdue_total = Decimal("0")
    # Para el DSO: suma ponderada de (días de antigüedad × saldo).
    weighted_days = Decimal("0")

    for contact_id, contact_name, due_date, _issued, amount, paid in rows:
        balance = Decimal(amount) - Decimal(paid)
        if balance <= 0:
            continue

        days_late = max((today - due_date).days, 0)
        label = next(
            name for name, limit in AGING_BUCKETS if limit is None or days_late <= limit
        )

        entry = by_contact.setdefault(
            contact_id,
            {
                "contact_id": contact_id,
                "name": contact_name,
                "total": Decimal("0"),
                "oldest_days": 0,
                **{name: Decimal("0") for name, _limit in AGING_BUCKETS},
            },
        )
        entry[label] += balance
        entry["total"] += balance
        entry["oldest_days"] = max(entry["oldest_days"], days_late)

        totals[label] += balance
        grand_total += balance
        weighted_days += Decimal(days_late) * balance
        if days_late > 0:
            overdue_total += balance

    contacts = sorted(by_contact.values(), key=lambda item: item["total"], reverse=True)
    average_days = int(weighted_days / grand_total) if grand_total > 0 else 0

    collection_type = "PAYABLE_PAYMENT" if kind == "payable" else "RECEIVABLE_COLLECTION"
    previous_average_days = _average_days_as_of(
        db, organization_id, model, collection_type, today - timedelta(days=30)
    )

    return {
        "as_of": today,
        "kind": kind,
        "buckets": [name for name, _limit in AGING_BUCKETS],
        "contacts": contacts,
        "totals": totals,
        "total": grand_total,
        "overdue": overdue_total,
        # Días promedio ponderados por saldo: cuánto tarda en promedio tu dinero.
        "average_days": average_days,
        # La misma métrica hace 30 días: sin comparación, un número es un adorno.
        "previous_average_days": previous_average_days,
    }


def net_worth(db: Session, organization_id: str, months: int = 12) -> dict:
    """Patrimonio neto: lo que tienes menos lo que debes, y cómo ha evolucionado.

    Es el Balance General dicho en el idioma del dueño. Los saldos se toman del
    libro al cierre de cada mes, así que cuadran con la contabilidad por
    construcción — no son una tabla paralela.
    """
    from calendar import monthrange

    today = date_type.today()

    def month_end(offset: int) -> date_type:
        index = today.year * 12 + (today.month - 1) - offset
        year, month = divmod(index, 12)
        month += 1
        last_day = monthrange(year, month)[1]
        # El mes en curso se corta hoy: proyectar al día 31 inventaría saldos.
        return min(date_type(year, month, last_day), today)

    def snapshot(as_of: date_type) -> tuple[Decimal, Decimal]:
        assets = account_type_balance(db, organization_id, "ASSET", end=as_of)
        liabilities = account_type_balance(db, organization_id, "LIABILITY", end=as_of)
        return assets, liabilities

    series = []
    for offset in range(months - 1, -1, -1):
        as_of = month_end(offset)
        assets, liabilities = snapshot(as_of)
        series.append(
            {
                "month": as_of.strftime("%Y-%m"),
                "assets": assets,
                "liabilities": liabilities,
                "net_worth": assets - liabilities,
            }
        )

    current = balance_sheet(db, organization_id, today)
    net = Decimal(current["total_assets"]) - Decimal(current["total_liabilities"])

    previous = series[-2]["net_worth"] if len(series) > 1 else Decimal("0")
    change = net - Decimal(previous)

    return {
        "as_of": today,
        "assets": current["assets"],
        "liabilities": current["liabilities"],
        "total_assets": current["total_assets"],
        "total_liabilities": current["total_liabilities"],
        "net_worth": net,
        "change_vs_previous_month": change,
        "series": series,
    }


def cash_series(db: Session, organization_id: str, days: int = 90, business_unit_id: str | None = None) -> dict:
    """La historia diaria del efectivo, reconstruida hacia atrás desde hoy.

    Con `business_unit_id`, sólo las cajas de esa unidad: la curva de Morelos.

    Se parte del saldo ACTUAL de las cuentas de activo —la cifra que el usuario
    puede verificar a ojo en su tablero— y se desanda con los movimientos por
    día. Así el último punto siempre cuadra con la realidad, y cualquier error
    quedaría en el pasado remoto, no en el número que importa.

    Las tarjetas no participan: son deuda, y mezclarlas dibujaría una curva de
    "efectivo" que nadie tiene. Los procesadores de pagos tampoco entran a la
    curva de disponible: van en su propia serie `in_transit`, que sólo
    aparece si la empresa tiene alguno.
    """
    from datetime import timedelta

    from app.models.financial_account import (
        AVAILABLE_ACCOUNT_TYPES,
        IN_TRANSIT_ACCOUNT_TYPES,
        FinancialAccount,
        is_control,
    )
    from app.models.transaction import (
        EQUITY_REGULARIZATION_SOURCE,
        INFLOW_TYPES,
        OPENING_ADJUSTMENT_SOURCE,
        FinancialTransaction,
    )

    today = date_type.today()
    start = today - timedelta(days=days - 1)

    accounts_query = db.query(FinancialAccount).filter(
        FinancialAccount.organization_id == organization_id,
        FinancialAccount.deleted_at.is_(None),
        FinancialAccount.active.is_(True),
        FinancialAccount.type.in_(AVAILABLE_ACCOUNT_TYPES + IN_TRANSIT_ACCOUNT_TYPES),
    )
    if business_unit_id:
        accounts_query = accounts_query.filter(FinancialAccount.business_unit_id == business_unit_id)
    all_accounts = accounts_query.order_by(FinancialAccount.created_at).all()
    # Las cuentas de control (L3-4) no son dinero gastable: fuera de la curva.
    all_accounts = [account for account in all_accounts if not is_control(account)]
    accounts = [account for account in all_accounts if account.type in AVAILABLE_ACCOUNT_TYPES]
    processors = [account for account in all_accounts if account.type in IN_TRANSIT_ACCOUNT_TYPES]
    account_ids = [account.id for account in all_accounts]

    # Un solo query agrupado por (cuenta, día): alimenta la curva global y las
    # sparklines por cuenta sin N consultas.
    rows = (
        db.query(
            FinancialTransaction.financial_account_id,
            FinancialTransaction.date,
            FinancialTransaction.transaction_type,
            FinancialTransaction.source_type,
            func.coalesce(func.sum(FinancialTransaction.amount), 0),
        )
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.financial_account_id.in_(account_ids or [""]),
            FinancialTransaction.date >= start,
        )
        .group_by(
            FinancialTransaction.financial_account_id,
            FinancialTransaction.date,
            FinancialTransaction.transaction_type,
            FinancialTransaction.source_type,
        )
        .all()
    )

    per_account_delta: dict[str, dict[date_type, Decimal]] = {aid: {} for aid in account_ids}
    inflows_by_day: dict[date_type, Decimal] = {}
    outflows_by_day: dict[date_type, Decimal] = {}
    available_ids = {account.id for account in accounts}
    for account_id, day, tx_type, source_type, amount in rows:
        amount = Decimal(amount)
        signed = amount if tx_type in INFLOW_TYPES else -amount
        per_account_delta[account_id][day] = (
            per_account_delta[account_id].get(day, Decimal("0")) + signed
        )
        # Lo que entra al procesador todavía no es entrada de efectivo; un
        # ajuste de apertura o una regularización contra patrimonio mueven el
        # saldo pero no son entrada ni salida.
        if account_id not in available_ids or source_type in (OPENING_ADJUSTMENT_SOURCE, EQUITY_REGULARIZATION_SOURCE):
            continue
        if tx_type in INFLOW_TYPES:
            inflows_by_day[day] = inflows_by_day.get(day, Decimal("0")) + amount
        else:
            outflows_by_day[day] = outflows_by_day.get(day, Decimal("0")) + amount

    day_list = [start + timedelta(days=offset) for offset in range(days)]

    def walk_back(current: Decimal, deltas: dict[date_type, Decimal]) -> list[Decimal]:
        balances: list[Decimal] = []
        running = current
        for day in reversed(day_list):
            balances.append(running)
            running -= deltas.get(day, Decimal("0"))
        balances.reverse()
        return balances

    def total_series(group: list) -> list[Decimal]:
        now = sum((Decimal(a.current_balance) for a in group), Decimal("0"))
        deltas: dict[date_type, Decimal] = {}
        for account in group:
            for day, value in per_account_delta[account.id].items():
                deltas[day] = deltas.get(day, Decimal("0")) + value
        return walk_back(now, deltas)

    total_now = sum((Decimal(a.current_balance) for a in accounts), Decimal("0"))
    balances = total_series(accounts)

    points = [
        {
            "date": day,
            "balance": balance,
            "inflow": inflows_by_day.get(day, Decimal("0")),
            "outflow": outflows_by_day.get(day, Decimal("0")),
        }
        for day, balance in zip(day_list, balances, strict=False)
    ]

    account_rows = []
    for account in accounts:
        series = walk_back(Decimal(account.current_balance), per_account_delta[account.id])
        account_rows.append(
            {
                "id": account.id,
                "name": account.name,
                "type": account.type,
                "balance": Decimal(account.current_balance),
                "series": series,
                "change": series[-1] - series[0],
            }
        )

    # Runway: cuántos meses aguanta el efectivo a la quema neta de los últimos
    # 90 días. Con flujo positivo no hay cuenta regresiva que inventar.
    burn_window = min(days, 90)
    window_start = today - timedelta(days=burn_window - 1)
    net = sum(
        (
            (p["inflow"] - p["outflow"])
            for p in points
            if p["date"] >= window_start
        ),
        Decimal("0"),
    )
    avg_monthly_burn = None
    runway_months = None
    if net < 0:
        avg_monthly_burn = (-net) * Decimal("30") / Decimal(burn_window)
        if avg_monthly_burn > 0:
            runway_months = total_now / avg_monthly_burn

    result = {
        "start": start,
        "end": today,
        "points": points,
        "accounts": account_rows,
        "avg_monthly_burn": avg_monthly_burn,
        "runway_months": (
            runway_months.quantize(Decimal("0.1")) if runway_months is not None else None
        ),
    }
    if processors:
        # La serie de tránsito sólo existe si hay procesadores: una empresa
        # sin NetPay recibe exactamente la respuesta de siempre.
        result["in_transit"] = [
            {"date": day, "balance": balance}
            for day, balance in zip(day_list, total_series(processors), strict=False)
        ]
    return result


def category_series(
    db: Session,
    organization_id: str,
    months: int = 6,
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """Gasto pagado por categoría y mes, SIN IVA — consistente con el P&L.

    Las subcategorías suman en su padre (L3-5). Con ``parent_id`` la serie se
    abre en las subcategorías de ese padre; lo capturado directo en el padre
    aparece con su propio nombre.
    """
    from sqlalchemy.orm import aliased

    from app.models.category import Category
    from app.models.expense import Expense

    from app.services.expense_allocation import allocation

    parent = aliased(Category)
    # Punto 3: un gasto repartido suma en la categoría y unidad de cada renglón.
    split = allocation(organization_id)

    dimension_filters = []
    if business_unit_id:
        dimension_filters.append(split.c.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        dimension_filters.append(Expense.fiscal_entity_id == fiscal_entity_id)

    today = date_type.today()
    index = today.year * 12 + (today.month - 1) - (months - 1)
    year, month = divmod(index, 12)
    start = date_type(year, month + 1, 1)

    month_expr = (
        func.strftime("%Y-%m", Expense.date)
        if db.bind.dialect.name == "sqlite"
        else func.to_char(Expense.date, "YYYY-MM")
    ).label("month")
    if parent_id:
        # Abrir un padre: sus hijas por nombre, más lo capturado en él.
        label = Category.name
        dimension_filters.append(or_(Category.id == parent_id, Category.parent_id == parent_id))
    else:
        label = func.coalesce(parent.name, Category.name)
    label = label.label("category")
    rows = (
        db.query(
            label,
            month_expr,
            func.coalesce(func.sum(split.c.subtotal), 0),
        )
        .select_from(Expense)
        .join(split, split.c.expense_id == Expense.id)
        .join(Category, Category.id == split.c.category_id)
        .outerjoin(parent, and_(parent.id == Category.parent_id, parent.organization_id == organization_id))
        .filter(
            Expense.organization_id == organization_id,
            Category.organization_id == organization_id,
            Expense.status == "PAID",
            Expense.date >= start,
            *dimension_filters,
        )
        .group_by(label, month_expr)
        .all()
    )

    month_keys = []
    for offset in range(months):
        idx = start.year * 12 + (start.month - 1) + offset
        y, m = divmod(idx, 12)
        month_keys.append(f"{y:04d}-{m + 1:02d}")

    categories = sorted({name for name, _month, _amount in rows})
    by_month: dict[str, dict] = {key: {"month": key} for key in month_keys}
    for name, month_key, amount in rows:
        if month_key in by_month:
            by_month[month_key][name] = Decimal(amount)
    for key in month_keys:
        for name in categories:
            by_month[key].setdefault(name, Decimal("0"))

    return {"categories": categories, "points": [by_month[key] for key in month_keys]}
