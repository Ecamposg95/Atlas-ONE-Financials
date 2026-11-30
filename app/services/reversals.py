"""Reversos: la única forma correcta de deshacer contabilidad.

No se borra ni se edita nada. Se emite la póliza espejo y el movimiento de
dinero inverso, de modo que el libro conserve la historia completa: lo que pasó
y lo que se corrigió. Un auditor puede ver ambas.
"""

from __future__ import annotations

from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.transaction import FinancialTransaction
from app.services.accounting.rules import REVERSAL_PREFIX, reversal_of
from app.services.dimensions import tag_entry
from app.services.transactions import account_ledger_code, record_transaction

# Qué movimiento deshace a cuál. Un reverso no es un gasto ni un ingreso.
OPPOSITE_TYPE = {
    "INCOME": "REVERSAL_OUT",
    "RECEIVABLE_COLLECTION": "REVERSAL_OUT",
    "TRANSFER_IN": "REVERSAL_OUT",
    "EXPENSE": "REVERSAL_IN",
    "PAYABLE_PAYMENT": "REVERSAL_IN",
    "TRANSFER_OUT": "REVERSAL_IN",
    "ADJUSTMENT": "REVERSAL_IN",
    "ADJUSTMENT_IN": "REVERSAL_OUT",
}


# Origen del movimiento que deshace UN pago o UN cobro (R2·HU-02.a). Su
# `source_id` es el id del movimiento original, no el de la cuenta: así se sabe
# exactamente qué pago se revirtió y la cuenta completa sigue viva.
SETTLEMENT_REVERSAL_SOURCES = {
    "payable": "payable_payment_reversal",
    "receivable": "receivable_collection_reversal",
}

# Origen del movimiento que deshace el registro original de un activo fijo o
# un préstamo al corregir sus datos financieros (R2·HU-17.a). Como en los
# pagos, su `source_id` es el movimiento revertido: una segunda corrección
# sabe cuál ya se deshizo y no lo revierte dos veces.
EDIT_REVERSAL_SOURCES = {
    "fixed_asset": "fixed_asset_edit_reversal",
    "loan": "loan_edit_reversal",
}


def already_reversed(db: Session, organization_id: str, source_type: str, source_id: str) -> bool:
    """La operación ya no tiene nada vivo que revertir: hubo reversos y cada
    póliza original ya tiene el suyo."""
    entries = _source_entries(db, organization_id, source_type, source_id)
    mirrored = _mirrored_ids(entries)
    return bool(mirrored) and not _live_entries(entries, mirrored)


def _source_entries(db: Session, organization_id: str, source_type: str, source_id: str) -> list[JournalEntry]:
    return (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.source_type == source_type,
            JournalEntry.source_id == source_id,
            JournalEntry.status == "POSTED",
        )
        .order_by(JournalEntry.date, JournalEntry.created_at)
        .all()
    )


def _is_mirror(entry: JournalEntry) -> bool:
    return bool(entry.reference and entry.reference.startswith(REVERSAL_PREFIX))


def _mirrored_ids(entries: list[JournalEntry]) -> set[str]:
    """Ids de las pólizas que ya tienen su espejo."""
    return {entry.reference[len(REVERSAL_PREFIX):] for entry in entries if _is_mirror(entry)}


def _live_entries(entries: list[JournalEntry], mirrored: set[str]) -> list[JournalEntry]:
    return [entry for entry in entries if not _is_mirror(entry) and entry.id not in mirrored]


def reversed_movement_ids(db: Session, organization_id: str, movement_ids: list[str]) -> set[str]:
    """De estos movimientos, los que ya se revirtieron uno por uno."""
    if not movement_ids:
        return set()
    rows = (
        db.query(FinancialTransaction.source_id)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type.in_(
                tuple(SETTLEMENT_REVERSAL_SOURCES.values()) + tuple(EDIT_REVERSAL_SOURCES.values())
            ),
            FinancialTransaction.source_id.in_(movement_ids),
        )
        .all()
    )
    return {source_id for (source_id,) in rows}


