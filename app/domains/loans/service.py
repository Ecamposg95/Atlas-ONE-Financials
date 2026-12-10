"""Préstamos: alta, tabla de amortización y pagos que separan capital de interés.

Todo el módulo existe por una sola razón contable: el pago de un crédito no es
gasto. La parte que reduce la deuda no toca el resultado; sólo el interés sí.
"""

from __future__ import annotations

import calendar
import uuid
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.loan import INSURANCE_MODES, INTEREST_VAT_MODES, Loan, LoanInsuranceAccrual, LoanPayment
from app.services.accounting.engine import _quantize, assert_period_open
from app.services.accounting.rules import (
    loan_insurance_accrual_entry,
    loan_payment_entry,
    loan_received_entry,
)
from app.services.change_log import record_change, snapshot
from app.services.operation_dates import assert_not_future
from app.services.accounting.coa import CODE_OPENING_BRIDGE
from app.services.reversals import (
    assert_correctable,
    entry_line_total,
    live_source_entries,
    reverse_for_edit,
)
from app.services.transactions import account_ledger_code, get_locked_account, record_transaction

# Datos que sólo describen el crédito: se corrigen siempre.
DESCRIPTIVE_FIELDS = ("lender", "description", "notes", "payment_day", "contract_folio")
# Tratamiento de IVA y seguro (L4-7): se cambia siempre y aplica a los pagos
# que vengan; los ya registrados conservan el suyo.
TREATMENT_FIELDS = ("interest_vat_mode", "interest_vat_rate", "insurance_mode", "insurance_amount")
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
    *,
    interest_vat_rate: Decimal | None = None,
    insurance: Decimal | None = None,
) -> list[dict]:
    """Tabla completa: cuánto de cada pago es interés y cuánto baja la deuda.

    La última cuota absorbe el redondeo para que el saldo termine exactamente en
    cero; de otro modo quedarían centavos de deuda fantasma.

    `interest_vat_rate` (si el préstamo lleva IVA sobre el interés) e
    `insurance` (seguro por cuota) se suman aparte: no cambian la amortización
    del capital, sólo lo que sale del banco (`total`).
    """
    payment = monthly_payment(principal, annual_rate, term_months)
    rate = monthly_rate(annual_rate)
    balance = _quantize(Decimal(principal))
    vat_rate = Decimal(interest_vat_rate or 0)
    insurance_each = _quantize(Decimal(insurance or 0))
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
        vat = _quantize(interest * vat_rate)
        index = start_date.year * 12 + (start_date.month - 1) + number
        year, month = divmod(index, 12)
        rows.append(
            {
                "number": number,
                "due_date": date_type(year, month + 1, min(payment_day or start_date.day, 28)),
                "payment": payment_now,
                "principal": capital,
                "interest": interest,
                "interest_vat": vat,
                "insurance": insurance_each,
                "total": payment_now + vat + insurance_each,
                "balance": balance,
            }
        )
        if balance <= 0:
            break
    return rows


def loan_vat_rate(loan: Loan) -> Decimal:
    """Tasa de IVA sobre el interés que aplica el préstamo (0 si no lleva)."""
    if (loan.interest_vat_mode or "NONE") != "ON_INTEREST":
        return Decimal("0")
    return Decimal(loan.interest_vat_rate or 0)


def loan_insurance(loan: Loan) -> Decimal:
    """Seguro por cuota del préstamo (0 si no lleva)."""
    if (loan.insurance_mode or "NONE") == "NONE":
        return Decimal("0")
    return _quantize(Decimal(loan.insurance_amount or 0))


def loan_schedule(loan: Loan) -> list[dict]:
    return amortization_schedule(
        loan.principal,
        loan.annual_rate,
        loan.term_months,
        loan.start_date,
        loan.payment_day,
        interest_vat_rate=loan_vat_rate(loan),
        insurance=loan_insurance(loan),
    )


