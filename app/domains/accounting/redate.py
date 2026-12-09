"""G6b (L3-1): refechar una póliza sin editarla.

Refechar nunca cambia la fecha ni el folio de una póliza asentada (invariantes
11 y 17). Emite el espejo con la fecha ORIGINAL y una póliza nueva con la fecha
destino, que toma el folio siguiente de ese mes y apunta a la original con
`correction_of_id`. Sustituye a los scripts del 3-dic.

Qué se puede refechar aquí:
- Una póliza manual: se reemite igual (cuentas, cargos, abonos, referencia,
  unidad y entidad) en la fecha nueva.
- El devengo de una cuenta por cobrar: se corrige la cuenta con su fecha
  nueva (G6a), así el documento y su póliza no se separan.

Lo demás tiene su lugar: lo que movió dinero se corrige desde la operación
(Corregir), el devengo de por pagar desde Editar, la apertura en Apertura y el
cierre anual reabriendo el ejercicio.
"""

from __future__ import annotations

from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domains.periods.service import assert_month_open
from app.domains.receivables.service import apply_receivable_update
from app.models.accounting import JournalEntry, JournalEntryLine
from app.services.accounting.engine import YEAR_CLOSE_SOURCE
from app.services.accounting.rules import (
    MANUAL_SOURCE,
    OPENING_SOURCE,
    REVERSAL_PREFIX,
    ManualLine,
    manual_entry,
    reversal_of,
)
from app.services.change_log import record_change
from app.services.dimensions import tag_entry
from app.services.operation_dates import assert_not_future
from app.services.reversals import record_reissue

REDATE_HINT = "Una póliza no puede quedar con fecha futura."


def lock_entry(db: Session, organization_id: str, entry_id: str) -> JournalEntry:
    """La póliza con FOR UPDATE: dos refechados simultáneos no la revierten dos veces."""
    entry = (
        db.query(JournalEntry)
        .filter(JournalEntry.id == entry_id, JournalEntry.organization_id == organization_id)
        .with_for_update(of=JournalEntry)
        .first()
    )
    if entry is None:
        raise LookupError("Esa póliza no existe.")
    return entry


def _already_reversed(db: Session, organization_id: str, entry: JournalEntry) -> bool:
    return (
        db.query(JournalEntry.id)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.reference == f"{REVERSAL_PREFIX}{entry.id}",
        )
        .first()
        is not None
    )


def assert_redatable(db: Session, organization_id: str, entry: JournalEntry, new_date: date_type, reason: str) -> None:
    """Lo que se puede refechar, con un mensaje que dice dónde corregir lo demás."""
    if entry.status != "POSTED":
        raise ValueError("Esta póliza no está contabilizada.")
    if entry.reference and entry.reference.startswith(REVERSAL_PREFIX):
        raise ValueError("Un reverso no se refecha: refecha la póliza original.")
    if _already_reversed(db, organization_id, entry):
        raise ValueError("Esta póliza ya fue revertida: refecha la que la sustituyó.")
    if entry.source_type == YEAR_CLOSE_SOURCE:
        raise ValueError("Una póliza de cierre se deshace reabriendo el ejercicio.")
    if entry.source_type == OPENING_SOURCE:
        raise ValueError("La apertura se corrige en Apertura, en la fecha de corte.")
    if entry.source_type == "payable" and entry.kind == "DIARIO":
        raise ValueError("Es el registro de una cuenta por pagar: cámbiale la fecha con Editar en Por pagar.")
    is_receivable_accrual = entry.source_type == "receivable" and entry.kind == "DIARIO"
    if entry.source_type != MANUAL_SOURCE and not is_receivable_accrual:
        raise ValueError(
            "Esta póliza nació de una operación con dinero: corrígela desde la operación "
            "(Corregir en el gasto o ingreso, o revierte el pago o cobro)."
        )
    if new_date == entry.date:
        raise ValueError("La póliza ya tiene esa fecha.")
    if not reason or len(reason.strip()) < 3:
        raise ValueError("Explica el motivo del cambio de fecha: queda en el historial.")


def redate_entry(
    db: Session, organization_id: str, entry_id: str, new_date: date_type, reason: str, user_id: str
) -> JournalEntry:
    """Refecha la póliza y devuelve la reemitida. No hace commit."""
    entry = lock_entry(db, organization_id, entry_id)
    reason = (reason or "").strip()
    assert_redatable(db, organization_id, entry, new_date, reason)

    if entry.source_type == "receivable":
        apply_receivable_update(db, organization_id, entry.source_id, {"date": new_date}, user_id, reason)
        db.flush()
        reissued = (
            db.query(JournalEntry)
            .filter(JournalEntry.organization_id == organization_id, JournalEntry.correction_of_id == entry.id)
            .order_by(JournalEntry.created_at.desc())
            .first()
        )
        if reissued is None:  # pragma: no cover - la corrección siempre reemite al cambiar la fecha
            raise ValueError("No se pudo reemitir el registro de la cuenta por cobrar.")
        return reissued

    assert_month_open(db, organization_id, entry.date, "refechar esta póliza")
    assert_month_open(db, organization_id, new_date, "mover la póliza a esa fecha")
    assert_not_future(db, organization_id, new_date, REDATE_HINT)

    lines = (
        db.query(JournalEntryLine)
        .filter(JournalEntryLine.journal_entry_id == entry.id)
        .all()
    )
    text = f"Cambio de fecha de {entry.folio}: {entry.description}"[:500]
    mirror = reversal_of(db, organization_id, entry, text, entry.date, created_by=user_id)
    tag_entry(mirror, entry.business_unit_id, entry.fiscal_entity_id)
    record_change(
        db,
        organization_id,
        entry,
        "REVERSE",
        user_id,
        before={"reversed_by": None},
        after={"reversed_by": mirror.folio},
        reason=reason,
        entity_type="journal_entry",
    )
    reissued = manual_entry(
        db,
        organization_id,
        date=new_date,
        description=entry.description,
        lines=[
            ManualLine(line.account_id, Decimal(line.debit), Decimal(line.credit), line.description) for line in lines
        ],
        reference=entry.reference,
        created_by=user_id,
    )
    tag_entry(reissued, entry.business_unit_id, entry.fiscal_entity_id)
    record_reissue(db, organization_id, reissued, entry, user_id, reason)
    return reissued