def reverse_operation(
    db: Session,
    organization_id: str,
    *,
    source_type: str,
    source_id: str,
    description: str,
    date: date_type,
    user_id: str | None = None,
) -> dict:
    """Revierte todas las pólizas y movimientos de una operación.

    Devuelve cuántos asientos y movimientos se emitieron. No hace commit: el
    caller decide cuándo cerrar la transacción.
    """
    all_entries = _source_entries(db, organization_id, source_type, source_id)
    mirrored = _mirrored_ids(all_entries)
    # Lo que ya tiene espejo (un pago revertido suelto) no se revierte otra vez.
    entries = _live_entries(all_entries, mirrored)
    if mirrored and not entries:
        raise ValueError("Esta operación ya fue revertida.")

    for entry in entries:
        # El espejo lleva la misma unidad y entidad que el original: deshacer
        # un gasto de Morelos se ve en Morelos.
        mirror = reversal_of(db, organization_id, entry, description, date, created_by=user_id)
        tag_entry(mirror, entry.business_unit_id, entry.fiscal_entity_id)

    movements = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type == source_type,
            FinancialTransaction.source_id == source_id,
        )
        .all()
    )
    undone = reversed_movement_ids(db, organization_id, [movement.id for movement in movements])
    movements = [movement for movement in movements if movement.id not in undone]
    for movement in movements:
        opposite = OPPOSITE_TYPE.get(movement.transaction_type)
        if opposite is None:
            continue
        record_transaction(
            db,
            organization_id=organization_id,
            financial_account_id=movement.financial_account_id,
            transaction_type=opposite,
            amount=Decimal(movement.amount),
            date=date,
            description=description,
            source_type=f"{source_type}_reversal",
            source_id=source_id,
            created_by=user_id,
            business_unit_id=movement.business_unit_id,
        )

    return {"entries": len(entries), "movements": len(movements)}


def live_source_entries(
    db: Session, organization_id: str, source_type: str, source_id: str
) -> list[JournalEntry]:
    """Las pólizas de una operación que siguen vigentes (sin su espejo)."""
    entries = _source_entries(db, organization_id, source_type, source_id)
    return _live_entries(entries, _mirrored_ids(entries))


def reverse_for_edit(
    db: Session,
    organization_id: str,
    *,
    source_type: str,
    source_id: str,
    description: str,
    user_id: str | None = None,
) -> dict:
    """Deshace el registro original para volver a asentarlo con datos corregidos.

    Cada póliza vigente recibe su espejo con LA MISMA fecha que el original: la
    corrección se ve en el mes donde ocurrió la compra o el crédito, no en el
    de hoy (por eso el caller exige que ese mes siga abierto). El movimiento de
    dinero se revierte igual, ligado al original. Nada se borra ni se edita.
    No hace commit.
    """
    entries = live_source_entries(db, organization_id, source_type, source_id)
    for entry in entries:
        mirror = reversal_of(db, organization_id, entry, description, entry.date, created_by=user_id)
        tag_entry(mirror, entry.business_unit_id, entry.fiscal_entity_id)

    movements = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type == source_type,
            FinancialTransaction.source_id == source_id,
        )
        .all()
    )
    undone = reversed_movement_ids(db, organization_id, [movement.id for movement in movements])
    movements = [movement for movement in movements if movement.id not in undone]
    for movement in movements:
        record_transaction(
            db,
            organization_id=organization_id,
            financial_account_id=movement.financial_account_id,
            transaction_type=OPPOSITE_TYPE[movement.transaction_type],
            amount=Decimal(movement.amount),
            date=movement.date,
            description=description,
            source_type=EDIT_REVERSAL_SOURCES[source_type],
            source_id=movement.id,
            created_by=user_id,
            business_unit_id=movement.business_unit_id,
        )
    return {"entries": len(entries), "movements": len(movements)}


