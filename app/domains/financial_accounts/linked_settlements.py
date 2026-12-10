"""NP4 · Liquidar contra un movimiento que ya está en el banco.

Una liquidación normal crea el depósito (traspaso procesador → banco por el
neto) y la comisión. Cuando el depósito ya está en el banco, crearlo otra vez lo
duplicaría. Aquí la liquidación se liga a ese movimiento:

- **TRANSFER**: el movimiento es un traspaso que ya viene del procesador (los de
  noviembre de La Fe). No se crea nada en el banco: sólo la comisión
  (Cargo 5910 [+ IVA] / Abono 1110) y la liga. El saldo del banco no cambia.
- **DUPLICATE_INCOME**: el depósito se capturó como venta en el banco, pero la
  venta ya estaba al bruto en el procesador (contada dos veces). La venta se
  cancela con su reverso en su fecha y se registra en su lugar el traspaso
  procesador → banco por el mismo monto y fecha: el banco queda igual y el
  procesador baja. Pide confirmación explícita y motivo.

Cualquier otro movimiento (ajustes, traspasos desde otra cuenta, cobros de
cuentas por cobrar) no se liga. Nada de esto borra: todo es reverso o
movimiento nuevo (invariantes 7 y 17).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_type
from datetime import timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domains.expenses.schemas import ExpenseCreate
from app.domains.expenses.service import create_expense
from app.domains.income.corrections import has_stamped_cfdi
from app.domains.income.service import cancel_income
from app.domains.periods.service import assert_month_open
from app.domains.transactions.service import TRANSFER_SOURCE, create_transfer
from app.models.accounting import Account, JournalEntryLine
from app.models.bank_reconciliation import BankMatch
from app.models.category import Category
from app.models.financial_account import FinancialAccount
from app.models.income import Income
from app.models.settlement import ProcessorSettlement
from app.models.transaction import FinancialTransaction
from app.services.accounting.coa import CODE_VAT_CREDITABLE_PAID, ledger_code_for
from app.services.accounting.engine import _quantize
from app.services.categories import ensure_system_category
from app.services.reversals import live_source_entries, reversed_movement_ids
from app.services.taxes import split_total

from app.domains.financial_accounts.settlements import (
    FEE_CATEGORY,
    SettlementConflictError,
    _money,
    _reference_taken,
    fee_tax_rate_for,
)

LINK_TRANSFER = "TRANSFER"
LINK_DUPLICATE_INCOME = "DUPLICATE_INCOME"

# Qué es cada entrada del banco para el cruce.
KIND_PROCESSOR_TRANSFER = "PROCESSOR_TRANSFER"  # traspaso desde este procesador
KIND_INCOME = "INCOME"  # venta cobrada en el banco: puede ser el depósito duplicado
KIND_OTHER = "OTHER"  # cualquier otra entrada: no se liga

CANDIDATE_DAYS = 5  # ventana por omisión alrededor de la fecha buscada
MIN_REASON = 10


class DuplicateIncomeConfirmationRequired(ValueError):
    """Ligar una venta duplicada la cancela: hace falta confirmarlo con motivo."""


@dataclass
class Classified:
    transaction: FinancialTransaction
    kind: str
    linked_settlement_id: str | None
    income: Income | None
    origin_name: str | None
    reconciled: bool
    note: str | None


# --- Clasificación -----------------------------------------------------------


def _transfer_reversed(db: Session, org_id: str, group_id: str | None) -> bool:
    if not group_id:
        return False
    return (
        db.query(FinancialTransaction.id)
        .filter(
            FinancialTransaction.organization_id == org_id,
            FinancialTransaction.source_type == f"{TRANSFER_SOURCE}_reversal",
            FinancialTransaction.source_id == group_id,
        )
        .first()
        is not None
    )


def _settlement_of(db: Session, org_id: str, transaction: FinancialTransaction) -> str | None:
    """La liquidación vigente que ya cubre este movimiento: la que lo creó (su
    traspaso) o la que se ligó a él."""
    query = db.query(ProcessorSettlement.id).filter(
        ProcessorSettlement.organization_id == org_id,
        ProcessorSettlement.status == "ACTIVE",
    )
    linked = query.filter(ProcessorSettlement.linked_transaction_id == transaction.id).first()
    if linked is not None:
        return linked[0]
    if transaction.transfer_group_id:
        created = query.filter(ProcessorSettlement.transfer_group_id == transaction.transfer_group_id).first()
        if created is not None:
            return created[0]
    return None


def _is_reconciled(db: Session, transaction_id: str) -> bool:
    return db.query(BankMatch.id).filter(BankMatch.transaction_id == transaction_id).first() is not None


def classify(
    db: Session, org_id: str, processor: FinancialAccount, transaction: FinancialTransaction
) -> Classified:
    """Qué es una entrada del banco respecto a este procesador. No escribe."""
    linked = _settlement_of(db, org_id, transaction)
    reconciled = _is_reconciled(db, transaction.id)
    if transaction.transaction_type == "TRANSFER_IN" and transaction.source_type == TRANSFER_SOURCE:
        origin = (
            db.query(FinancialTransaction)
            .filter(
                FinancialTransaction.organization_id == org_id,
                FinancialTransaction.transfer_group_id == transaction.transfer_group_id,
                FinancialTransaction.transaction_type == "TRANSFER_OUT",
                FinancialTransaction.source_type == TRANSFER_SOURCE,
            )
            .first()
        )
        origin_account = db.get(FinancialAccount, origin.financial_account_id) if origin else None
        if origin_account is not None and origin_account.id == processor.id:
            return Classified(transaction, KIND_PROCESSOR_TRANSFER, linked, None, origin_account.name, reconciled, None)
        name = origin_account.name if origin_account else None
        return Classified(
            transaction, KIND_OTHER, linked, None, name, reconciled, f"Traspaso desde {name or 'otra cuenta'}"
        )
    if transaction.transaction_type == "INCOME" and transaction.source_type == "income":
        income = db.get(Income, transaction.source_id)
        if income is not None and income.organization_id == org_id and income.status == "PAID":
            return Classified(transaction, KIND_INCOME, linked, income, None, reconciled, None)
        return Classified(transaction, KIND_OTHER, linked, income, None, reconciled, "Venta cancelada")
    return Classified(transaction, KIND_OTHER, linked, None, None, reconciled, None)


def _live_inflows(db: Session, org_id: str, bank_id: str, start: date_type, end: date_type):
    rows = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == org_id,
            FinancialTransaction.financial_account_id == bank_id,
            FinancialTransaction.status == "ACTIVE",
            FinancialTransaction.transaction_type.in_(("TRANSFER_IN", "INCOME", "ADJUSTMENT_IN")),
            FinancialTransaction.date >= start,
            FinancialTransaction.date <= end,
        )
        .order_by(FinancialTransaction.date, FinancialTransaction.created_at)
        .all()
    )
    undone = reversed_movement_ids(db, org_id, [row.id for row in rows])
    live = []
    for row in rows:
        if row.id in undone:
            continue
        if row.source_type == TRANSFER_SOURCE and _transfer_reversed(db, org_id, row.transfer_group_id):
            continue
        live.append(row)
    return live


def _bank(db: Session, org_id: str, bank_id: str | None) -> FinancialAccount:
    bank = (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.id == bank_id,
            FinancialAccount.organization_id == org_id,
            FinancialAccount.deleted_at.is_(None),
        )
        .first()
        if bank_id
        else None
    )
    if bank is None:
        raise LookupError("La cuenta de banco no existe.")
    if bank.type != "BANK":
        raise ValueError("Un procesador liquida a una cuenta de banco.")
    return bank


def candidates(
    db: Session,
    org_id: str,
    processor: FinancialAccount,
    *,
    bank_account_id: str | None,
    start: date_type,
    end: date_type,
    amount: Decimal | None = None,
    tolerance: Decimal = Decimal("1.00"),
) -> dict:
    """Cruce de sólo lectura: las entradas del banco del rango y qué es cada una.

    Con `amount`, sólo las de monto cercano (± `tolerance`)."""
    if end < start:
        raise ValueError("El rango de fechas está al revés.")
    if (end - start).days > 92:
        raise ValueError("El cruce abarca como máximo tres meses.")
    bank = _bank(db, org_id, bank_account_id or processor.settlement_account_id)
    rows = []
    for transaction in _live_inflows(db, org_id, bank.id, start, end):
        if amount is not None and abs(Decimal(transaction.amount) - Decimal(amount)) > tolerance:
            continue
        item = classify(db, org_id, processor, transaction)
        linkable = item.linked_settlement_id is None and item.kind in (KIND_PROCESSOR_TRANSFER, KIND_INCOME)
        rows.append(
            {
                "transaction_id": transaction.id,
                "date": transaction.date,
                "amount": _quantize(transaction.amount),
                "description": transaction.description,
                "reference": transaction.reference,
                "transaction_type": transaction.transaction_type,
                "kind": item.kind,
                "linked_settlement_id": item.linked_settlement_id,
                "income_id": item.income.id if item.income is not None else None,
                "origin_name": item.origin_name,
                "reconciled": item.reconciled,
                "linkable": linkable,
                "note": item.note,
            }
        )
    return {
        "processor_account_id": processor.id,
        "bank_account_id": bank.id,
        "bank_name": bank.name,
        "start": start,
        "end": end,
        "items": rows,
    }


def candidates_near(
    db: Session,
    org_id: str,
    processor: FinancialAccount,
    bank: FinancialAccount,
    *,
    amount: Decimal,
    around: date_type,
    days: int = CANDIDATE_DAYS,
    exact: bool = False,
) -> list[dict]:
    """Movimientos que se pueden ligar a una liquidación de `amount` cerca de `around`."""
    data = candidates(
        db,
        org_id,
        processor,
        bank_account_id=bank.id,
        start=around - timedelta(days=days),
        end=around + timedelta(days=days),
        amount=amount,
        tolerance=Decimal("0") if exact else Decimal("1.00"),
    )
    return [item for item in data["items"] if item["linkable"]]


# --- Vista previa ----------------------------------------------------------


def _account_name(db: Session, org_id: str, code: str) -> str:
    account = db.query(Account.name).filter(Account.organization_id == org_id, Account.code == code).first()
    return account[0] if account else code


def _line(db: Session, org_id: str, code: str, debit: Decimal = Decimal("0"), credit: Decimal = Decimal("0")) -> dict:
    return {"code": code, "name": _account_name(db, org_id, code), "debit": _quantize(debit), "credit": _quantize(credit)}


def _fee_code(db: Session, org_id: str) -> str:
    name, kind, default_code = FEE_CATEGORY
    category = (
        db.query(Category.account_code)
        .filter(Category.organization_id == org_id, Category.kind == kind, Category.name == name)
        .first()
    )
    return category[0] if category else default_code


def _fee_entry(db: Session, org_id: str, processor: FinancialAccount, fee: Decimal, rate: Decimal) -> dict | None:
    if fee <= 0:
        return None
    split = split_total(fee, rate)
    lines = [_line(db, org_id, _fee_code(db, org_id), debit=split.subtotal)]
    if split.tax_amount > 0:
        lines.append(_line(db, org_id, CODE_VAT_CREDITABLE_PAID, debit=split.tax_amount))
    lines.append(_line(db, org_id, ledger_code_for(processor.type), credit=fee))
    return {"title": f"Comisión {processor.name}", "action": "CREATE", "lines": lines}


def _income_reversal_entry(db: Session, org_id: str, income: Income) -> dict:
    lines = []
    for entry in live_source_entries(db, org_id, "income", income.id):
        entry_lines = db.query(JournalEntryLine).filter(JournalEntryLine.journal_entry_id == entry.id).all()
        for line in entry_lines:
            account = db.get(Account, line.account_id)
            lines.append(
                {
                    "code": account.code if account else "",
                    "name": account.name if account else "",
                    "debit": _quantize(line.credit),
                    "credit": _quantize(line.debit),
                }
            )
    return {"title": f"Reverso de la venta duplicada: {income.description}", "action": "REVERSE", "lines": lines}


def _load_movement(db: Session, org_id: str, transaction_id: str, lock: bool = False) -> FinancialTransaction:
    query = db.query(FinancialTransaction).filter(
        FinancialTransaction.id == transaction_id,
        FinancialTransaction.organization_id == org_id,
    )
    if lock:
        # `of=`: el modelo carga relaciones con outer join y PostgreSQL no
        # bloquea el lado anulable de un outer join.
        query = query.with_for_update(of=FinancialTransaction)
    transaction = query.first()
    if transaction is None:
        raise LookupError("El movimiento del banco no existe.")
    if transaction.status != "ACTIVE":
        raise ValueError("Ese movimiento está cancelado.")
    return transaction


def plan(
    db: Session,
    org_id: str,
    processor: FinancialAccount,
    *,
    transaction_id: str,
    fee_amount: Decimal,
    fee_tax_rate: Decimal | None = None,
    bank_account_id: str | None = None,
) -> dict:
    """Lo que haría ligar la liquidación a ese movimiento. No escribe nada."""
    transaction = _load_movement(db, org_id, transaction_id)
    bank = _bank(db, org_id, transaction.financial_account_id)
    if bank_account_id and bank_account_id != bank.id:
        raise ValueError("Ese movimiento no es de la cuenta de banco elegida.")
    if not bank.active:
        raise ValueError("La cuenta de banco está archivada.")
    item = classify(db, org_id, processor, transaction)
    if item.linked_settlement_id is not None:
        raise SettlementConflictError("Ese movimiento ya está ligado a una liquidación.")
    if item.kind == KIND_OTHER:
        detail = f" ({item.note})" if item.note else ""
        raise ValueError(
            "Sólo se liga un traspaso que viene del procesador o una venta cobrada en el banco que en "
            f"realidad es el depósito del procesador{detail}."
        )
    if transaction.source_type == TRANSFER_SOURCE and _transfer_reversed(db, org_id, transaction.transfer_group_id):
        raise ValueError("Ese traspaso ya fue revertido.")

    fee = _quantize(fee_amount)
    if fee < 0:
        raise ValueError("La comisión no puede ser negativa.")
    net = _quantize(transaction.amount)
    gross = net + fee
    rate = fee_tax_rate_for(processor, fee_tax_rate)

    processor_before = _quantize(processor.current_balance)
    bank_before = _quantize(bank.current_balance)
    entries: list[dict] = []
    cancels: list[dict] = []
    if item.kind == KIND_PROCESSOR_TRANSFER:
        kind = LINK_TRANSFER
        processor_out = fee
        explanation = (
            f"El traspaso de {_money(net)} del {transaction.date:%d/%m/%Y} ya está en {bank.name}: "
            "no se crea otro depósito. Sólo se registra la comisión."
        )
    else:
        kind = LINK_DUPLICATE_INCOME
        income = item.income
        if has_stamped_cfdi(db, org_id, income.id):
            raise ValueError("Esa venta tiene un CFDI timbrado: cancélalo antes de tratarla como depósito duplicado.")
        if item.reconciled:
            raise ValueError(
                "Esa venta ya está conciliada con el estado de cuenta: deshaz el renglón antes de ligarla."
            )
        if _quantize(income.amount) != net:
            raise ValueError("La venta tiene más de un movimiento: corrígela antes de ligarla.")
        processor_out = gross
        cancels.append(
            {
                "type": "INCOME",
                "id": income.id,
                "date": income.date,
                "amount": _quantize(income.amount),
                "description": income.description,
            }
        )
        entries.append(_income_reversal_entry(db, org_id, income))
        entries.append(
            {
                "title": f"Traspaso {processor.name} → {bank.name}",
                "action": "CREATE",
                "lines": [
                    _line(db, org_id, ledger_code_for(bank.type), debit=net),
                    _line(db, org_id, ledger_code_for(processor.type), credit=net),
                ],
            }
        )
        explanation = (
            f"La venta «{income.description}» de {_money(net)} es el depósito de {processor.name}, que ya "
            f"estaba al bruto en {processor.name}: se cancela con su reverso y en su lugar se registra el "
            f"traspaso. {bank.name} queda igual; {processor.name} baja {_money(gross)}."
        )
    fee_entry = _fee_entry(db, org_id, processor, fee, rate)
    if fee_entry is not None:
        entries.append(fee_entry)

    return {
        "kind": kind,
        "transaction_id": transaction.id,
        "date": transaction.date,
        "description": transaction.description,
        "processor_account_id": processor.id,
        "processor_name": processor.name,
        "bank_account_id": bank.id,
        "bank_name": bank.name,
        "net_amount": net,
        "fee_amount": fee,
        "gross_amount": gross,
        "fee_tax_rate": rate,
        "entries": entries,
        "cancels": cancels,
        "processor_balance_before": processor_before,
        "processor_balance_after": processor_before - processor_out,
        "bank_balance_before": bank_before,
        "bank_balance_after": bank_before,
        "enough": processor_out <= processor_before,
        "requires_confirmation": kind == LINK_DUPLICATE_INCOME,
        "explanation": explanation,
    }


# --- Registro ----------------------------------------------------------------


def create_linked_settlement(
    db: Session,
    org_id: str,
    processor: FinancialAccount,
    *,
    transaction_id: str,
    fee_amount: Decimal,
    user_id: str,
    fee_tax_rate: Decimal | None = None,
    bank_account_id: str | None = None,
    reference: str | None = None,
    notes: str | None = None,
    reason: str | None = None,
    confirm_duplicate_income: bool = False,
) -> ProcessorSettlement:
    """Registra la liquidación ligada al movimiento que ya está en el banco. No hace commit."""
    _load_movement(db, org_id, transaction_id, lock=True)
    data = plan(
        db,
        org_id,
        processor,
        transaction_id=transaction_id,
        fee_amount=fee_amount,
        fee_tax_rate=fee_tax_rate,
        bank_account_id=bank_account_id,
    )
    if not data["enough"]:
        raise ValueError(
            f"{processor.name} sólo tiene {_money(data['processor_balance_before'])} por liquidar."
        )
    reference = (reference or "").strip() or None
    if reference and _reference_taken(db, org_id, processor.id, reference):
        raise SettlementConflictError("Esa liquidación ya está registrada.")
    transaction = db.get(FinancialTransaction, transaction_id)
    when = transaction.date
    assert_month_open(db, org_id, when, "registrar la liquidación")
    label = f"Liquidación {processor.name}" + (f" · {reference}" if reference else "")
    clean_reason = (reason or "").strip() or None

    cancelled_income_id = None
    if data["kind"] == LINK_TRANSFER:
        group_id = transaction.transfer_group_id
    else:
        if not confirm_duplicate_income:
            raise DuplicateIncomeConfirmationRequired(
                "Ligar esta venta la cancela como duplicada: confirma y escribe el motivo."
            )
        if clean_reason is None or len(clean_reason) < MIN_REASON:
            raise ValueError(f"Escribe el motivo (al menos {MIN_REASON} caracteres).")
        income = db.get(Income, transaction.source_id)
        cancel_income(
            db,
            income,
            user_id,
            f"Era el depósito de {processor.name}, ya al bruto en {processor.name}: {clean_reason}"[:500],
            commit=False,
            on_original_date=True,
        )
        cancelled_income_id = income.id
        transfer = create_transfer(
            db,
            org_id,
            from_account_id=processor.id,
            to_account_id=transaction.financial_account_id,
            amount=data["net_amount"],
            date=when,
            description=f"{label} → {data['bank_name']} (en lugar de la venta duplicada)"[:500],
            user_id=user_id,
        )
        group_id = transfer.group_id

    expense_id = None
    fee = data["fee_amount"]
    if fee > 0:
        category = ensure_system_category(db, org_id, *FEE_CATEGORY)
        expense = create_expense(
            db,
            org_id,
            ExpenseCreate(
                date=when,
                description=f"Comisión {processor.name}" + (f" · {reference}" if reference else ""),
                amount=fee,
                tax_rate=data["fee_tax_rate"],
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
        organization_id=org_id,
        processor_account_id=processor.id,
        bank_account_id=data["bank_account_id"],
        date=when,
        gross_amount=data["gross_amount"],
        fee_amount=fee,
        net_amount=data["net_amount"],
        reference=reference,
        notes=notes,
        transfer_group_id=group_id,
        expense_id=expense_id,
        created_by=user_id,
        linked_transaction_id=transaction.id,
        link_kind=data["kind"],
        cancelled_income_id=cancelled_income_id,
        link_reason=clean_reason,
    )
    db.add(settlement)
    db.flush()
    return settlement