def validate_treatment(changes: dict) -> None:
    mode = changes.get("interest_vat_mode")
    if mode is not None and mode not in INTEREST_VAT_MODES:
        raise ValueError("El IVA de intereses debe ser «no lleva» o «sobre el interés».")
    insurance_mode = changes.get("insurance_mode")
    if insurance_mode is not None and insurance_mode not in INSURANCE_MODES:
        raise ValueError("El seguro debe ser «no lleva», «gasto del mes» o «pago anticipado».")
    rate = changes.get("interest_vat_rate")
    if rate is not None and not (Decimal("0") <= Decimal(rate) <= Decimal("1")):
        raise ValueError("La tasa de IVA debe estar entre 0 y 1 (0.16 = 16%).")
    amount = changes.get("insurance_amount")
    if amount is not None and Decimal(amount) < 0:
        raise ValueError("El seguro por cuota no puede ser negativo.")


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
    **treatment,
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
        **treatment,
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
    contract_folio: str | None = None,
    interest_vat_mode: str = "NONE",
    interest_vat_rate: Decimal = Decimal("0.16"),
    insurance_mode: str = "NONE",
    insurance_amount: Decimal = Decimal("0"),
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
    validate_treatment(
        {
            "interest_vat_mode": interest_vat_mode,
            "interest_vat_rate": interest_vat_rate,
            "insurance_mode": insurance_mode,
            "insurance_amount": insurance_amount,
        }
    )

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
        contract_folio=(contract_folio or "").strip() or None,
        interest_vat_mode=interest_vat_mode,
        interest_vat_rate=Decimal(interest_vat_rate),
        insurance_mode=insurance_mode,
        insurance_amount=_quantize(Decimal(insurance_amount)) if insurance_mode != "NONE" else Decimal("0"),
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
        .filter(
            LoanPayment.organization_id == organization_id,
            LoanPayment.loan_id == loan.id,
            LoanPayment.status == "ACTIVE",
        )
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
    if field in ("annual_rate", "interest_vat_rate") and value is not None:
        return Decimal(value)
    if field == "insurance_amount" and value is not None:
        return _quantize(Decimal(value))
    if field == "contract_folio" and isinstance(value, str):
        return value.strip() or None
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
        if field in DESCRIPTIVE_FIELDS + FINANCIAL_FIELDS + TREATMENT_FIELDS
    }
    changes = {field: value for field, value in changes.items() if _differs(getattr(loan, field), value)}
    for field in ("lender", "description", "payment_day"):
        if field in changes and not changes[field]:
            raise ValueError("El acreedor, el concepto y el día de pago son obligatorios.")
    for field in TREATMENT_FIELDS:
        if field in changes and changes[field] is None:
            raise ValueError("El tratamiento de IVA y seguro no puede quedar vacío.")
    validate_treatment(changes)
    if changes.get("insurance_mode") == "NONE":
        changes["insurance_amount"] = Decimal("0")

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


def active_payments(db: Session, organization_id: str, loan: Loan) -> list[LoanPayment]:
    return (
        db.query(LoanPayment)
        .filter(
            LoanPayment.organization_id == organization_id,
            LoanPayment.loan_id == loan.id,
            LoanPayment.status == "ACTIVE",
        )
        .order_by(LoanPayment.date.asc(), LoanPayment.created_at.asc())
        .all()
    )


def suggest_payment(db: Session, organization_id: str, loan: Loan, amount: Decimal | None = None) -> dict:
    """Lo que Atlas propone para el siguiente pago: interés sobre el saldo
    vigente, IVA del interés y seguro según el préstamo, y el capital que
    resta. El banco cobra lo que cobra: el usuario puede cambiar cada parte."""
    outstanding = Decimal(loan.outstanding)
    interest = _quantize(outstanding * monthly_rate(loan.annual_rate))
    vat = _quantize(interest * loan_vat_rate(loan))
    insurance = loan_insurance(loan)
    if amount is None:
        scheduled = monthly_payment(loan.principal, loan.annual_rate, loan.term_months)
        capital = min(max(scheduled - interest, Decimal("0")), outstanding)
    else:
        capital = min(max(_quantize(Decimal(amount)) - interest - vat - insurance, Decimal("0")), outstanding)
    return {
        "installment_number": len(active_payments(db, organization_id, loan)) + 1,
        "principal": capital,
        "interest": interest,
        "interest_vat": vat,
        "insurance": insurance,
        "insurance_mode": loan.insurance_mode or "NONE",
        "total": capital + interest + vat + insurance,
    }


