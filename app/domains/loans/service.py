"""Préstamos: alta, tabla de amortización y pagos que separan capital de interés.

Todo el módulo existe por una sola razón contable: el pago de un crédito no es
gasto. La parte que reduce la deuda no toca el resultado; sólo el interés sí.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.loan import Loan, LoanPayment
from app.services.accounting.engine import _quantize, assert_period_open
from app.services.accounting.rules import loan_payment_entry, loan_received_entry
from app.services.change_log import record_change, snapshot
from app.services.operation_dates import assert_not_future
from app.services.accounting.coa import CODE_OPENING_BRIDGE
from app.services.reversals import entry_line_total, live_source_entries, reverse_for_edit
from app.services.transactions import account_ledger_code, get_locked_account, record_transaction

# Datos que sólo describen el crédito: se corrigen siempre.
DESCRIPTIVE_FIELDS = ("lender", "description", "notes", "payment_day")
# Datos que definen la deuda y su amortización: sólo sin pagos, con motivo.
FINANCIAL_FIELDS = ("principal", "annual_rate", "term_months", "start_date", "financial_account_id")
# De éstos depende la póliza de alta: si cambian, se revierte y se reasienta.
RECEIPT_FIELDS = ("principal", "start_date", "financial_account_id")


def monthly_rate(annual_rate: Decimal) -> Decimal:
    return Decimal(annual_rate) / Decimal("12")


def monthly_payment(principal: Decimal, annual_rate: Decimal, term_months: int) -> Decimal:
    """Pago fijo del sistema francés. Sin tasa, es simplemente el capital entre plazos."""
    principal = Decimal(principal)
    rate = monthly_rate(annual_rate)
    if term_months <= 0:
        raise ValueError("El plazo debe ser de al menos un mes.")
    if rate == 0:
        return _quantize(principal / Decimal(term_months))
    factor = (Decimal("1") + rate) ** term_months
    return _quantize(principal * rate * factor / (factor - Decimal("1")))


def amortization_schedule(
    principal: Decimal,
    annual_rate: Decimal,
    term_months: int,
    start_date: date_type,
    payment_day: int | None = None,
) -> list[dict]:
    """Tabla completa: cuánto de cada pago es interés y cuánto baja la deuda.

    La última cuota absorbe el redondeo para que el saldo termine exactamente en
    cero; de otro modo quedarían centavos de deuda fantasma.
    """
    payment = monthly_payment(principal, annual_rate, term_months)
    rate = monthly_rate(annual_rate)
    balance = _quantize(Decimal(principal))
    rows: list[dict] = []

    for number in range(1, term_months + 1):
        interest = _quantize(balance * rate)
        capital = payment - interest
        if number == term_months or capital >= balance:
            capital = balance
            payment_now = capital + interest
        else:
            payment_now = payment
        balance = _quantize(balance - capital)
        index = start_date.year * 12 + (start_date.month - 1) + number
        year, month = divmod(index, 12)
        rows.append(
            {
                "number": number,
                "due_date": date_type(year, month + 1, min(payment_day or start_date.day, 28)),
                "payment": payment_now,
                "principal": capital,
                "interest": interest,
                "balance": balance,
            }
        )
        if balance <= 0:
            break
    return rows


def create_loan(
    db: Session,
    organization_id: str,
    *,
    lender: str,
    description: str,
    principal: Decimal,
    annual_rate: Decimal,
    term_months: int,
    start_date: date_type,
    financial_account_id: str | None = None,
    payment_day: int = 1,
    notes: str | None = None,
    user_id: str | None = None,
) -> Loan:
    loan = build_loan(
        db,
        organization_id,
        lender=lender,
        description=description,
        principal=principal,
        annual_rate=annual_rate,
        term_months=term_months,
        start_date=start_date,
        financial_account_id=financial_account_id,
        payment_day=payment_day,
        notes=notes,
        user_id=user_id,
    )
    db.commit()
    db.refresh(loan)
    return loan


def build_loan(
    db: Session,
    organization_id: str,
    *,
    lender: str,
    description: str,
    principal: Decimal,
    annual_rate: Decimal,
    term_months: int,
    start_date: date_type,
    financial_account_id: str | None = None,
    payment_day: int = 1,
    notes: str | None = None,
    user_id: str | None = None,
    outstanding: Decimal | None = None,
    opening_date: date_type | None = None,
) -> Loan:
    """Da de alta el préstamo y su póliza sin commit (lo usa también el importador).

    `opening_date`: el crédito se recibió antes de la fecha de corte (R3-07). Ese
    dinero ya está en el saldo de apertura de la cuenta, así que no se registra
    otra entrada: la deuda vigente al corte (`outstanding`, o el monto si no se
    da) entra fechada en el corte contra la cuenta puente de apertura (3901).
    """
    principal = _quantize(Decimal(principal))
    owed = principal if outstanding is None else _quantize(Decimal(outstanding))
    if owed <= 0 or owed > principal:
        raise ValueError("Lo que se debe tiene que ser mayor a cero y no más que el monto del préstamo.")
    if outstanding is not None and opening_date is None and owed != principal:
        raise ValueError("Un préstamo nuevo debe exactamente lo prestado.")

    loan = Loan(
        organization_id=organization_id,
        lender=lender,
        description=description,
        principal=principal,
        outstanding=owed,
        annual_rate=Decimal(annual_rate),
        term_months=term_months,
        start_date=start_date,
        payment_day=payment_day,
        financial_account_id=financial_account_id,
        notes=notes,
        created_by=user_id,
    )
    db.add(loan)
    db.flush()
    if opening_date is not None:
        loan_received_entry(
            db,
            organization_id,
            description=f"Préstamo vigente al corte: {loan.lender}",
            amount=owed,
            date=opening_date,
            source_id=loan.id,
            created_by=user_id,
            cash_account_code=CODE_OPENING_BRIDGE,
        )
    else:
        _post_receipt(db, organization_id, loan, user_id)
    record_change(db, organization_id, loan, "CREATE", user_id)
    db.flush()
    return loan


def registered_at_opening(db: Session, organization_id: str, loan: Loan) -> bool:
    """Entró con la apertura: su póliza vigente carga la cuenta puente 3901."""
    return any(
        entry_line_total(db, entry, CODE_OPENING_BRIDGE, "debit") > 0
        for entry in live_source_entries(db, organization_id, "loan", loan.id)
    )


def _post_receipt(db: Session, organization_id: str, loan: Loan, user_id: str | None) -> None:
    """Si el dinero entró a una cuenta, se registra la entrada y nace la deuda."""
    if not loan.financial_account_id:
        return
    principal = Decimal(loan.principal)
    record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=loan.financial_account_id,
        transaction_type="INCOME",
        amount=principal,
        date=loan.start_date,
        description=f"Préstamo recibido: {loan.lender}",
        source_type="loan",
        source_id=loan.id,
        created_by=user_id,
    )
    loan_received_entry(
        db,
        organization_id,
        description=f"Préstamo recibido: {loan.lender}",
        amount=principal,
        date=loan.start_date,
        source_id=loan.id,
        created_by=user_id,
        cash_account_code=account_ledger_code(db, organization_id, loan.financial_account_id),
    )


def has_payments(db: Session, organization_id: str, loan: Loan) -> bool:
    if Decimal(loan.outstanding) != Decimal(loan.principal):
        return True
    return (
        db.query(LoanPayment.id)
        .filter(LoanPayment.organization_id == organization_id, LoanPayment.loan_id == loan.id)
        .first()
        is not None
    )


def financial_lock_reason(db: Session, organization_id: str, loan: Loan) -> str | None:
    """Por qué ya no se pueden corregir monto, tasa, plazo o fecha. None si sí se puede."""
    if loan.status != "ACTIVE":
        return (
            "Este préstamo ya no está vigente: sólo se pueden corregir el acreedor, "
            "el concepto, el día de pago y las notas."
        )
    if registered_at_opening(db, organization_id, loan):
        return (
            "Este préstamo entró con la apertura (lo que se debía al corte): su monto, "
            "tasa, plazo, fecha y cuenta ya no se cambian; sólo el acreedor, el concepto, "
            "el día de pago y las notas."
        )
    if has_payments(db, organization_id, loan):
        return (
            "Ya tiene pagos registrados: su monto, tasa, plazo, fecha y cuenta ya no se "
            "pueden cambiar porque cada pago se calculó con ellos."
        )
    return None


def _normalize(field: str, value):
    if field == "principal" and value is not None:
        return _quantize(Decimal(value))
    if field == "annual_rate" and value is not None:
        return Decimal(value)
    if field in ("lender", "description") and isinstance(value, str):
        return value.strip()
    return value


def _differs(current, new) -> bool:
    if isinstance(new, Decimal) and current is not None:
        return Decimal(current) != new
    return current != new


def update_loan(
    db: Session,
    organization_id: str,
    loan: Loan,
    changes: dict,
    reason: str | None = None,
    user_id: str | None = None,
) -> Loan:
    """Corrige un préstamo (R2·HU-17.a).

    Lo descriptivo se corrige siempre. Monto, tasa, plazo, fecha y cuenta sólo
    sin pagos registrados, con motivo y con el mes del alta abierto: la póliza
    de alta y su movimiento se revierten (con la fecha original) y se vuelven a
    asentar. Nunca se editan líneas.
    """
    changes = {
        field: _normalize(field, value)
        for field, value in changes.items()
        if field in DESCRIPTIVE_FIELDS + FINANCIAL_FIELDS
    }
    changes = {field: value for field, value in changes.items() if _differs(getattr(loan, field), value)}
    for field in ("lender", "description", "payment_day"):
        if field in changes and not changes[field]:
            raise ValueError("El acreedor, el concepto y el día de pago son obligatorios.")

    financial = [field for field in changes if field in FINANCIAL_FIELDS]
    if financial:
        blocked = financial_lock_reason(db, organization_id, loan)
        if blocked:
            raise ValueError(blocked)
        if not (reason or "").strip():
            raise ValueError("Explica el motivo del cambio: queda en la bitácora.")
        for field in ("principal", "annual_rate", "term_months", "start_date"):
            if field in changes and changes[field] is None:
                raise ValueError("El monto, la tasa, el plazo y la fecha son obligatorios.")
        if changes.get("financial_account_id"):
            get_locked_account(db, organization_id, changes["financial_account_id"])

    before = snapshot(loan)
    repost = any(field in changes for field in RECEIPT_FIELDS)
    if repost:
        for entry in live_source_entries(db, organization_id, "loan", loan.id):
            assert_period_open(db, organization_id, entry.date)
        new_account = changes.get("financial_account_id", loan.financial_account_id)
        new_date = changes.get("start_date", loan.start_date)
        if new_account:
            assert_period_open(db, organization_id, new_date)
            assert_not_future(db, organization_id, new_date, "Registra el préstamo el día que entre el dinero.")
        reverse_for_edit(
            db,
            organization_id,
            source_type="loan",
            source_id=loan.id,
            description=f"Corrección de préstamo: {loan.lender}",
            user_id=user_id,
        )

    for field, value in changes.items():
        setattr(loan, field, value)
    if "principal" in changes:
        # Sin pagos, lo que se debe es exactamente lo prestado.
        loan.outstanding = changes["principal"]
    if repost:
        db.flush()
        _post_receipt(db, organization_id, loan, user_id)

    record_change(db, organization_id, loan, "UPDATE", user_id, before=before, after=snapshot(loan), reason=reason)
    db.commit()
    db.refresh(loan)
    return loan


def register_payment(
    db: Session,
    organization_id: str,
    loan: Loan,
    *,
    amount: Decimal,
    financial_account_id: str,
    date: date_type,
    user_id: str | None = None,
) -> LoanPayment:
    """Registra un pago partiéndolo en interés del periodo y capital.

    El interés se calcula sobre el saldo vigente, así que pagar de más adelanta
    capital y pagar de menos no lo permite si no cubre ni el interés.
    """
    amount = _quantize(Decimal(amount))
    outstanding = Decimal(loan.outstanding)

    if loan.status != "ACTIVE":
        raise ValueError("Este préstamo ya no está vigente.")

    interest = _quantize(outstanding * monthly_rate(loan.annual_rate))
    if amount <= interest and outstanding > 0 and interest > 0:
        raise ValueError(
            f"El pago no alcanza a cubrir los intereses del periodo (${interest}). "
            "La deuda no bajaría."
        )

    capital = amount - interest
    if capital > outstanding:
        # Liquidación: no se puede abonar más capital del que se debe.
        capital = outstanding
        amount = capital + interest

    payment = LoanPayment(
        organization_id=organization_id,
        loan_id=loan.id,
        date=date,
        amount=amount,
        principal_part=capital,
        interest_part=interest,
        financial_account_id=financial_account_id,
        created_by=user_id,
    )
    db.add(payment)
    db.flush()

    record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=financial_account_id,
        transaction_type="EXPENSE",
        amount=amount,
        date=date,
        description=f"Pago de préstamo: {loan.lender}",
        source_type="loan_payment",
        source_id=payment.id,
        created_by=user_id,
    )
    loan_payment_entry(
        db,
        organization_id,
        description=f"Pago de préstamo: {loan.lender}",
        principal=capital,
        interest=interest,
        date=date,
        source_id=payment.id,
        created_by=user_id,
        cash_account_code=account_ledger_code(db, organization_id, financial_account_id),
    )

    loan.outstanding = _quantize(outstanding - capital)
    if loan.outstanding <= 0:
        loan.status = "PAID"

    db.commit()
    db.refresh(payment)
    return payment


def cancel_loan(db: Session, loan: Loan) -> Loan:
    loan.status = "CANCELLED"
    loan.cancelled_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(loan)
    return loan


def summary(db: Session, organization_id: str) -> dict:
    loans = (
        db.query(Loan)
        .filter(Loan.organization_id == organization_id, Loan.status == "ACTIVE")
        .all()
    )
    outstanding = sum((Decimal(loan.outstanding) for loan in loans), Decimal("0"))
    next_payments = sum(
        (monthly_payment(loan.principal, loan.annual_rate, loan.term_months) for loan in loans),
        Decimal("0"),
    )
    return {
        "count": len(loans),
        "outstanding": outstanding,
        "monthly_commitment": next_payments,
    }
