"""Kind de Toronja: el reporte de ventas tal como sale del sistema.

No lleva mapeo: el formato es fijo. La lectura, la clasificación y la
confirmación siguen en `app/domains/imports/service.py`; aquí sólo se registra
para que el flujo común y `GET /api/imports/kinds` lo vean.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.domains.imports.kinds import ImportKind, KindField, register
from app.models.import_batch import ImportBatch, ImportRow


class ToronjaKind(ImportKind):
    code = "TORONJA"
    label = "Ventas de Toronja"
    description = (
        "El reporte de ventas de Toronja (.xls), sin abrirlo ni guardarlo en Excel. "
        "Agrupa los tickets por unidad, día y forma de pago; los adeudos van a Por cobrar."
    )
    mappable = False
    # Columnas que lee del reporte (informativas: no se mapean).
    fields = (
        KindField("FOLIO", "Folio"),
        KindField("FECHA", "Fecha"),
        KindField("VENDEDOR", "Vendedor", "Se asigna a la unidad por su nombre, clave u otro nombre."),
        KindField("GRAN TOTAL", "Gran total"),
        KindField("EFECTIVO", "Efectivo"),
        KindField("TARJETA DEBITO", "Tarjeta de débito"),
        KindField("TARJETA CREDITO", "Tarjeta de crédito"),
        KindField("TRANSFERENCIA", "Transferencia"),
        KindField("CREDITO", "Crédito"),
        KindField("ADEUDO", "Adeudo"),
        KindField("CANCELADO", "Cancelado"),
    )
    required = ("FOLIO", "FECHA", "VENDEDOR", "GRAN TOTAL", "EFECTIVO")

    def parse(self, db: Session, org_id: str, batch: ImportBatch, content: bytes) -> tuple[list[ImportRow], int]:
        from app.domains.imports import service
        from app.services.imports.toronja import ToronjaFormatError, parse_toronja

        try:
            parsed = parse_toronja(content)
        except ToronjaFormatError as exc:
            raise ValueError(str(exc)) from exc
        if len(parsed) > service.MAX_ROWS:
            raise ValueError("El archivo tiene más de 50,000 filas.")
        rows = service._classify_toronja(db, org_id, batch, parsed)
        return rows, service._count_toronja_operations(rows)

    def confirm(self, db: Session, org_id: str, batch: ImportBatch, rows: list[ImportRow], user_id: str) -> int:
        from app.domains.imports import service

        return service._confirm_toronja(db, org_id, batch, rows, user_id)


register(ToronjaKind())
