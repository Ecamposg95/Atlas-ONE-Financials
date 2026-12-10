"""Reversos: la única forma correcta de deshacer contabilidad.

No se borra ni se edita nada. Se emite la póliza espejo y el movimiento de
dinero inverso, de modo que el libro conserve la historia completa: lo que pasó
y lo que se corrigió. Un auditor puede ver ambas.
"""

from __future__ import annotations

from datetime import date as date_type
from decimal import Decimal
from typing import Callable

from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.bank_reconciliation import BankMatch, BankStatement, BankStatementLine
from app.models.transaction import INFLOW_TYPES, FinancialTransaction
from app.services.accounting.rules import REVERSAL_PREFIX, reversal_of
from app.services.change_log import record_change
from app.services.dimensions import tag_entry
from app.services.operation_dates import assert_not_future
from app.services.transactions import account_ledger_code, record_transaction

EntryFilter = Callable[[JournalEntry], bool]
MovementFilter = Callable[[FinancialTransaction], bool]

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

# Origen del movimiento que deshace el registro original de una operación al
# corregir sus datos financieros: activos fijos y préstamos (R2·HU-17.a), gasto
# pagado, ingreso cobrado y por pagar (R3-02). Como en los pagos, su
# `source_id` es el movimiento revertido: una segunda corrección sabe cuál ya
# se deshizo y no lo revierte dos veces, y cancelar después sólo revierte lo vivo.
EDIT_REVERSAL_SOURCES = {
    "fixed_asset": "fixed_asset_edit_reversal",
    "loan": "loan_edit_reversal",
    "loan_payment": "loan_payment_reversal",
    "expense": "expense_edit_reversal",
    "income": "income_edit_reversal",
    "payable": "payable_edit_reversal",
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
    date: date_type | None,
    user_id: str | None = None,
) -> dict:
    """Revierte todas las pólizas y movimientos de una operación.

    `date=None` fecha cada espejo con la fecha de su original: el reverso cae
    en el mes de la operación (el caller valida que esté abierto).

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
        mirror = reversal_of(db, organization_id, entry, description, date or entry.date, created_by=user_id)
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
            date=date or movement.date,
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


def live_source_movements(
    db: Session, organization_id: str, source_type: str, source_id: str
) -> list[FinancialTransaction]:
    """Los movimientos de dinero de una operación que nadie ha revertido."""
    movements = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type == source_type,
            FinancialTransaction.source_id == source_id,
        )
        .order_by(FinancialTransaction.date, FinancialTransaction.created_at)
        .all()
    )
    # Una cancelación completa deja `<origen>_reversal` con el id de la operación.
    cancelled = (
        db.query(FinancialTransaction.id)
        .filter(
            FinancialTransaction.organization_id == organization_id,
            FinancialTransaction.source_type == f"{source_type}_reversal",
            FinancialTransaction.source_id == source_id,
        )
        .first()
        is not None
    )
    if cancelled:
        return []
    undone = reversed_movement_ids(db, organization_id, [movement.id for movement in movements])
    return [movement for movement in movements if movement.id not in undone]


def lock_operation(db: Session, model, organization_id: str, operation_id: str):
    """Relee la fila de la operación con FOR UPDATE: dos correcciones o una
    corrección y una cancelación simultáneas no revierten lo mismo dos veces."""
    # La sesión no hace autoflush: sin esto, `populate_existing` pisaría cambios
    # pendientes que el caller ya hizo a la fila en esta transacción.
    db.flush()
    row = (
        db.query(model)
        .filter(model.id == operation_id, model.organization_id == organization_id)
        .populate_existing()
        .with_for_update(of=model)
        .first()
    )
    if row is None:
        raise LookupError("La operación no existe.")
    return row


def _signed(movement: FinancialTransaction) -> Decimal:
    amount = Decimal(movement.amount)
    return amount if movement.transaction_type in INFLOW_TYPES else -amount


def _release_bank_matches(db: Session, organization_id: str, movements: list[FinancialTransaction]) -> int:
    """Desliga los movimientos de los renglones de estados de cuenta ABIERTOS.

    Un renglón que se queda sin movimientos vuelve a pendiente; si aún tiene
    otros, sólo se recalcula su diferencia. Uno CERRADO ya se validó antes.
    """
    if not movements:
        return 0
    ids = [movement.id for movement in movements]
    matches = (
        db.query(BankMatch)
        .filter(BankMatch.organization_id == organization_id, BankMatch.transaction_id.in_(ids))
        .all()
    )
    touched_lines = {match.line_id for match in matches}
    for match in matches:
        db.delete(match)
    db.flush()
    for line_id in touched_lines:
        line = db.get(BankStatementLine, line_id)
        remaining = (
            db.query(FinancialTransaction)
            .join(BankMatch, BankMatch.transaction_id == FinancialTransaction.id)
            .filter(BankMatch.line_id == line_id)
            .all()
        )
        if remaining:
            line.difference = Decimal(line.amount) - sum((_signed(t) for t in remaining), Decimal("0"))
        else:
            line.status = "PENDING"
            line.difference = None
            line.resolved_by = None
            line.resolved_at = None
            # R3-14: el renglón ya no apunta a lo que creó ni a cómo se resolvió.
            line.resolution = None
            line.source_type = None
            line.source_id = None
    return len(matches)


def assert_correctable(
    db: Session,
    organization_id: str,
    *,
    source_type: str,
    source_id: str,
    new_date: date_type | None,
    entries: EntryFilter | None = None,
    movements: MovementFilter | None = None,
    future_hint: str = "Regístralo el día que ocurra.",
) -> dict:
    """Guardián común de una corrección con reverso (R3-02, G1).

    - El mes de cada póliza y movimiento que se revierte (origen) y el de la
      fecha nueva (destino) deben estar abiertos.
    - La fecha nueva no puede ser futura.
    - Un movimiento conciliado en un estado de cuenta CERRADO no se toca; si el
      estado está ABIERTO, se desliga la coincidencia (el renglón vuelve a
      pendiente para conciliarlo con el movimiento nuevo).

    No hace commit. Devuelve lo que se revertirá, para que el caller lo use.
    """
    from app.domains.periods.service import assert_month_open

    live = [entry for entry in live_source_entries(db, organization_id, source_type, source_id)]
    if entries is not None:
        live = [entry for entry in live if entries(entry)]
    moving = live_source_movements(db, organization_id, source_type, source_id)
    if movements is not None:
        moving = [movement for movement in moving if movements(movement)]

    for day in sorted({entry.date for entry in live} | {movement.date for movement in moving}):
        assert_month_open(db, organization_id, day, "corregir esta operación")
    if new_date is not None:
        assert_month_open(db, organization_id, new_date, "mover la operación a esa fecha")
        assert_not_future(db, organization_id, new_date, future_hint)

    if moving:
        closed = (
            db.query(BankStatement.period_start, BankStatement.period_end)
            .join(BankStatementLine, BankStatementLine.statement_id == BankStatement.id)
            .join(BankMatch, BankMatch.line_id == BankStatementLine.id)
            .filter(
                BankMatch.organization_id == organization_id,
                BankMatch.transaction_id.in_([movement.id for movement in moving]),
                BankStatement.status == "CLOSED",
            )
            .first()
        )
        if closed is not None:
            start, end = closed
            raise ValueError(
                "Este movimiento está conciliado en un estado de cuenta cerrado "
                f"({start.strftime('%d/%m/%Y')} al {end.strftime('%d/%m/%Y')}). "
                "Reabre la conciliación para corregirlo."
            )
        _release_bank_matches(db, organization_id, moving)
    return {"entries": live, "movements": moving}


def assert_original_months_open(db: Session, organization_id: str, source_type: str, source_id: str) -> None:
    """Revertir en la fecha original (cancelar con `reversal_date="original"`)
    exige que los meses de lo vivo sigan abiertos."""
    from app.domains.periods.service import assert_month_open

    days = {entry.date for entry in live_source_entries(db, organization_id, source_type, source_id)}
    days |= {movement.date for movement in live_source_movements(db, organization_id, source_type, source_id)}
    for day in sorted(days):
        assert_month_open(db, organization_id, day, "revertir en la fecha original, o revierte con fecha de hoy")


def reverse_for_edit(
    db: Session,
    organization_id: str,
    *,
    source_type: str,
    source_id: str,
    description: str,
    user_id: str | None = None,
    entries: EntryFilter | None = None,
    movements: MovementFilter | None = None,
    reason: str | None = None,
) -> dict:
    """Deshace el registro original para volver a asentarlo con datos corregidos.

    Cada póliza vigente recibe su espejo con LA MISMA fecha que el original: la
    corrección se ve en el mes donde ocurrió la operación, no en el de hoy (por
    eso el caller exige que ese mes siga abierto, ver `assert_correctable`). El
    movimiento de dinero se revierte igual, ligado al original. Nada se borra
    ni se edita. No hace commit.

    `entries` y `movements` filtran qué revertir: p. ej. sólo el devengo de una
    por pagar (`entries=lambda e: e.kind == "DIARIO", movements=lambda m: False`).

    Devuelve los conteos y las pólizas originales revertidas (`reversed`), para
    que la póliza reemitida apunte a la suya con `correction_of_id`.
    """
    live = live_source_entries(db, organization_id, source_type, source_id)
    if entries is not None:
        live = [entry for entry in live if entries(entry)]
    for entry in live:
        mirror = reversal_of(db, organization_id, entry, description, entry.date, created_by=user_id)
        tag_entry(mirror, entry.business_unit_id, entry.fiscal_entity_id)
        # Bitácora de la póliza: cuál la revirtió y por qué.
        record_change(
            db,
            organization_id,
            entry,
            "REVERSE",
            user_id,
            before={"reversed_by": None},
            after={"reversed_by": mirror.folio},
            reason=reason or description,
            entity_type="journal_entry",
        )

    moving = live_source_movements(db, organization_id, source_type, source_id)
    if movements is not None:
        moving = [movement for movement in moving if movements(movement)]
    for movement in moving:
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
    return {"entries": len(live), "movements": len(moving), "reversed": live, "reversed_movements": moving}


def record_reissue(
    db: Session,
    organization_id: str,
    entry: JournalEntry,
    original: JournalEntry | None,
    user_id: str | None,
    reason: str | None,
) -> None:
    """Liga la póliza reemitida con la original y lo deja en la bitácora."""
    if original is not None:
        entry.correction_of_id = original.id
    record_change(
        db,
        organization_id,
        entry,
        "CREATE",
        user_id,
        after={
            "folio": entry.folio,
            "date": entry.date,
            "description": entry.description,
            "correction_of": original.folio if original is not None else None,
        },
        reason=reason,
        entity_type="journal_entry",
    )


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


class OperationView:
    """Lo que la vista previa de una corrección lee de la operación.

    La vista previa (`income.corrections.preview_correction`) resume la
    operación con su cuenta de dinero; una cuenta por cobrar o una póliza no
    tienen una. Delega todo lo demás a la operación, ya corregida al leerse.
    """

    def __init__(self, operation=None, **values):
        self._operation = operation
        self._values = values

    def __getattr__(self, name):
        values = self.__dict__.get("_values", {})
        if name in values:
            return values[name]
        operation = self.__dict__.get("_operation")
        if name == "financial_account_id" and not hasattr(type(operation), name):
            return None
        return getattr(operation, name)
