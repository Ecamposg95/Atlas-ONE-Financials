"""Kind de cortes de caja (R3-08): los cortes de varios días o varias cajas en lote.

Cada fila es el corte de una caja en un día: lo contado, lo entregado y a dónde.
Al confirmar se llama a `hand_over` (abre o retoma el corte, lo cuenta y lo
entrega) fila por fila, en el orden del archivo y en una sola transacción:
todas o ninguna. La diferencia y el traspaso salen por las mismas reglas que el
flujo de Caja.

La vista previa simula el lote en ese mismo orden: el esperado de cada fila
incluye lo que las filas anteriores ya movieron (diferencias y entregas), para
que lo que se ve sea lo que se registra.

No hay `external_id`: un corte cancelado se puede volver a importar; el
duplicado se detecta contra el corte vigente de esa caja y ese día.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domains.cash_cuts.service import _live_cut, central_cash_account, day_flows, hand_over
from app.domains.imports.common import PeriodCheck, account_index, money_account, two, unit_index
from app.domains.imports.kinds import ImportKind, KindField, register
from app.models.financial_account import FinancialAccount
from app.models.import_batch import ImportBatch, ImportRow
from app.services.dimensions import normalize_alias
from app.services.imports.values import clean_text, parse_date, parse_money

DESTINATION_TYPES = ("CASH", "BANK")

F = KindField
FIELDS = (
    F("caja", "Caja", "Nombre de la caja, o la unidad si tiene una sola caja."),
    F("fecha", "Fecha", "Día del corte."),
    F("contado", "Contado", "El efectivo que se contó."),
    F("entregado", "Entregado", "Lo que se entregó. Si no viene, todo lo contado."),
    F("destino", "Entregado a", "Caja o banco que recibe. Si no viene, el destino por defecto o la caja central."),
    F("explicacion", "Explicación", "Obligatoria si lo contado no cuadra con lo esperado."),
)
REQUIRED = ("caja", "fecha", "contado")
DEFAULTS = (F("to_account_id", "Destino por defecto"),)


@dataclass
class CutsContext:
    db: Session
    org_id: str
    mapping: dict
    defaults: dict
    periods: PeriodCheck
    boxes: dict[str, FinancialAccount]
    destinations: dict[str, FinancialAccount]
    central: FinancialAccount | None
    seen: set[str] = field(default_factory=set)
    # Lo que las filas anteriores del lote ya movieron: (cuenta, día, monto).
    moved: list[tuple[str, date_type, Decimal, bool]] = field(default_factory=list)

    def carried(self, account_id: str, day: date_type) -> Decimal:
        """Cuánto cambia el esperado de esa caja ese día por las filas anteriores.

        La diferencia y la entrega de un corte propio cuentan desde el día
        siguiente (el esperado del mismo día no las incluye); lo que otra caja
        entregó aquí cuenta desde ese mismo día, como una entrada.
        """
        total = Decimal("0")
        for moved_account, moved_day, amount, own in self.moved:
            if moved_account != account_id:
                continue
            if moved_day < day or (not own and moved_day == day):
                total += amount
        return total


def _box_index(db: Session, org_id: str) -> dict[str, FinancialAccount]:
    """Nombre de la caja → caja; también la unidad cuando tiene una sola caja."""
    boxes = account_index(db, org_id, ("CASH",))
    by_unit: dict[str, list[FinancialAccount]] = {}
    for account in boxes.values():
        if account.business_unit_id:
            by_unit.setdefault(account.business_unit_id, []).append(account)
    for key, unit in unit_index(db, org_id).items():
        accounts = by_unit.get(unit.id) or []
        if len(accounts) == 1:
            boxes.setdefault(key, accounts[0])
    return boxes


class CashCutsKind(ImportKind):
    code = "CASH_CUTS"
    label = "Cortes de caja"
    description = (
        "Un Excel o CSV con los cortes del día: caja, fecha, contado y lo entregado. "
        "Cada fila se cuenta y se entrega como en Caja; las diferencias necesitan explicación."
    )
    fields = FIELDS
    required = REQUIRED
    defaults = DEFAULTS

    def resolve_defaults(self, db: Session, org_id: str, defaults: dict) -> dict:
        resolved = super().resolve_defaults(db, org_id, defaults)
        if resolved.get("to_account_id"):
            if money_account(db, org_id, resolved["to_account_id"], types=DESTINATION_TYPES) is None:
                raise ValueError("El destino por defecto tiene que ser una caja o un banco.")
        return resolved

    def prepare(self, db: Session, org_id: str, mapping: dict, defaults: dict) -> CutsContext:
        return CutsContext(
            db=db,
            org_id=org_id,
            mapping=mapping,
            defaults=defaults,
            periods=PeriodCheck(db, org_id),
            boxes=_box_index(db, org_id),
            destinations=account_index(db, org_id, DESTINATION_TYPES),
            central=central_cash_account(db, org_id),
        )

    def classify(self, ctx: CutsContext, raw: dict, payload: dict) -> tuple[str, str | None]:
        db, org_id, mapping = ctx.db, ctx.org_id, ctx.mapping

        def cell(name: str):
            column = mapping.get(name)
            return raw.get(column) if column else None

        box_name = clean_text(cell("caja"))
        if not box_name:
            return "ERROR", "Falta la caja."
        box = ctx.boxes.get(normalize_alias(box_name))
        if box is None:
            return "ERROR", f"Caja desconocida: {box_name}."
        payload["financial_account_id"], payload["account_name"] = box.id, box.name

        try:
            day = parse_date(cell("fecha"))
            counted = parse_money(cell("contado"))
            delivered = parse_money(cell("entregado")) if clean_text(cell("entregado")) else None
        except ValueError as exc:
            return "ERROR", str(exc)
        payload["date"] = day.isoformat()
        if counted < 0:
            return "ERROR", "Lo contado no puede ser negativo."
        if delivered is not None and delivered < 0:
            return "ERROR", "Lo entregado no puede ser negativo."
        counted = two(counted)
        delivered = counted if delivered is None else two(delivered)
        if delivered > counted:
            return "ERROR", "No se puede entregar más de lo contado."
        payload["counted_amount"], payload["delivered_amount"] = str(counted), str(delivered)
        payload["amount"] = str(delivered)

        key = f"{box.id}|{day.isoformat()}"
        if key in ctx.seen:
            return "DUPLICATE", "Esa caja ya tiene otro corte de ese día en el archivo."
        live = _live_cut(db, org_id, box.id, day)
        if live is not None and live.status == "DELIVERED":
            return "DUPLICATE", "Esa caja ya entregó su corte de ese día."

        if day > ctx.periods.today:
            return "ERROR", "El corte es de hoy o de un día que ya pasó."
        closed = ctx.periods.closed_message(day)
        if closed:
            return "ERROR", closed

        expected = two(day_flows(db, org_id, box, day)["expected_closing"] + ctx.carried(box.id, day))
        difference = counted - expected
        payload["expected_closing"], payload["difference"] = str(expected), str(difference)
        explanation = clean_text(cell("explicacion"))[:500]
        if explanation:
            payload["explanation"] = explanation
        if difference != 0 and not explanation:
            sign = "sobran" if difference > 0 else "faltan"
            return "ERROR", f"Se esperaban ${expected:,.2f} y {sign} ${abs(difference):,.2f}: agrega la explicación."

        destination: FinancialAccount | None = None
        if delivered > 0:
            destination_name = clean_text(cell("destino"))
            if destination_name:
                destination = ctx.destinations.get(normalize_alias(destination_name))
                if destination is None:
                    return "ERROR", f"Destino desconocido: {destination_name}. Tiene que ser una caja o un banco."
            elif ctx.defaults.get("to_account_id"):
                destination = db.get(FinancialAccount, ctx.defaults["to_account_id"])
            else:
                destination = ctx.central
            if destination is None:
                return "ERROR", "Indica a dónde se entregó: no hay una caja central."
            if destination.id == box.id:
                return "ERROR", "La caja no se entrega a sí misma."
            payload["to_account_id"], payload["to_account_name"] = destination.id, destination.name

        ctx.moved.append((box.id, day, difference - delivered, True))
        if destination is not None:
            ctx.moved.append((destination.id, day, delivered, False))
        # Sólo una fila válida ocupa la llave: una con error no vuelve duplicada a la siguiente.
        ctx.seen.add(key)
        return "OK", None

    def confirm(self, db: Session, org_id: str, batch: ImportBatch, rows: list[ImportRow], user_id: str) -> int:
        created = 0
        for row in rows:
            if row.status != "OK":
                continue
            payload = row.payload
            cut = hand_over(
                db,
                org_id,
                account_id=payload["financial_account_id"],
                day=date_type.fromisoformat(payload["date"]),
                counted_amount=Decimal(payload["counted_amount"]),
                explanation=payload.get("explanation"),
                delivered_amount=Decimal(payload["delivered_amount"]),
                to_account_id=payload.get("to_account_id"),
                user_id=user_id,
            )
            row.result_type, row.result_id = "cash_cut", cut.id
            row.status, row.message = "CREATED", None
            created += 1
        return created


register(CashCutsKind())
