"""Liquidaciones de un procesador de pagos (NetPay deposita al banco).

Una liquidación no es una operación contable nueva: es un traspaso procesador
→ banco por el neto más un gasto de comisión pagado desde el procesador.
Así el procesador baja el bruto, el banco sube el neto y la comisión queda en
resultados, sin duplicar el cobro que ya se registró con la venta.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domains.expenses.schemas import ExpenseCreate
from app.domains.expenses.service import apply_expense_update, cancel_expense, create_expense
from app.domains.transactions.service import create_transfer, reverse_transfer
from app.models.expense import Expense
from app.models.financial_account import FinancialAccount
from app.models.settlement import ProcessorSettlement
from app.services.accounting.coa import CODE_BANK_FEES
from app.services.accounting.engine import _quantize
from app.services.categories import ensure_system_category
from app.services.taxes import ALLOWED_RATES

# La categoría del gasto de comisión, en 5910 Comisiones bancarias (L3-6).
# Antes caía en 5700 Otros gastos; lo ya asentado ahí se queda (invariante 17)
# y el contador puede reapuntar la categoría desde Configuración.
FEE_CATEGORY = ("Comisiones de terminal", "EXPENSE", CODE_BANK_FEES)


class SettlementConflictError(ValueError):
    """Misma referencia para el mismo procesador: ya está registrada (409)."""


def get_processor(db: Session, organization_id: str, account_id: str) -> FinancialAccount:
    account = (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.id == account_id,
            FinancialAccount.organization_id == organization_id,
            FinancialAccount.deleted_at.is_(None),
        )
        .first()
    )
    if account is None:
        raise LookupError("La cuenta de dinero no existe.")
    if account.type != "PROCESSOR":
        raise ValueError("Sólo un procesador de pagos tiene liquidaciones.")
    return account


def _money(value: Decimal) -> str:
    return f"${value:,.2f}"


def fee_tax_rate_for(processor: FinancialAccount, requested: Decimal | None) -> Decimal:
    """NP3b: el IVA de la comisión según su comprobante. Sin valor, el del procesador
    (0 = «sin desglose»: todo a 5910, como antes)."""
    return fee_tax_rate_for_value(requested if requested is not None else (processor.fee_tax_rate or 0))


def create_settlement(
    db: Session,
    organization_id: str,
    processor: FinancialAccount,
    *,
    date: date_type,
    gross_amount: Decimal,
    fee_amount: Decimal,
    bank_account_id: str | None,
    reference: str | None,
    notes: str | None,
    user_id: str,
    fee_tax_rate: Decimal | None = None,
) -> ProcessorSettlement:
    """Registra la liquidación: traspaso del neto y gasto de la comisión. No hace commit.

    La comisión es el TOTAL de su comprobante. Con IVA (8 o 16 %) se desglosa como
    cualquier gasto pagado: la base a 5910 y el IVA al IVA acreditable."""
    gross = _quantize(gross_amount)
    fee = _quantize(fee_amount)
    if gross <= 0:
        raise ValueError("El bruto debe ser mayor a cero.")
    if fee < 0:
        raise ValueError("La comisión no puede ser negativa.")
    net = gross - fee
    if net <= 0:
        raise ValueError("La comisión no puede comerse todo el bruto.")
    fee_rate = fee_tax_rate_for(processor, fee_tax_rate)

    bank_id = bank_account_id or processor.settlement_account_id
    if not bank_id:
        raise ValueError("Elige el banco donde liquida.")
    bank = (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.id == bank_id,
            FinancialAccount.organization_id == organization_id,
            FinancialAccount.deleted_at.is_(None),
        )
        .first()
    )
    if bank is None or not bank.active:
        raise ValueError("El banco donde liquida no existe.")
    if bank.type != "BANK":
        raise ValueError("Un procesador liquida a una cuenta de banco.")

    reference = (reference or "").strip() or None
    if reference and _reference_taken(db, organization_id, processor.id, reference):
        raise SettlementConflictError("Esa liquidación ya está registrada.")

    available = Decimal(processor.current_balance)
    if gross > available:
        raise ValueError(f"{processor.name} sólo tiene {_money(available)} por liquidar.")

    label = f"Liquidación {processor.name}" + (f" · {reference}" if reference else "")
    transfer = create_transfer(
        db,
        organization_id,
        from_account_id=processor.id,
        to_account_id=bank.id,
        amount=net,
        date=date,
        description=f"{label} → {bank.name}",
        user_id=user_id,
    )

    expense_id = None
    if fee > 0:
        category = ensure_system_category(db, organization_id, *FEE_CATEGORY)
        expense = create_expense(
            db,
            organization_id,
            ExpenseCreate(
                date=date,
                description=f"Comisión {processor.name}" + (f" · {reference}" if reference else ""),
                amount=fee,
                tax_rate=fee_rate,
                category_id=category.id,
                financial_account_id=processor.id,
                reference=reference,
                status="PAID",
            ),
            created_by=user_id,
            commit=False,
        )
        expense_id = expense.id

    settlement = ProcessorSettlement(
        organization_id=organization_id,
        processor_account_id=processor.id,
        bank_account_id=bank.id,
        date=date,
        gross_amount=gross,
        fee_amount=fee,
        net_amount=net,
        reference=reference,
        notes=notes,
        transfer_group_id=transfer.group_id,
        expense_id=expense_id,
        created_by=user_id,
    )
    db.add(settlement)
    db.flush()
    return settlement


def _reference_taken(db: Session, organization_id: str, processor_id: str, reference: str) -> bool:
    return (
        db.query(ProcessorSettlement.id)
        .filter(
            ProcessorSettlement.organization_id == organization_id,
            ProcessorSettlement.processor_account_id == processor_id,
            ProcessorSettlement.reference == reference,
            ProcessorSettlement.status == "ACTIVE",
        )
        .first()
        is not None
    )


def get_settlement(db: Session, organization_id: str, processor_id: str, settlement_id: str) -> ProcessorSettlement:
    settlement = (
        db.query(ProcessorSettlement)
        .filter(
            ProcessorSettlement.id == settlement_id,
            ProcessorSettlement.organization_id == organization_id,
            ProcessorSettlement.processor_account_id == processor_id,
        )
        .first()
    )
    if settlement is None:
        raise LookupError("La liquidación no existe.")
    return settlement


def cancel_settlement(
    db: Session, organization_id: str, settlement: ProcessorSettlement, user_id: str
) -> ProcessorSettlement:
    """Deshace el traspaso y el gasto con pólizas espejo; la fila queda CANCELLED. No hace commit."""
    if settlement.status == "CANCELLED":
        raise ValueError("Esta liquidación ya está cancelada.")
    today = date_type.today()
    reverse_transfer(
        db,
        organization_id,
        settlement.transfer_group_id,
        description=f"Reverso: liquidación {settlement.reference or settlement.date.isoformat()}",
        date=today,
        user_id=user_id,
    )
    if settlement.expense_id:
        expense = db.get(Expense, settlement.expense_id)
        if expense is not None and expense.organization_id == organization_id:
            cancel_expense(db, expense, user_id, "Liquidación cancelada", commit=False, reversal_date=today)
    settlement.status = "CANCELLED"
    settlement.cancelled_at = datetime.now(timezone.utc)
    settlement.cancelled_by = user_id
    db.flush()
    return settlement


def correct_fee_tax(
    db: Session,
    organization_id: str,
    settlement: ProcessorSettlement,
    fee_tax_rate: Decimal,
    reason: str,
    user_id: str,
) -> ProcessorSettlement:
    """Corrige el IVA de la comisión de una liquidación ya registrada. No hace commit.

    El dinero no se mueve: el banco recibió el mismo neto y el procesador bajó el
    mismo bruto. Es la corrección de IVA de un gasto pagado (R3-03): una póliza
    de reclasificación entre 5910 y el IVA acreditable, en la fecha del pago y
    con el mes abierto. La póliza original queda como estaba."""
    if settlement.status == "CANCELLED":
        raise ValueError("Esta liquidación está cancelada.")
    if not settlement.expense_id:
        raise ValueError("Esta liquidación no tiene comisión.")
    expense = db.get(Expense, settlement.expense_id)
    if expense is None or expense.organization_id != organization_id or expense.status != "PAID":
        raise ValueError("La comisión de esta liquidación ya no está vigente.")
    rate = fee_tax_rate_for_value(fee_tax_rate)
    if Decimal(expense.tax_rate) == rate:
        return settlement
    changes = {"tax_rate": rate, "tax_treatment": "TAXED" if rate > 0 else "UNCLASSIFIED"}
    apply_expense_update(db, organization_id, expense, changes, user_id, reason)
    db.flush()
    return settlement


def fee_tax_rate_for_value(value: Decimal) -> Decimal:
    for allowed in ALLOWED_RATES:
        if Decimal(value) == allowed:
            return allowed
    raise ValueError("El IVA de la comisión es 0 (sin desglose), 8 % o 16 %.")


def fee_details(db: Session, settlement: ProcessorSettlement) -> dict:
    """Tasa, base e IVA de la comisión, para mostrarlos con la liquidación."""
    expense = db.get(Expense, settlement.expense_id) if settlement.expense_id else None
    if expense is None:
        return {"fee_tax_rate": Decimal("0"), "fee_subtotal": None, "fee_tax_amount": Decimal("0")}
    return {
        "fee_tax_rate": Decimal(expense.tax_rate),
        "fee_subtotal": Decimal(expense.subtotal),
        "fee_tax_amount": Decimal(expense.tax_amount),
    }


def settlements_query(db: Session, organization_id: str, processor_id: str):
    return (
        db.query(ProcessorSettlement)
        .filter(
            ProcessorSettlement.organization_id == organization_id,
            ProcessorSettlement.processor_account_id == processor_id,
        )
        .order_by(ProcessorSettlement.date.desc(), ProcessorSettlement.created_at.desc())
    )
