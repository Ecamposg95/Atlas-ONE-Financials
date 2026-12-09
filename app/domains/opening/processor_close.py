"""Cerrar un procesador al corte (L3-3, lote NP).

Las ventas con tarjeta anteriores al corte entraron al procesador (1110). Ese
dinero ya llegó al banco antes del corte y está en el saldo de apertura del
banco, así que el activo se cuenta dos veces y «Por recibir de procesadores»
muestra dinero que ya no está por recibir.

El cierre lleva el procesador a $0 **al iniciar el día del corte**:

- Monto = saldo del procesador con el que abre el día del corte: su apertura
  capturada más todo lo anterior al corte. Lo del día del corte en adelante
  sigue por liquidar.
- Póliza Dr 3901 / Cr 1110 fechada en el corte (`rules.processor_cutoff_close_entry`).
- Movimiento de ajuste de apertura del procesador (`record_transaction`), y la
  apertura del procesador baja por el mismo monto: es su punto de partida lo
  que se corrige, no dinero que salió en el mes. Por eso los flujos lo ignoran
  (como cualquier ajuste de apertura) y el flujo de efectivo cuadra.
- Uno vigente por procesador. Deshacerlo emite la póliza espejo y el
  movimiento inverso; la fila queda REVERSED.

Las ventas no se tocan. Ninguna función hace commit.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.accounting import JournalEntry
from app.models.financial_account import FinancialAccount
from app.models.settlement import ProcessorCutoffClose
from app.models.transaction import INFLOW_TYPES, OPENING_ADJUSTMENT_SOURCE, FinancialTransaction
from app.services.accounting.engine import TWO_PLACES
from app.services.accounting.rules import processor_cutoff_close_entry, reversal_of
from app.services.change_log import record_change, snapshot
from app.services.dimensions import tag_entry
from app.services.transactions import get_locked_account, record_transaction

from app.domains.opening.service import OpeningError, _org, _reason, assert_cutoff_open, require_cutoff

CLOSE_FIELDS = ("opening_balance",)


@dataclass
class CutoffPreview:
    processor: FinancialAccount
    cutoff: date_type
    # Saldo con el que el procesador abre el día del corte: lo que se cierra.
    amount: Decimal
    # De dónde sale: la apertura capturada y lo registrado antes del corte.
    opening_balance: Decimal
    before_cutoff: Decimal
    # Lo del corte en adelante: sigue por liquidar.
    after_cutoff: Decimal
    current_balance: Decimal
    active_close: ProcessorCutoffClose | None


def _processor(db: Session, organization_id: str, account_id: str) -> FinancialAccount:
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
        raise OpeningError("Sólo un procesador de pagos se cierra al corte.")
    return account


def active_close(db: Session, organization_id: str, processor_id: str) -> ProcessorCutoffClose | None:
    return (
        db.query(ProcessorCutoffClose)
        .filter(
            ProcessorCutoffClose.organization_id == organization_id,
            ProcessorCutoffClose.processor_account_id == processor_id,
            ProcessorCutoffClose.status == "ACTIVE",
        )
        .first()
    )


def has_active_close(db: Session, organization_id: str, processor_id: str) -> bool:
    return active_close(db, organization_id, processor_id) is not None


def _net(db: Session, organization_id: str, account_id: str, *filters) -> Decimal:
    """Efecto neto en el saldo (activo) de los movimientos vivos que cumplen `filters`."""
    rows = (
        db.query(FinancialTransaction.transaction_type, func.coalesce(func.sum(FinancialTransaction.amount), 0))
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.financial_account_id == account_id,
            FinancialTransaction.status == "ACTIVE",
            *filters,
        )
        .group_by(FinancialTransaction.transaction_type)
        .all()
    )
    total = Decimal("0")
    for kind, amount in rows:
        total += Decimal(amount or 0) if kind in INFLOW_TYPES else -Decimal(amount or 0)
    return total.quantize(TWO_PLACES)


def preview(db: Session, organization_id: str, account_id: str) -> CutoffPreview:
    """Cuánto se cerraría y de dónde sale. No escribe nada."""
    processor = _processor(db, organization_id, account_id)
    cutoff = require_cutoff(_org(db, organization_id))
    current = Decimal(processor.current_balance or 0).quantize(TWO_PLACES)
    # Lo del día del corte en adelante, sin los ajustes de apertura (ésos son
    # el punto de partida, no movimientos del periodo).
    after = _net(
        db,
        organization_id,
        processor.id,
        FinancialTransaction.date >= cutoff,
        func.coalesce(FinancialTransaction.source_type, "") != OPENING_ADJUSTMENT_SOURCE,
    )
    opening = Decimal(processor.opening_balance or 0).quantize(TWO_PLACES)
    amount = current - after
    return CutoffPreview(
        processor=processor,
        cutoff=cutoff,
        amount=amount,
        opening_balance=opening,
        before_cutoff=amount - opening,
        after_cutoff=after,
        current_balance=current,
        active_close=active_close(db, organization_id, processor.id),
    )


def close_at_cutoff(
    db: Session, organization_id: str, account_id: str, *, reason: str, user_id: str | None
) -> ProcessorCutoffClose:
    """Lleva el procesador a $0 al corte contra 3901. Uno vigente por procesador."""
    _processor(db, organization_id, account_id)
    reason = _reason(reason)
    cutoff = require_cutoff(_org(db, organization_id))
    # Lock → refresh → re-check: dos cierres simultáneos no pasan los dos.
    processor = get_locked_account(db, organization_id, account_id)
    if has_active_close(db, organization_id, processor.id):
        raise OpeningError(f"{processor.name} ya está cerrado al corte. Para repetirlo, primero deshaz el cierre.")
    data = preview(db, organization_id, processor.id)
    if data.amount <= 0:
        raise OpeningError(
            f"{processor.name} no trae saldo al {cutoff:%d/%m/%Y} que cerrar "
            f"(abre el día del corte con ${data.amount:,.2f})."
        )
    assert_cutoff_open(db, organization_id, cutoff)

    before = snapshot(processor, CLOSE_FIELDS)
    source_id = str(uuid.uuid4())
    movement = record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=processor.id,
        transaction_type="ADJUSTMENT",
        amount=data.amount,
        date=cutoff,
        description=f"Cierre al corte ({cutoff:%d/%m/%Y}): ya está en la apertura del banco. {reason}"[:500],
        # Es un ajuste del punto de partida: los flujos no lo cuentan como salida.
        source_type=OPENING_ADJUSTMENT_SOURCE,
        source_id=source_id,
        created_by=user_id,
        payment_method="OTRO",
    )
    entry = processor_cutoff_close_entry(
        db,
        organization_id,
        processor_name=processor.name,
        amount=data.amount,
        date=cutoff,
        source_id=source_id,
        created_by=user_id,
    )
    tag_entry(entry, processor.business_unit_id, None)
    processor.opening_balance = Decimal(processor.opening_balance or 0) - data.amount

    close = ProcessorCutoffClose(
        id=source_id,
        organization_id=organization_id,
        processor_account_id=processor.id,
        cutoff_date=cutoff,
        amount=data.amount,
        reason=reason,
        status="ACTIVE",
        journal_entry_id=entry.id,
        transaction_id=movement.id,
        created_by=user_id,
    )
    db.add(close)
    record_change(
        db,
        organization_id,
        processor,
        "UPDATE",
        user_id,
        before=before,
        after=snapshot(processor, CLOSE_FIELDS),
        reason=f"Cierre al corte por ${data.amount:,.2f}: {reason}",
    )
    db.flush()
    return close


def get_close(db: Session, organization_id: str, account_id: str, close_id: str) -> ProcessorCutoffClose:
    close = (
        db.query(ProcessorCutoffClose)
        .filter(
            ProcessorCutoffClose.id == close_id,
            ProcessorCutoffClose.organization_id == organization_id,
            ProcessorCutoffClose.processor_account_id == account_id,
        )
        .first()
    )
    if close is None:
        raise LookupError("El cierre al corte no existe.")
    return close


def reverse_close(
    db: Session, organization_id: str, close: ProcessorCutoffClose, *, reason: str, user_id: str | None
) -> ProcessorCutoffClose:
    """Deshace el cierre: póliza espejo y movimiento inverso, en la fecha del corte."""
    reason = _reason(reason)
    processor = get_locked_account(db, organization_id, close.processor_account_id)
    db.refresh(close)
    if close.status != "ACTIVE":
        raise OpeningError("Este cierre al corte ya se deshizo.")
    assert_cutoff_open(db, organization_id, close.cutoff_date)

    before = snapshot(processor, CLOSE_FIELDS)
    amount = Decimal(close.amount)
    record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=processor.id,
        transaction_type="REVERSAL_IN",
        amount=amount,
        date=close.cutoff_date,
        description=f"Se deshace el cierre al corte: {reason}"[:500],
        source_type=OPENING_ADJUSTMENT_SOURCE,
        source_id=close.id,
        created_by=user_id,
        payment_method="OTRO",
    )
    entry = db.query(JournalEntry).filter(JournalEntry.id == close.journal_entry_id).one()
    mirror = reversal_of(
        db,
        organization_id,
        entry,
        f"Se deshace el cierre de {processor.name} al corte: {reason}"[:500],
        close.cutoff_date,
        created_by=user_id,
    )
    tag_entry(mirror, entry.business_unit_id, entry.fiscal_entity_id)
    processor.opening_balance = Decimal(processor.opening_balance or 0) + amount

    close.status = "REVERSED"
    close.reversed_at = datetime.now(timezone.utc)
    close.reversed_by = user_id
    close.reversal_reason = reason
    close.reversal_entry_id = mirror.id
    record_change(
        db,
        organization_id,
        processor,
        "UPDATE",
        user_id,
        before=before,
        after=snapshot(processor, CLOSE_FIELDS),
        reason=f"Se deshizo el cierre al corte por ${amount:,.2f}: {reason}",
    )
    db.flush()
    return close