def settlement_entry(
    db: Session,
    organization_id: str,
    movement: FinancialTransaction,
    *,
    kind: str,
    control_code: str,
    control_side: str,
) -> JournalEntry | None:
    """La póliza que acompañó a este pago (o cobro).

    El movimiento y su póliza nacen juntos en el mismo servicio pero no se
    ligan por id, así que se emparejan por lo que comparten: origen, tipo de
    póliza, fecha, monto en la cuenta de cartera (2100 o 1200) y la cuenta de
    dinero. Si hay varios iguales, el n-ésimo movimiento va con la n-ésima
    póliza: se registraron en el mismo orden.
    """
    cash_code = account_ledger_code(db, organization_id, movement.financial_account_id)
    amount = Decimal(movement.amount)

    siblings = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type == movement.source_type,
            FinancialTransaction.source_id == movement.source_id,
            FinancialTransaction.transaction_type == movement.transaction_type,
            FinancialTransaction.date == movement.date,
            FinancialTransaction.amount == movement.amount,
        )
        .order_by(FinancialTransaction.created_at, FinancialTransaction.id)
        .all()
    )
    siblings = [
        sibling
        for sibling in siblings
        if account_ledger_code(db, organization_id, sibling.financial_account_id) == cash_code
    ]
    rank = next((i for i, sibling in enumerate(siblings) if sibling.id == movement.id), None)
    if rank is None:
        return None

    entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.source_type == movement.source_type,
            JournalEntry.source_id == movement.source_id,
            JournalEntry.status == "POSTED",
            JournalEntry.kind == kind,
            JournalEntry.date == movement.date,
        )
        .order_by(JournalEntry.created_at, JournalEntry.folio)
        .all()
    )
    matches = []
    for entry in entries:
        if _is_mirror(entry):
            continue
        codes = _line_amounts(db, entry.id)
        control = codes.get(control_code, (Decimal("0"), Decimal("0")))
        cash = codes.get(cash_code, (Decimal("0"), Decimal("0")))
        control_amount = control[0] if control_side == "debit" else control[1]
        cash_amount = cash[1] if control_side == "debit" else cash[0]
        if control_amount == amount and cash_amount == amount:
            matches.append(entry)
    return matches[rank] if rank < len(matches) else None


def _line_amounts(db: Session, entry_id: str) -> dict[str, tuple[Decimal, Decimal]]:
    """{código: (cargos, abonos)} de una póliza."""
    totals: dict[str, tuple[Decimal, Decimal]] = {}
    rows = (
        db.query(Account.code, JournalEntryLine.debit, JournalEntryLine.credit)
        .join(Account, Account.id == JournalEntryLine.account_id)
        .filter(JournalEntryLine.journal_entry_id == entry_id)
        .all()
    )
    for code, debit, credit in rows:
        prev_debit, prev_credit = totals.get(code, (Decimal("0"), Decimal("0")))
        totals[code] = (prev_debit + Decimal(debit), prev_credit + Decimal(credit))
    return totals


def entry_line_total(db: Session, entry: JournalEntry, code: str, side: str) -> Decimal:
    debit, credit = _line_amounts(db, entry.id).get(code, (Decimal("0"), Decimal("0")))
    return debit if side == "debit" else credit


def entry_is_reversed(db: Session, organization_id: str, entry: JournalEntry) -> bool:
    return (
        db.query(JournalEntry.id)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.reference == f"{REVERSAL_PREFIX}{entry.id}",
        )
        .first()
        is not None
    )


def reverse_settlement(
    db: Session,
    organization_id: str,
    movement: FinancialTransaction,
    entry: JournalEntry,
    *,
    description: str,
    date: date_type,
    user_id: str | None,
) -> JournalEntry:
    """Revierte UN pago o cobro: la póliza espejo de la suya y el movimiento
    inverso en la misma cuenta de dinero. No hace commit."""
    opposite = OPPOSITE_TYPE[movement.transaction_type]
    mirror = reversal_of(db, organization_id, entry, description, date, created_by=user_id)
    tag_entry(mirror, entry.business_unit_id, entry.fiscal_entity_id)
    record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=movement.financial_account_id,
        transaction_type=opposite,
        amount=Decimal(movement.amount),
        date=date,
        description=description,
        source_type=SETTLEMENT_REVERSAL_SOURCES[movement.source_type],
        source_id=movement.id,
        created_by=user_id,
        business_unit_id=movement.business_unit_id,
    )
    return mirror


def settlement_rows(db: Session, organization_id: str, movements: list[FinancialTransaction]) -> list[dict]:
    """Pagos o cobros de una cuenta, cada uno con si ya se revirtió y cuándo."""
    reversals = {
        row.source_id: row
        for row in db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type.in_(tuple(SETTLEMENT_REVERSAL_SOURCES.values())),
            FinancialTransaction.source_id.in_([movement.id for movement in movements] or [""]),
        )
        .all()
    }
    items = []
    for movement in movements:
        reversal = reversals.get(movement.id)
        items.append(
            {
                "id": movement.id,
                "date": movement.date,
                "amount": movement.amount,
                "financial_account_id": movement.financial_account_id,
                "created_at": movement.created_at,
                "reversed": reversal is not None,
                "reversal_date": reversal.date if reversal else None,
                "reversed_at": reversal.created_at if reversal else None,
            }
        )
    return items