def register_payment(
    db: Session,
    organization_id: str,
    loan: Loan,
    *,
    amount: Decimal,
    financial_account_id: str,
    date: date_type,
    user_id: str | None = None,
    interest: Decimal | None = None,
    interest_vat: Decimal | None = None,
    insurance: Decimal | None = None,
    installment_number: int | None = None,
) -> LoanPayment:
    """Registra un pago partiéndolo en capital, interés, IVA del interés y seguro.

    `amount` es lo que sale del banco. Sin desglose, el interés se calcula sobre
    el saldo vigente y el IVA y el seguro salen del tratamiento del préstamo; el
    resto es capital. Con desglose (lo que dice el estado de cuenta del banco),
    se respeta lo capturado y el capital es lo que sobra. Pagar de más adelanta
    capital; un pago que no cubre ni interés, IVA y seguro se rechaza.
    """
    amount = _quantize(Decimal(amount))
    outstanding = Decimal(loan.outstanding)

    if loan.status != "ACTIVE":
        raise ValueError("Este préstamo ya no está vigente.")

    suggested = suggest_payment(db, organization_id, loan)
    interest = suggested["interest"] if interest is None else _quantize(Decimal(interest))
    if interest_vat is None:
        interest_vat = _quantize(interest * loan_vat_rate(loan))
    else:
        interest_vat = _quantize(Decimal(interest_vat))
    insurance = suggested["insurance"] if insurance is None else _quantize(Decimal(insurance))
    if min(interest, interest_vat, insurance) < 0:
        raise ValueError("El interés, el IVA y el seguro no pueden ser negativos.")
    insurance_mode = loan.insurance_mode or "NONE"
    if insurance > 0 and insurance_mode == "NONE":
        raise ValueError(
            "Este préstamo no tiene seguro configurado. Edítalo y elige si el seguro es gasto del mes "
            "o pago anticipado."
        )

    extras = interest + interest_vat + insurance
    if amount <= extras and outstanding > 0 and extras > 0:
        raise ValueError(
            f"El pago no alcanza a cubrir intereses, IVA y seguro del periodo (${extras}). "
            "La deuda no bajaría."
        )

    capital = amount - extras
    if capital > outstanding:
        # Liquidación: no se puede abonar más capital del que se debe.
        capital = outstanding
        amount = capital + extras

    payment = LoanPayment(
        organization_id=organization_id,
        loan_id=loan.id,
        date=date,
        amount=amount,
        principal_part=capital,
        interest_part=interest,
        interest_vat=interest_vat,
        insurance=insurance,
        insurance_mode=insurance_mode if insurance > 0 else "NONE",
        installment_number=installment_number or suggested["installment_number"],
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
        interest_vat=interest_vat,
        insurance=insurance,
        insurance_mode=payment.insurance_mode,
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


def _reason_required(reason: str | None) -> str:
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValueError("Explica el motivo (al menos 5 caracteres): queda en la bitácora.")
    return reason


def reverse_payment(
    db: Session,
    organization_id: str,
    loan: Loan,
    payment: LoanPayment,
    *,
    reason: str | None,
    user_id: str | None = None,
) -> LoanPayment:
    """Revierte un pago con su póliza espejo y el movimiento inverso, en la
    fecha original (el mes debe seguir abierto). La deuda regresa lo que el
    pago había bajado. Nada se borra ni se edita."""
    reason = _reason_required(reason)
    if payment.status != "ACTIVE":
        raise ValueError("Este pago ya se revirtió.")
    if loan.status == "CANCELLED":
        raise ValueError("Este préstamo está cancelado.")
    if payment.insurance_mode == "PREPAID" and Decimal(payment.insurance or 0) > 0:
        if prepaid_balance(db, organization_id, loan) < Decimal(payment.insurance):
            raise ValueError(
                "El seguro anticipado de este pago ya se devengó. Revertirlo dejaría el pago anticipado "
                "en negativo; habla con tu contadora antes de corregirlo."
            )
    assert_correctable(db, organization_id, source_type="loan_payment", source_id=payment.id, new_date=None)
    before = snapshot(loan)
    reverse_for_edit(
        db,
        organization_id,
        source_type="loan_payment",
        source_id=payment.id,
        description=f"Reverso de pago de préstamo: {loan.lender}",
        user_id=user_id,
        reason=reason,
    )
    payment.status = "REVERSED"
    payment.reversed_at = datetime.now(timezone.utc)
    payment.reversed_by = user_id
    payment.reversal_reason = reason
    loan.outstanding = _quantize(Decimal(loan.outstanding) + Decimal(payment.principal_part))
    if loan.status == "PAID" and loan.outstanding > 0:
        loan.status = "ACTIVE"
    # La bitácora vive en el préstamo: cuánto se debía antes y después del reverso.
    record_change(
        db,
        organization_id,
        loan,
        "UPDATE",
        user_id,
        before=before,
        after=snapshot(loan),
        reason=f"Pago del {payment.date:%d/%m/%Y} revertido: {reason}",
    )
    db.commit()
    db.refresh(payment)
    return payment


def cancel_loan(
    db: Session,
    organization_id: str,
    loan: Loan,
    *,
    reason: str | None,
    user_id: str | None = None,
) -> Loan:
    """Cancela un préstamo mal capturado con la póliza espejo de su alta (y el
    movimiento inverso si el dinero entró a una cuenta), en la fecha original.

    Sólo sin pagos vigentes: primero se revierten los pagos. Antes se cancelaba
    sólo cambiando el estado, sin espejo (invariante 17).
    """
    reason = _reason_required(reason)
    if loan.status == "CANCELLED":
        raise ValueError("Este préstamo ya está cancelado.")
    if active_payments(db, organization_id, loan):
        raise ValueError("Tiene pagos registrados: reviértelos primero y después cancela el préstamo.")
    assert_correctable(db, organization_id, source_type="loan", source_id=loan.id, new_date=None)
    before = snapshot(loan)
    reverse_for_edit(
        db,
        organization_id,
        source_type="loan",
        source_id=loan.id,
        description=f"Cancelación de préstamo: {loan.lender}",
        user_id=user_id,
        reason=reason,
    )
    loan.status = "CANCELLED"
    loan.cancelled_at = datetime.now(timezone.utc)
    loan.cancel_reason = reason
    record_change(db, organization_id, loan, "UPDATE", user_id, before=before, after=snapshot(loan), reason=reason)
    db.commit()
    db.refresh(loan)
    return loan


def prepaid_balance(db: Session, organization_id: str, loan: Loan) -> Decimal:
    """Seguro pagado por anticipado que aún no se devenga: lo pagado (pagos
    vigentes en modo PREPAID) menos lo devengado."""
    paid = sum(
        (
            Decimal(payment.insurance or 0)
            for payment in active_payments(db, organization_id, loan)
            if payment.insurance_mode == "PREPAID"
        ),
        Decimal("0"),
    )
    accrued = sum(
        (
            Decimal(row.amount)
            for row in db.query(LoanInsuranceAccrual)
            .filter(LoanInsuranceAccrual.organization_id == organization_id, LoanInsuranceAccrual.loan_id == loan.id)
            .all()
        ),
        Decimal("0"),
    )
    return _quantize(paid - accrued)


def accrue_insurance(
    db: Session,
    organization_id: str,
    loan: Loan,
    *,
    year: int,
    month: int,
    amount: Decimal | None = None,
    user_id: str | None = None,
) -> tuple[LoanInsuranceAccrual, bool]:
    """«Devengar seguro del mes»: pasa a gasto (5920) la parte del seguro
    anticipado (1350) que corresponde al mes. Una vez por préstamo y mes:
    repetirla devuelve el devengo existente (`created=False`). Por omisión
    devenga el seguro por cuota, topado a lo que queda por devengar."""
    if not 1 <= month <= 12:
        raise ValueError("El mes debe estar entre 1 y 12.")
    existing = (
        db.query(LoanInsuranceAccrual)
        .filter(
            LoanInsuranceAccrual.organization_id == organization_id,
            LoanInsuranceAccrual.loan_id == loan.id,
            LoanInsuranceAccrual.year == year,
            LoanInsuranceAccrual.month == month,
        )
        .first()
    )
    if existing is not None:
        return existing, False
    available = prepaid_balance(db, organization_id, loan)
    if available <= 0:
        raise ValueError("Este préstamo no tiene seguro pagado por anticipado pendiente de devengar.")
    if amount is not None:
        value = _quantize(Decimal(amount))
    else:
        value = min(_quantize(Decimal(loan.insurance_amount or 0)), available)
    if value <= 0:
        raise ValueError("Indica cuánto seguro corresponde a este mes.")
    if value > available:
        raise ValueError(f"Sólo quedan ${available:,.2f} de seguro anticipado por devengar.")
    day = date_type(year, month, calendar.monthrange(year, month)[1])
    assert_not_future(db, organization_id, day, "Devenga el seguro cuando termine el mes.")
    accrual = LoanInsuranceAccrual(
        id=str(uuid.uuid4()),
        organization_id=organization_id,
        loan_id=loan.id,
        year=year,
        month=month,
        amount=value,
        created_by=user_id,
    )
    entry = loan_insurance_accrual_entry(
        db,
        organization_id,
        description=f"Seguro del préstamo {loan.lender} · {month:02d}/{year}",
        amount=value,
        date=day,
        source_id=accrual.id,
        created_by=user_id,
    )
    accrual.journal_entry_id = entry.id
    db.add(accrual)
    db.flush()
    db.commit()
    db.refresh(accrual)
    return accrual, True


def upcoming_installments(db: Session, organization_id: str, *, today: date_type, days: int = 45) -> list[dict]:
    """Cuotas de préstamos vigentes que vencen de aquí a `days` días (o ya
    vencieron y no se han pagado). Sólo lectura: NUNCA crean cuentas por pagar,
    porque la deuda ya vive en el préstamo (2300) y se contaría dos veces."""
    limit = today + timedelta(days=days)
    rows: list[dict] = []
    loans = (
        db.query(Loan)
        .filter(Loan.organization_id == organization_id, Loan.status == "ACTIVE")
        .order_by(Loan.lender.asc())
        .all()
    )
    for loan in loans:
        paid = len(active_payments(db, organization_id, loan))
        for row in loan_schedule(loan):
            if row["number"] <= paid:
                continue
            if row["due_date"] > limit:
                break
            rows.append(
                {
                    "loan_id": loan.id,
                    "lender": loan.lender,
                    "description": loan.description,
                    "contract_folio": loan.contract_folio,
                    "number": row["number"],
                    "term_months": loan.term_months,
                    "due_date": row["due_date"],
                    "total": row["total"],
                    "principal": row["principal"],
                    "interest": row["interest"],
                    "interest_vat": row["interest_vat"],
                    "insurance": row["insurance"],
                    "overdue": row["due_date"] < today,
                }
            )
    rows.sort(key=lambda item: item["due_date"])
    return rows


def summary(db: Session, organization_id: str) -> dict:
    loans = (
        db.query(Loan)
        .filter(Loan.organization_id == organization_id, Loan.status == "ACTIVE")
        .all()
    )
    outstanding = sum((Decimal(loan.outstanding) for loan in loans), Decimal("0"))
    next_payments = sum(
        (
            monthly_payment(loan.principal, loan.annual_rate, loan.term_months) + loan_insurance(loan)
            for loan in loans
        ),
        Decimal("0"),
    )
    return {
        "count": len(loans),
        "outstanding": outstanding,
        "monthly_commitment": next_payments,
    }
