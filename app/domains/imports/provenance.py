"""De dónde salió una operación (R2·HU-13.b): archivo y fila importados, o quién la capturó.

La importación ya deja el rastro en `ImportRow` (`result_type`/`result_id` y, en
Toronja, `payload["results"]` con todo lo que creó la fila). Aquí sólo se lee:
no hace falta tocar las tablas de ingresos, gastos ni cuentas por cobrar/pagar.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import String, and_, cast, or_
from sqlalchemy.orm import Session

from app.models.change_log import ChangeLog
from app.models.expense import Expense
from app.models.import_batch import ImportBatch, ImportRow
from app.models.income import Income
from app.models.payable import Payable
from app.models.receivable import Receivable
from app.models.user import User

SOURCE_MODELS: dict[str, type] = {
    "expense": Expense,
    "income": Income,
    "receivable": Receivable,
    "payable": Payable,
}

# Tope de filas que se listan: una venta agrupada de Toronja junta cientos de tickets.
MAX_ROW_NUMBERS = 50


class ProvenanceNotFoundError(Exception):
    pass


class OperationProvenance(BaseModel):
    # import | web | assistant | agent | approval | system; None si no hay rastro.
    origin: str | None
    # Importación: "Toronja", "Excel" o "CSV".
    source_label: str | None = None
    batch_id: str | None = None
    filename: str | None = None
    # Filas del archivo (como las numera la vista previa), ordenadas; a lo más MAX_ROW_NUMBERS.
    row_numbers: list[int] = []
    row_count: int = 0
    imported_at: datetime | None = None
    imported_by: str | None = None
    # Quién la registró y cuándo (para todo origen).
    created_by: str | None = None
    created_at: datetime | None = None


def _source_label(batch: ImportBatch) -> str:
    if batch.kind == "TORONJA":
        return "Toronja"
    return "CSV" if (batch.filename or "").lower().endswith((".csv", ".txt")) else "Excel"


def _user_name(db: Session, user_id: str | None) -> str | None:
    if not user_id:
        return None
    return db.query(User.name).filter(User.id == user_id).scalar()


def provenance_of(db: Session, org_id: str, source_type: str, source_id: str) -> OperationProvenance:
    model = SOURCE_MODELS.get(source_type)
    if model is None:
        raise ProvenanceNotFoundError("Ese tipo de operación no tiene origen que mostrar.")
    entity = db.query(model).filter(model.id == source_id, model.organization_id == org_id).first()
    if entity is None:
        raise ProvenanceNotFoundError("No encontramos esa operación.")

    created_by = _user_name(db, getattr(entity, "created_by", None))
    created_at = getattr(entity, "created_at", None)

    # Toronja apunta `result_id` a lo primero que creó la fila (la venta); el
    # adeudo de la misma fila sólo queda en `payload["results"]`.
    match = and_(ImportRow.result_type == source_type, ImportRow.result_id == source_id)
    if source_type == "receivable":
        match = or_(match, and_(ImportRow.kind == "TORONJA", cast(ImportRow.payload, String).contains(source_id)))
    rows = (
        db.query(ImportRow.batch_id, ImportRow.row_number)
        .filter(ImportRow.organization_id == org_id, ImportRow.status == "CREATED", match)
        .order_by(ImportRow.row_number)
        .all()
    )
    if rows:
        batch_id = rows[0].batch_id
        batch = (
            db.query(ImportBatch)
            .filter(ImportBatch.id == batch_id, ImportBatch.organization_id == org_id)
            .first()
        )
        if batch is not None:
            numbers = [row.row_number for row in rows if row.batch_id == batch_id]
            return OperationProvenance(
                origin="import",
                source_label=_source_label(batch),
                batch_id=batch.id,
                filename=batch.filename,
                row_numbers=numbers[:MAX_ROW_NUMBERS],
                row_count=len(numbers),
                imported_at=batch.confirmed_at or created_at,
                # Quien confirmó es quien quedó como autor de la operación.
                imported_by=created_by or _user_name(db, batch.created_by),
                created_by=created_by,
                created_at=created_at,
            )

    created_event = (
        db.query(ChangeLog.source, ChangeLog.user_id)
        .filter(
            ChangeLog.organization_id == org_id,
            ChangeLog.entity_type == source_type,
            ChangeLog.entity_id == source_id,
            ChangeLog.action == "CREATE",
        )
        .order_by(ChangeLog.created_at)
        .first()
    )
    if created_event is not None:
        return OperationProvenance(
            origin=created_event.source,
            created_by=created_by or _user_name(db, created_event.user_id),
            created_at=created_at,
        )
    return OperationProvenance(origin=None, created_by=created_by, created_at=created_at)
