"""Kind de cuentas por pagar (R3-07): un Excel/CSV con lo que se le debe a proveedores.

Cada fila es una cuenta por pagar que se registra con `build_payable` (sin
commit): `confirm_batch` hace el commit una sola vez (todas o ninguna).

Fecha de corte: una deuda que nació antes del corte ya tiene su gasto en los
meses previos al sistema; entra fechada en el corte contra la cuenta puente de
apertura (3901), nunca a resultados. El monto de esa fila es lo que se debía
al corte. Lo posterior al corte se registra normal (devengo del gasto).

Duplicados: por proveedor y referencia (folio de la factura) contra lo ya
registrado y no cancelado; sin referencia, por proveedor, fecha, monto y concepto.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_type
from datetime import timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domains.imports.common import (
    PeriodCheck,
    category,
    created_external_ids,
    hash_external_id,
    opening_date,
    two,
    unit_index,
)
from app.domains.imports.kinds import ImportKind, KindField, register
from app.domains.imports.kinds.generic import parse_rate, resolve_rate
from app.domains.payables.schemas import PayableCreate
from app.domains.payables.service import build_payable
from app.models.business_unit import BusinessUnit
from app.models.category import Category
from app.models.import_batch import ImportBatch, ImportRow
from app.models.payable import Payable
from app.services.dimensions import normalize_alias
from app.services.imports.resolvers import NameIndex, ResolveError, project_index, vendor_index
from app.services.imports.values import clean_text, parse_date, parse_money

# Sin fecha de vencimiento en el archivo, la cuenta vence a 30 días.
DEFAULT_DUE_DAYS = 30

F = KindField
FIELDS = (
    F("fecha", "Fecha", "Día de la factura o del compromiso. Si es anterior al corte, entra con la apertura."),
    F("proveedor", "Proveedor", "Nombre, razón social, RFC u otro nombre del proveedor."),
    F("concepto", "Concepto"),
    F("monto", "Monto", "Lo que se debe, con IVA. Si es anterior al corte, lo que se debía al corte."),
    F("vence", "Vence", f"Fecha de vencimiento. Si no viene, a {DEFAULT_DUE_DAYS} días de la fecha."),
    F("referencia", "Referencia", "Folio o número de factura. Evita registrar dos veces la misma."),
    F("categoria", "Categoría", "Si no la mapeas, elige una por defecto."),
    F("subtotal", "Subtotal", "Antes de IVA. Sirve para deducir la tasa."),
    F("iva", "IVA", "El monto del impuesto. Sirve para deducir la tasa."),
    F("tasa_iva", "Tasa de IVA", "16, 8 o 0 (también 16 %, 0.16 o 0.08)."),
    F("unidad", "Unidad", "Nombre, clave u otro nombre de la unidad."),
    F("proyecto", "Proyecto", "Nombre, clave u otro nombre del proyecto."),
    F("notas", "Notas"),
)
REQUIRED = ("fecha", "proveedor", "concepto", "monto")
DEFAULTS = (
    F("category_id", "Categoría por defecto"),
    F("business_unit_id", "Unidad por defecto"),
)


def payable_key(vendor_id: str, reference: str) -> str:
    return f"payable|{vendor_id}|{normalize_alias(reference)}"[:120]


@dataclass
class PayablesContext:
    db: Session
    org_id: str
    mapping: dict
    defaults: dict
    cutoff: date_type | None
    periods: PeriodCheck
    vendors: NameIndex
    projects: NameIndex | None
    units: dict
    categories: dict[str, Category]
    created: set[str]
    live: set[str]
    seen: set[str] = field(default_factory=set)


def _live_keys(db: Session, org_id: str) -> set[str]:
    """Llaves de las cuentas por pagar vigentes (no canceladas) de la empresa."""
    keys: set[str] = set()
    rows = (
        db.query(Payable.vendor_id, Payable.reference, Payable.date, Payable.amount, Payable.description)
        .filter(Payable.organization_id == org_id, Payable.status != "CANCELLED")
        .all()
    )
    for vendor_id, reference, when, amount, description in rows:
        if reference:
            keys.add(payable_key(vendor_id, reference))
        keys.add(f"{vendor_id}|{hash_external_id(when, Decimal(amount), description)}")
    return keys


class PayablesKind(ImportKind):
    code = "PAYABLES"
    label = "Por pagar"
    description = (
        "Un Excel o CSV de facturas por pagar: cada fila es una cuenta con su proveedor. "
        "Lo anterior a la fecha de corte entra con la apertura, sin tocar resultados."
    )
    fields = FIELDS
    required = REQUIRED
    defaults = DEFAULTS

    def resolve_defaults(self, db: Session, org_id: str, defaults: dict) -> dict:
        resolved = super().resolve_defaults(db, org_id, defaults)
        if resolved.get("category_id") and category(db, org_id, resolved["category_id"], "EXPENSE") is None:
            raise ValueError("La categoría por defecto no existe.")
        if resolved.get("business_unit_id"):
            unit = (
                db.query(BusinessUnit)
                .filter(
                    BusinessUnit.id == resolved["business_unit_id"],
                    BusinessUnit.organization_id == org_id,
                    BusinessUnit.active.is_(True),
                )
                .first()
            )
            if unit is None:
                raise ValueError("La unidad por defecto no existe.")
        return resolved

    def prepare(self, db: Session, org_id: str, mapping: dict, defaults: dict) -> PayablesContext:
        categories = {
            normalize_alias(c.name): c
            for c in db.query(Category)
            .filter(Category.organization_id == org_id, Category.kind == "EXPENSE", Category.active.is_(True))
            .all()
        }
        return PayablesContext(
            db=db,
            org_id=org_id,
            mapping=mapping,
            defaults=defaults,
            cutoff=opening_date(db, org_id),
            periods=PeriodCheck(db, org_id),
            vendors=vendor_index(db, org_id),
            projects=project_index(db, org_id) if "proyecto" in mapping else None,
            units=unit_index(db, org_id),
            categories=categories,
            created=created_external_ids(db, org_id, self.code),
            live=_live_keys(db, org_id),
        )

    def classify(self, ctx: PayablesContext, raw: dict, payload: dict) -> tuple[str, str | None]:
        mapping, defaults = ctx.mapping, ctx.defaults

        def cell(name: str):
            column = mapping.get(name)
            return raw.get(column) if column else None

        def money_or_none(name: str) -> Decimal | None:
            if name not in mapping or clean_text(cell(name)) == "":
                return None
            return abs(parse_money(cell(name)))

        try:
            when = parse_date(cell("fecha"))
        except ValueError as exc:
            return "ERROR", str(exc)
        payload["date"] = when.isoformat()

        description = clean_text(cell("concepto"))
        if not description:
            return "ERROR", "Falta el concepto."
        payload["description"] = description[:500]

        try:
            amount = abs(parse_money(cell("monto")))
        except ValueError as exc:
            return "ERROR", str(exc)
        if amount <= 0:
            return "ERROR", "El monto debe ser mayor a cero."
        payload["amount"] = str(two(amount))

        vendor_name = clean_text(cell("proveedor"))
        if not vendor_name:
            return "ERROR", "Falta el proveedor."
        try:
            vendor = ctx.vendors.resolve(vendor_name)
        except ResolveError as exc:
            return "ERROR", str(exc)
        payload["vendor_id"], payload["vendor_name"] = vendor.id, vendor.name

        reference = clean_text(cell("referencia"))[:100]
        if reference:
            payload["reference"] = reference
            external_id = payable_key(vendor.id, reference)
        else:
            external_id = f"{vendor.id}|{hash_external_id(when, amount, description)}"[:120]
        payload["external_id"] = external_id
        if external_id in ctx.seen:
            return "DUPLICATE", "Repetida en el archivo."
        if external_id in ctx.created:
            return "DUPLICATE", "Esta cuenta ya se importó antes."
        if external_id in ctx.live:
            if reference:
                return "DUPLICATE", f"Ya existe una cuenta por pagar de {vendor.name} con la referencia {reference}."
            return "DUPLICATE", f"Ya existe una cuenta por pagar de {vendor.name} con la misma fecha, monto y concepto."

        try:
            due = parse_date(cell("vence")) if clean_text(cell("vence")) else when + timedelta(days=DEFAULT_DUE_DAYS)
        except ValueError as exc:
            return "ERROR", f"Vencimiento: {exc}"
        if due < when:
            return "ERROR", "El vencimiento no puede ser anterior a la fecha."
        payload["due_date"] = due.isoformat()

        if when > ctx.periods.today:
            return "ERROR", f"Fecha futura ({when.strftime('%d/%m/%Y')}): registra la cuenta cuando nace la deuda."
        if ctx.cutoff is not None and when < ctx.cutoff:
            # Anterior al corte: la póliza va en el corte, contra la apertura.
            payload["opening_date"] = ctx.cutoff.isoformat()
            closed = ctx.periods.closed_message(ctx.cutoff)
        else:
            closed = ctx.periods.closed_message(when)
        if closed:
            return "ERROR", closed

        category_name = clean_text(cell("categoria"))
        found = ctx.categories.get(normalize_alias(category_name)) if category_name else None
        if found is not None:
            payload["category_id"], payload["category_name"] = found.id, found.name
        elif category_name:
            return "ERROR", f"La categoría {category_name} no existe."
        elif defaults.get("category_id"):
            payload["category_id"] = defaults["category_id"]
        else:
            return "ERROR", "Falta la categoría: mapea una columna o elige una por defecto."

        unit_name = clean_text(cell("unidad"))
        if unit_name:
            unit = ctx.units.get(normalize_alias(unit_name))
            if unit is None:
                return "ERROR", f"Unidad desconocida: {unit_name}. Agrégala como alias en Configuración."
            payload["business_unit_id"], payload["unit_name"] = unit.id, unit.name
        elif defaults.get("business_unit_id"):
            payload["business_unit_id"] = defaults["business_unit_id"]

        try:
            rate = resolve_rate(amount, money_or_none("iva"), money_or_none("subtotal"), parse_rate(cell("tasa_iva")))
        except ValueError as exc:
            return "ERROR", str(exc)
        payload["tax_rate"] = str(rate)

        notes = clean_text(cell("notas"))
        if notes:
            payload["notes"] = notes[:1000]
        project_name = clean_text(cell("proyecto"))
        if project_name and ctx.projects is not None:
            try:
                project = ctx.projects.resolve(project_name)
            except ResolveError as exc:
                return "ERROR", str(exc)
            payload["project_id"], payload["project_name"] = project.id, project.name
        # Sólo una fila válida ocupa la llave: una con error no vuelve duplicada a la siguiente.
        ctx.seen.add(external_id)
        return "OK", None

    def confirm(self, db: Session, org_id: str, batch: ImportBatch, rows: list[ImportRow], user_id: str) -> int:
        created = 0
        for row in rows:
            if row.status != "OK":
                continue
            payload = row.payload
            opening = payload.get("opening_date")
            payable = build_payable(
                db,
                org_id,
                PayableCreate(
                    vendor_id=payload["vendor_id"],
                    description=payload["description"],
                    amount=Decimal(payload["amount"]),
                    tax_rate=Decimal(payload.get("tax_rate") or "0"),
                    date=date_type.fromisoformat(payload["date"]),
                    due_date=date_type.fromisoformat(payload["due_date"]),
                    category_id=payload["category_id"],
                    project_id=payload.get("project_id"),
                    business_unit_id=payload.get("business_unit_id"),
                    notes=payload.get("notes"),
                ),
                user_id,
                reference=payload.get("reference"),
                opening_date=date_type.fromisoformat(opening) if opening else None,
            )
            row.result_type, row.result_id = "payable", payable.id
            row.status, row.message = "CREATED", None
            created += 1
        return created


register(PayablesKind())
