"""Regularizar una cuenta de dinero contra patrimonio (L4-5, pedido por Abraham).

Caso: al arrancar diciembre quedó una diferencia de caja en una cuenta de
control («Diferencias de efectivo por identificar», −$271,356.00). Si la
contadora determina que corresponde a la apertura, se regulariza con una póliza
contra la cuenta de patrimonio que ella indique:

- No es venta ni gasto: la póliza sólo toca 1100 y una cuenta de patrimonio
  (EQUITY), así que no aparece en el estado de resultados ni en ventas.
- No simula un depósito ni un retiro: el movimiento lleva su propia fuente
  (`EQUITY_REGULARIZATION_SOURCE`), las gráficas de entradas y salidas lo
  excluyen y el flujo de efectivo lo muestra en su renglón.
- No mueve meses cerrados: se fecha en un mes abierto, nunca a futuro ni antes
  del corte.
- El saldo cambia por `record_transaction` (invariante 7) y la póliza queda en
  el diario y en el historial. Deshacerla emite el espejo y el movimiento
  inverso; nada se borra.

Ninguna función hace commit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.financial_account import AVAILABLE_ACCOUNT_TYPES, FinancialAccount
from app.models.organization import Organization
from app.models.transaction import EQUITY_REGULARIZATION_SOURCE, FinancialTransaction
from app.services.accounting.coa import ledger_code_for
from app.services.accounting.engine import TWO_PLACES
from app.services.accounting.rules import REVERSAL_PREFIX, equity_regularization_entry, reversal_of
from app.services.change_log import record_change, snapshot
from app.services.dimensions import tag_entry
from app.services.operation_dates import company_today
from app.services.transactions import get_locked_account, record_transaction

MIN_REASON = 10
BALANCE_FIELDS = ("current_balance",)
ORIGINAL_TYPES = ("ADJUSTMENT", "ADJUSTMENT_IN")


class RegularizationError(ValueError):
    """Regla de negocio: se responde 400 con el mensaje."""


@dataclass
class PreviewLine:
    code: str
    name: str
    debit: Decimal
    credit: Decimal


@dataclass
class RegularizationPreview:
    account: FinancialAccount
    equity_account: Account
    date: date_type
    balance_before: Decimal
    delta: Decimal
    balance_after: Decimal
    lines: list[PreviewLine]
    explanation: str


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(TWO_PLACES)


def _money_account(db: Session, organization_id: str, account_id: str) -> FinancialAccount:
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
    if account.type not in AVAILABLE_ACCOUNT_TYPES:
        raise RegularizationError("Sólo se regulariza contra patrimonio una cuenta de efectivo, banco u otra.")
    if not account.active:
        raise RegularizationError("La cuenta está archivada: reactívala para regularizarla.")
    return account


def _equity_account(db: Session, organization_id: str, equity_account_id: str) -> Account:
    account = (
        db.query(Account)
        .filter(Account.id == equity_account_id, Account.organization_id == organization_id)
        .first()
    )
    if account is None:
        raise RegularizationError("La cuenta de patrimonio no existe.")
    if account.type != "EQUITY":
        raise RegularizationError(f"{account.code} {account.name} no es una cuenta de patrimonio.")
    if account.parent_id is None:
        raise RegularizationError(f"{account.code} {account.name} es una cuenta de grupo: elige una de detalle.")
    if not account.active:
        raise RegularizationError(f"La cuenta {account.code} está inactiva.")
    return account


def _reason(reason: str | None) -> str:
    text = (reason or "").strip()
    if len(text) < MIN_REASON:
        raise RegularizationError(
            f"Escribe el motivo (al menos {MIN_REASON} letras): va en la póliza y en el historial."
        )
    return text[:400]


def _check_date(db: Session, organization_id: str, day: date_type) -> None:
    from app.domains.periods.service import assert_month_open

    today = company_today(db, organization_id)
    if day > today:
        raise RegularizationError(f"La fecha no puede ser posterior a hoy ({today:%d/%m/%Y}).")
    cutoff = db.query(Organization.opening_date).filter(Organization.id == organization_id).scalar()
    if cutoff is not None and day < cutoff:
        raise RegularizationError(f"La fecha no puede ser anterior al corte ({cutoff:%d/%m/%Y}).")
    try:
        assert_month_open(db, organization_id, day, "regularizar en esa fecha")
    except ValueError as error:
        raise RegularizationError(str(error)) from error


def _delta(balance: Decimal, amount: Decimal | None) -> Decimal:
    """Lleva el saldo hacia cero: por omisión todo el saldo; se puede menos."""
    if balance == 0:
        raise RegularizationError("La cuenta está en $0.00: no hay nada que regularizar.")
    size = abs(balance) if amount is None else _money(amount)
    if size <= 0:
        raise RegularizationError("El monto debe ser mayor a cero.")
    if size > abs(balance):
        raise RegularizationError(
            f"El monto (${size:,.2f}) es mayor que el saldo a regularizar (${abs(balance):,.2f})."
        )
    return size if balance < 0 else -size


def _explanation(account: FinancialAccount, equity: Account, delta: Decimal) -> str:
    amount = f"${abs(delta):,.2f}"
    if delta > 0:
        return (
            f"{account.name} sube {amount} (cargo a 1100) y {equity.code} {equity.name} "
            f"sube {amount} (abono): el patrimonio absorbe el faltante que venía de la apertura."
        )
    return (
        f"{account.name} baja {amount} (abono a 1100) y {equity.code} {equity.name} "
        f"baja {amount} (cargo): el patrimonio absorbe el sobrante que venía de la apertura."
    )


def preview(
    db: Session,
    organization_id: str,
    account_id: str,
    *,
    equity_account_id: str,
    day: date_type,
    amount: Decimal | None = None,
) -> RegularizationPreview:
    """La póliza que se asentaría. No escribe nada."""
    account = _money_account(db, organization_id, account_id)
    equity = _equity_account(db, organization_id, equity_account_id)
    _check_date(db, organization_id, day)
    balance = _money(account.current_balance)
    delta = _delta(balance, amount)
    size = abs(delta)
    money_code = ledger_code_for(account.type)
    money_name = (
        db.query(Account.name)
        .filter(Account.organization_id == organization_id, Account.code == money_code)
        .scalar()
        or money_code
    )
    money_line = PreviewLine(
        money_code, f"{money_name} · {account.name}", size if delta > 0 else Decimal("0"), Decimal("0") if delta > 0 else size
    )
    equity_line = PreviewLine(
        equity.code, equity.name, Decimal("0") if delta > 0 else size, size if delta > 0 else Decimal("0")
    )
    return RegularizationPreview(
        account=account,
        equity_account=equity,
        date=day,
        balance_before=balance,
        delta=delta,
        balance_after=balance + delta,
        lines=[money_line, equity_line],
        explanation=_explanation(account, equity, delta),
    )


def regularize(
    db: Session,
    organization_id: str,
    account_id: str,
    *,
    equity_account_id: str,
    day: date_type,
    reason: str,
    amount: Decimal | None = None,
    user_id: str | None,
) -> JournalEntry:
    """Asienta la regularización: movimiento de la cuenta y póliza contra patrimonio."""
    reason = _reason(reason)
    _money_account(db, organization_id, account_id)
    # Lock → recalcular: dos regularizaciones simultáneas no dejan la cuenta del otro lado de cero.
    try:
        get_locked_account(db, organization_id, account_id)
    except ValueError as error:
        raise RegularizationError(str(error)) from error
    data = preview(db, organization_id, account_id, equity_account_id=equity_account_id, day=day, amount=amount)
    account = data.account
    before = snapshot(account, BALANCE_FIELDS)
    source_id = str(uuid.uuid4())
    record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=account.id,
        transaction_type="ADJUSTMENT_IN" if data.delta > 0 else "ADJUSTMENT",
        amount=abs(data.delta),
        date=day,
        description=f"Regularización contra {data.equity_account.code} {data.equity_account.name}: {reason}"[:500],
        source_type=EQUITY_REGULARIZATION_SOURCE,
        source_id=source_id,
        created_by=user_id,
        payment_method="OTRO",
    )
    entry = equity_regularization_entry(
        db,
        organization_id,
        money_account_name=account.name,
        money_code=ledger_code_for(account.type),
        equity_code=data.equity_account.code,
        delta=data.delta,
        date=day,
        source_id=source_id,
        reason=reason,
        created_by=user_id,
    )
    tag_entry(entry, account.business_unit_id, None)
    record_change(
        db,
        organization_id,
        account,
        "UPDATE",
        user_id,
        before=before,
        after=snapshot(account, BALANCE_FIELDS),
        reason=(
            f"Regularización contra patrimonio ({data.equity_account.code}) por ${abs(data.delta):,.2f}, "
            f"póliza {entry.folio}: {reason}"
        )[:500],
    )
    db.flush()
    return entry


def _original_movement(db: Session, organization_id: str, account_id: str, source_id: str) -> FinancialTransaction | None:
    return (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.financial_account_id == account_id,
            FinancialTransaction.source_type == EQUITY_REGULARIZATION_SOURCE,
            FinancialTransaction.source_id == source_id,
            FinancialTransaction.transaction_type.in_(ORIGINAL_TYPES),
        )
        .first()
    )


def _original_entry(db: Session, organization_id: str, source_id: str) -> JournalEntry | None:
    return (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.source_type == EQUITY_REGULARIZATION_SOURCE,
            JournalEntry.source_id == source_id,
            JournalEntry.status == "POSTED",
            (JournalEntry.reference.is_(None)) | (~JournalEntry.reference.startswith(REVERSAL_PREFIX)),
        )
        .first()
    )


def _mirror_of(db: Session, organization_id: str, entry: JournalEntry) -> JournalEntry | None:
    return (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.reference == f"{REVERSAL_PREFIX}{entry.id}",
        )
        .first()
    )


def list_for_account(db: Session, organization_id: str, account_id: str) -> list[dict]:
    """Las regularizaciones de la cuenta, la más reciente primero, con su espejo si se deshizo."""
    account = (
        db.query(FinancialAccount)
        .filter(FinancialAccount.id == account_id, FinancialAccount.organization_id == organization_id)
        .first()
    )
    if account is None:
        raise LookupError("La cuenta de dinero no existe.")
    movements = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.financial_account_id == account_id,
            FinancialTransaction.source_type == EQUITY_REGULARIZATION_SOURCE,
            FinancialTransaction.transaction_type.in_(ORIGINAL_TYPES),
        )
        .order_by(FinancialTransaction.date.desc(), FinancialTransaction.created_at.desc())
        .all()
    )
    items: list[dict] = []
    for movement in movements:
        entry = _original_entry(db, organization_id, movement.source_id)
        if entry is None:
            continue
        mirror = _mirror_of(db, organization_id, entry)
        equity_code = (
            db.query(Account.code)
            .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
            .filter(JournalEntryLine.journal_entry_id == entry.id, Account.type == "EQUITY")
            .scalar()
        )
        items.append(
            {
                "id": movement.source_id,
                "date": movement.date,
                "delta": _money(movement.amount) if movement.transaction_type == "ADJUSTMENT_IN" else -_money(movement.amount),
                "equity_code": equity_code,
                "description": entry.description,
                "folio": entry.folio,
                "journal_entry_id": entry.id,
                "reversed": mirror is not None,
                "reversal_folio": mirror.folio if mirror is not None else None,
            }
        )
    return items


def reverse(
    db: Session,
    organization_id: str,
    account_id: str,
    regularization_id: str,
    *,
    reason: str,
    day: date_type | None,
    user_id: str | None,
) -> JournalEntry:
    """Deshace una regularización: movimiento inverso y póliza espejo. Nada se borra."""
    reason = _reason(reason)
    movement = _original_movement(db, organization_id, account_id, regularization_id)
    entry = _original_entry(db, organization_id, regularization_id)
    if movement is None or entry is None:
        raise LookupError("La regularización no existe.")
    try:
        account = get_locked_account(db, organization_id, account_id)
    except ValueError as error:
        raise RegularizationError(str(error)) from error
    if _mirror_of(db, organization_id, entry) is not None:
        raise RegularizationError("Esta regularización ya se deshizo.")
    day = day or company_today(db, organization_id)
    if day < entry.date:
        raise RegularizationError("El reverso no puede ser anterior a la regularización.")
    _check_date(db, organization_id, day)

    before = snapshot(account, BALANCE_FIELDS)
    went_up = movement.transaction_type == "ADJUSTMENT_IN"
    record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=account.id,
        transaction_type="REVERSAL_OUT" if went_up else "REVERSAL_IN",
        amount=_money(movement.amount),
        date=day,
        description=f"Se deshace la regularización {entry.folio}: {reason}"[:500],
        source_type=EQUITY_REGULARIZATION_SOURCE,
        source_id=regularization_id,
        created_by=user_id,
        payment_method="OTRO",
        business_unit_id=movement.business_unit_id,
    )
    mirror = reversal_of(
        db,
        organization_id,
        entry,
        f"Se deshace la regularización {entry.folio}: {reason}"[:500],
        day,
        created_by=user_id,
    )
    tag_entry(mirror, entry.business_unit_id, entry.fiscal_entity_id)
    record_change(
        db,
        organization_id,
        account,
        "UPDATE",
        user_id,
        before=before,
        after=snapshot(account, BALANCE_FIELDS),
        reason=f"Se deshizo la regularización {entry.folio} (espejo {mirror.folio}): {reason}"[:500],
    )
    db.flush()
    return mirror
