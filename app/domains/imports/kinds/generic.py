"""Kinds genéricos: un Excel/CSV de ingresos, de gastos o de efectivo.

El usuario dice qué columna es qué (mapeo) y cada fila se convierte en un
ingreso o un gasto, pagado o pendiente, a través de `build_income` / `build_expense`, sin
commit: `confirm_batch` hace el commit una sola vez (todas o ninguna).

Ingresos y gastos aceptan además IVA (monto, tasa, subtotal), notas, proyecto
y proveedor o cliente (R3-06). La tasa se deduce de las columnas del archivo y
siempre cae en 16 %, 8 % o 0 %; si no cuadra, la fila queda en error.

Lista 4 · 6: ingresos y gastos se pueden importar como pendientes, todo el lote
(valor por defecto «Importar como») o fila por fila (columna «Estado»). Un
pendiente se crea como en la captura manual: sin pago ni póliza, y la cuenta de
dinero es opcional. Efectivo siempre es pagado: es dinero que ya se movió.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_type
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.domains.expenses.schemas import ExpenseCreate
from app.domains.expenses.service import build_expense
from app.domains.imports.common import (
    PeriodCheck,
    category,
    created_external_ids,
    hash_external_id,
    normalize_payment_method,
    two,
    unit_index,
)
from app.domains.imports.kinds import ImportKind, KindField, register
from app.domains.income.schemas import IncomeCreate
from app.domains.income.service import build_income
from app.models.business_unit import BusinessUnit
from app.models.category import Category
from app.models.expense import Expense
from app.models.financial_account import FinancialAccount
from app.models.fiscal_entity import FiscalEntity
from app.models.import_batch import ImportBatch, ImportRow
from app.models.income import Income
from app.services.dimensions import normalize_alias
from app.services.imports.resolvers import NameIndex, ResolveError, customer_index, project_index, vendor_index
from app.services.imports.values import clean_text, parse_date, parse_money
from app.services.taxes import ALLOWED_RATES

# Tolerancia al deducir la tasa de IVA de los montos del archivo: 0.155 es 16 %.
RATE_TOLERANCE = Decimal("0.01")
# Tolerancia de centavos al comprobar que subtotal + IVA = total.
CENT_TOLERANCE = Decimal("0.01")

# Campos que ya existían antes del registro de kinds: se siguen aceptando en el
# mapeo de cualquier kind genérico aunque no apliquen (la UI vieja los manda).
LEGACY_FIELDS = (
    "fecha",
    "concepto",
    "monto",
    "ingreso",
    "egreso",
    "categoria",
    "cuenta",
    "unidad",
    "contribuyente",
    "referencia",
    "forma_pago",
)

F = KindField
FECHA = F("fecha", "Fecha", "Día en que se cobró o pagó.")
CONCEPTO = F("concepto", "Concepto")
MONTO = F("monto", "Monto", "El total, con IVA.")
CATEGORIA = F("categoria", "Categoría", "Si no la mapeas, elige una por defecto.")
CUENTA = F("cuenta", "Cuenta de dinero", "Si no la mapeas, elige una por defecto.")
UNIDAD = F("unidad", "Unidad", "Nombre, clave u otro nombre de la unidad.")
CONTRIBUYENTE = F("contribuyente", "Contribuyente")
REFERENCIA = F("referencia", "Referencia", "Folio, número de factura o de transferencia.")
FORMA_PAGO = F("forma_pago", "Forma de pago")
SUBTOTAL = F("subtotal", "Subtotal", "Antes de IVA. Sirve para deducir la tasa.")
IVA = F("iva", "IVA", "El monto del impuesto. Sirve para deducir la tasa.")
TASA_IVA = F("tasa_iva", "Tasa de IVA", "16, 8 o 0 (también 16 %, 0.16 o 0.08).")
NOTAS = F("notas", "Notas")
PROYECTO = F("proyecto", "Proyecto", "Nombre, clave u otro nombre del proyecto.")
PROVEEDOR = F("proveedor", "Proveedor", "Nombre, razón social, RFC u otro nombre del proveedor.")
CLIENTE = F("cliente", "Cliente", "Nombre o RFC del cliente.")
INGRESO = F("ingreso", "Entradas", "Para efectivo con dos columnas: lo que entró.")
EGRESO = F("egreso", "Salidas", "Para efectivo con dos columnas: lo que salió.")
ESTADO = F("estado", "Estado", "Pagado o pendiente. Vacío: lo que elijas para todo el lote.")

D_CATEGORY = F("category_id", "Categoría por defecto")
D_INCOME_CATEGORY = F("income_category_id", "Categoría de entradas por defecto")
D_EXPENSE_CATEGORY = F("expense_category_id", "Categoría de salidas por defecto")
D_ACCOUNT = F("financial_account_id", "Cuenta de dinero por defecto")
D_UNIT = F("business_unit_id", "Unidad por defecto")
D_STATUS = F("status", "Importar como", "Pagados (se registra el pago) o pendientes (sin pago ni póliza).")

PAID, PENDING = "PAID", "PENDING"
# Lo que se acepta en la columna Estado, normalizado en minúsculas y sin acentos.
STATUS_ALIASES = {
    "pagado": PAID,
    "pagada": PAID,
    "pagados": PAID,
    "pagadas": PAID,
    "cobrado": PAID,
    "cobrada": PAID,
    "liquidado": PAID,
    "liquidada": PAID,
    "paid": PAID,
    "si": PAID,
    "pendiente": PENDING,
    "pendientes": PENDING,
    "por pagar": PENDING,
    "por cobrar": PENDING,
    "no pagado": PENDING,
    "sin pagar": PENDING,
    "pending": PENDING,
    "no": PENDING,
}


def parse_status(value) -> str | None:
    """«Pagado», «PENDIENTE», «Por pagar»… → PAID / PENDING. Vacío → None."""
    text = clean_text(value)
    if not text:
        return None
    found = STATUS_ALIASES.get(normalize_alias(text).lower())
    if found is None:
        raise ValueError(f"Estado no válido: {text}. Usa «pagado» o «pendiente».")
    return found


# --- IVA -----------------------------------------------------------------------


def _snap_rate(rate: Decimal) -> Decimal | None:
    for allowed in ALLOWED_RATES:
        if abs(rate - allowed) <= RATE_TOLERANCE:
            return allowed
    return None


def parse_rate(value) -> Decimal | None:
    """«16», «16 %», «0.16», «8», «0» → 0.16 / 0.08 / 0. Vacío → None."""
    text = clean_text(value).replace("%", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        rate = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"Tasa de IVA no válida: {clean_text(value)}. Usa 16, 8 o 0.") from None
    if rate > 1:
        rate = rate / 100
    snapped = _snap_rate(rate)
    if snapped is None:
        raise ValueError(f"Tasa de IVA no válida: {clean_text(value)}. Usa 16, 8 o 0.")
    return snapped


def resolve_rate(total: Decimal, iva: Decimal | None, subtotal: Decimal | None, rate: Decimal | None) -> Decimal:
    """La tasa de la fila a partir de lo que trae el archivo.

    Con IVA o subtotal se deduce (IVA ÷ subtotal) y se redondea a 16, 8 o 0 %
    con tolerancia de ±0.01. Si además viene la tasa, tiene que coincidir. Sin
    nada de eso, la tasa es 0 (como siempre ha importado el genérico).
    """
    if subtotal is not None and iva is not None and abs(subtotal + iva - total) > CENT_TOLERANCE:
        raise ValueError(
            f"Subtotal (${subtotal:,.2f}) más IVA (${iva:,.2f}) no da el total (${total:,.2f})."
        )
    implied: Decimal | None = None
    if iva is not None or subtotal is not None:
        if iva is None:
            iva = total - subtotal
        base = subtotal if subtotal is not None else total - iva
        if base <= 0:
            raise ValueError("El subtotal tiene que ser mayor a cero.")
        implied = _snap_rate(iva / base)
        if implied is None:
            raise ValueError(
                f"El IVA (${iva:,.2f}) no es 16 %, 8 % ni 0 % del subtotal (${base:,.2f}): revisa la fila."
            )
    if rate is not None and implied is not None and rate != implied:
        raise ValueError(
            f"La tasa de IVA ({rate * 100:.0f} %) no cuadra con el IVA del archivo ({implied * 100:.0f} %)."
        )
    if rate is not None:
        return rate
    return implied if implied is not None else Decimal("0")


# --- Contexto del lote -----------------------------------------------------------


@dataclass
class GenericContext:
    db: Session
    org_id: str
    mapping: dict
    defaults: dict
    units: dict
    accounts: dict
    entities: dict
    categories: dict
    created: set[str]
    periods: PeriodCheck
    vendors: NameIndex | None = None
    projects: NameIndex | None = None
    customers: NameIndex | None = None
    seen: set[str] = field(default_factory=set)
    # (dirección, fecha) → hashes de lo vivo ese día (no cancelado).
    live: dict[tuple[str, date_type], set[str]] = field(default_factory=dict)

    def live_hashes(self, direction: str, when: date_type) -> set[str]:
        key = (direction, when)
        if key not in self.live:
            model = Income if direction == "INCOME" else Expense
            rows = (
                self.db.query(model.amount, model.description)
                .filter(
                    model.organization_id == self.org_id,
                    model.date == when,
                    model.status != "CANCELLED",
                )
                .all()
            )
            self.live[key] = {hash_external_id(when, Decimal(amount), description) for amount, description in rows}
        return self.live[key]


class GenericKind(ImportKind):
    """INCOMES, EXPENSES y CASH: comparten la lectura; cambian los campos."""

    def __init__(self, code: str, label: str, description: str, fields, required, defaults) -> None:
        self.code = code
        self.label = label
        self.description = description
        self.fields = tuple(fields)
        self.required = tuple(required)
        self.defaults = tuple(defaults)

    # --- Mapeo ----------------------------------------------------------------

    def allowed_fields(self) -> set[str]:
        return set(self.field_keys()) | set(LEGACY_FIELDS)

    def check_mapping(self, mapping: dict[str, str]) -> None:
        unknown = [k for k in mapping if k not in self.allowed_fields()]
        if unknown:
            raise ValueError(f"Campo de mapeo desconocido: {', '.join(unknown)}.")
        if "fecha" not in mapping or "concepto" not in mapping:
            raise ValueError("Indica qué columna es la fecha y cuál es el concepto.")
        two_columns = "ingreso" in mapping or "egreso" in mapping
        if self.code == "CASH" and two_columns:
            if not ("ingreso" in mapping and "egreso" in mapping):
                raise ValueError("Para efectivo indica la columna de entradas y la de salidas, o una sola con signo.")
        elif "monto" not in mapping:
            raise ValueError("Indica qué columna es el monto.")

    def resolve_defaults(self, db: Session, org_id: str, defaults: dict) -> dict:
        resolved: dict = {}
        for key, category_kind in (
            ("category_id", "INCOME" if self.code == "INCOMES" else "EXPENSE"),
            ("income_category_id", "INCOME"),
            ("expense_category_id", "EXPENSE"),
        ):
            if defaults.get(key):
                if category(db, org_id, defaults[key], category_kind) is None:
                    raise ValueError("La categoría por defecto no existe.")
                resolved[key] = defaults[key]
        if defaults.get("financial_account_id"):
            account = (
                db.query(FinancialAccount)
                .filter(
                    FinancialAccount.id == defaults["financial_account_id"],
                    FinancialAccount.organization_id == org_id,
                    FinancialAccount.active.is_(True),
                    FinancialAccount.deleted_at.is_(None),
                )
                .first()
            )
            if account is None:
                raise ValueError("La cuenta de dinero por defecto no existe.")
            if self.code == "CASH" and account.type != "CASH":
                raise ValueError("Para efectivo elige una caja.")
            resolved["financial_account_id"] = account.id
        if defaults.get("business_unit_id"):
            unit = (
                db.query(BusinessUnit)
                .filter(
                    BusinessUnit.id == defaults["business_unit_id"],
                    BusinessUnit.organization_id == org_id,
                    BusinessUnit.active.is_(True),
                )
                .first()
            )
            if unit is None:
                raise ValueError("La unidad por defecto no existe.")
            resolved["business_unit_id"] = unit.id
        if defaults.get("status"):
            if self.code == "CASH":
                raise ValueError("Los movimientos de efectivo siempre se importan como pagados.")
            if defaults["status"] not in (PAID, PENDING):
                raise ValueError("«Importar como» debe ser pagados o pendientes.")
            resolved["status"] = defaults["status"]
        return resolved

    def prepare(self, db: Session, org_id: str, mapping: dict, defaults: dict) -> GenericContext:
        accounts = {
            normalize_alias(a.name): a
            for a in db.query(FinancialAccount)
            .filter(
                FinancialAccount.organization_id == org_id,
                FinancialAccount.active.is_(True),
                FinancialAccount.deleted_at.is_(None),
            )
            .all()
        }
        entities = {
            normalize_alias(e.name): e
            for e in db.query(FiscalEntity)
            .filter(FiscalEntity.organization_id == org_id, FiscalEntity.active.is_(True))
            .all()
        }
        categories = {
            kind: {
                normalize_alias(c.name): c
                for c in db.query(Category)
                .filter(Category.organization_id == org_id, Category.kind == kind, Category.active.is_(True))
                .all()
            }
            for kind in ("INCOME", "EXPENSE")
        }
        return GenericContext(
            db=db,
            org_id=org_id,
            mapping=mapping,
            defaults=defaults,
            units=unit_index(db, org_id),
            accounts=accounts,
            entities=entities,
            categories=categories,
            created=created_external_ids(db, org_id, self.code),
            periods=PeriodCheck(db, org_id),
            vendors=vendor_index(db, org_id) if "proveedor" in mapping else None,
            projects=project_index(db, org_id) if "proyecto" in mapping else None,
            customers=customer_index(db, org_id) if "cliente" in mapping else None,
        )

    # --- Clasificación -----------------------------------------------------------

    def classify(self, ctx: GenericContext, raw: dict, payload: dict) -> tuple[str, str | None]:
        kind, mapping, defaults = self.code, ctx.mapping, ctx.defaults

        def cell(name: str):
            column = mapping.get(name)
            return raw.get(column) if column else None

        def money_or_none(name: str) -> Decimal | None:
            value = cell(name)
            if name not in mapping or clean_text(value) == "":
                return None
            return abs(parse_money(value))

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
            if kind == "CASH" and "ingreso" in mapping:
                inflow = parse_money(cell("ingreso"))
                outflow = parse_money(cell("egreso"))
                if inflow > 0 and outflow > 0:
                    return "ERROR", "La fila trae entrada y salida a la vez."
                amount, direction = (inflow, "INCOME") if inflow > 0 else (outflow, "EXPENSE")
            else:
                signed = parse_money(cell("monto"))
                if kind == "INCOMES":
                    amount, direction = abs(signed), "INCOME"
                elif kind == "EXPENSES":
                    amount, direction = abs(signed), "EXPENSE"
                else:
                    amount, direction = abs(signed), ("INCOME" if signed > 0 else "EXPENSE")
        except ValueError as exc:
            return "ERROR", str(exc)
        if amount <= 0:
            return "ERROR", "El monto debe ser mayor a cero."
        payload["amount"] = str(two(amount))
        payload["direction"] = direction

        external_id = hash_external_id(when, amount, description)
        payload["external_id"] = external_id
        if external_id in ctx.seen:
            return "DUPLICATE", "Repetido en el archivo."
        ctx.seen.add(external_id)
        if external_id in ctx.created:
            return "DUPLICATE", "Esta operación ya se importó antes."
        # R3-06: también contra lo capturado a mano (o por otra vía) y no cancelado.
        if external_id in ctx.live_hashes(direction, when):
            noun = "un ingreso" if direction == "INCOME" else "un gasto"
            return "DUPLICATE", f"Ya existe {noun} con la misma fecha, monto y concepto."

        closed = ctx.periods.date_message(when)
        if closed:
            return "ERROR", closed

        category_kind = "INCOME" if direction == "INCOME" else "EXPENSE"
        category_name = clean_text(cell("categoria"))
        found = ctx.categories[category_kind].get(normalize_alias(category_name)) if category_name else None
        if found is not None:
            payload["category_id"], payload["category_name"] = found.id, found.name
        elif category_name:
            return "ERROR", f"La categoría {category_name} no existe."
        else:
            default_key = (
                "category_id"
                if kind != "CASH"
                else ("income_category_id" if direction == "INCOME" else "expense_category_id")
            )
            if not defaults.get(default_key):
                return "ERROR", "Falta la categoría: mapea una columna o elige una por defecto."
            payload["category_id"] = defaults[default_key]

        status = PAID
        if kind in ("INCOMES", "EXPENSES"):
            try:
                status = parse_status(cell("estado")) or defaults.get("status") or PAID
            except ValueError as exc:
                return "ERROR", str(exc)
        payload["status"] = status

        account_name = clean_text(cell("cuenta"))
        account = ctx.accounts.get(normalize_alias(account_name)) if account_name else None
        if account is not None:
            if kind == "CASH" and account.type != "CASH":
                return "ERROR", f"{account.name} no es una caja."
            payload["financial_account_id"], payload["account_name"] = account.id, account.name
        elif account_name:
            return "ERROR", f"La cuenta {account_name} no existe."
        elif defaults.get("financial_account_id"):
            payload["financial_account_id"] = defaults["financial_account_id"]
        elif status == PAID:
            return "ERROR", "Falta la cuenta de dinero: mapea una columna o elige una por defecto."

        unit_name = clean_text(cell("unidad"))
        if unit_name:
            unit = ctx.units.get(normalize_alias(unit_name))
            if unit is None:
                return "ERROR", f"Unidad desconocida: {unit_name}. Agrégala como alias en Configuración."
            payload["business_unit_id"], payload["unit_name"] = unit.id, unit.name
        elif defaults.get("business_unit_id"):
            payload["business_unit_id"] = defaults["business_unit_id"]

        entity_name = clean_text(cell("contribuyente"))
        if entity_name:
            entity = ctx.entities.get(normalize_alias(entity_name))
            if entity is None:
                return "ERROR", f"Contribuyente desconocido: {entity_name}."
            payload["fiscal_entity_id"], payload["entity_name"] = entity.id, entity.name

        reference = clean_text(cell("referencia"))
        if reference:
            payload["reference"] = reference[:100]
        method = normalize_payment_method(cell("forma_pago"))
        if method:
            payload["payment_method"] = method

        # --- R3-06: IVA, notas, proyecto, proveedor y cliente ----------------
        if kind in ("INCOMES", "EXPENSES"):
            try:
                rate = resolve_rate(
                    amount, money_or_none("iva"), money_or_none("subtotal"), parse_rate(cell("tasa_iva"))
                )
            except ValueError as exc:
                return "ERROR", str(exc)
            payload["tax_rate"] = str(rate)

        notes = clean_text(cell("notas"))
        if notes:
            payload["notes"] = notes[:1000]

        try:
            project_name = clean_text(cell("proyecto"))
            if project_name and ctx.projects is not None:
                project = ctx.projects.resolve(project_name)
                payload["project_id"], payload["project_name"] = project.id, project.name
            vendor_name = clean_text(cell("proveedor"))
            if vendor_name and ctx.vendors is not None:
                vendor = ctx.vendors.resolve(vendor_name)
                payload["vendor_id"], payload["vendor_name"] = vendor.id, vendor.name
            customer_name = clean_text(cell("cliente"))
            if customer_name and ctx.customers is not None:
                customer = ctx.customers.resolve(customer_name)
                payload["customer_id"], payload["customer_name"] = customer.id, customer.name
        except ResolveError as exc:
            return "ERROR", str(exc)
        return "OK", None

    # --- Confirmar ------------------------------------------------------------------

    def confirm(self, db: Session, org_id: str, batch: ImportBatch, rows: list[ImportRow], user_id: str) -> int:
        created = 0
        for row in rows:
            if row.status != "OK":
                continue
            payload = row.payload
            when = date_type.fromisoformat(payload["date"])
            # Lotes clasificados antes de la lista 4 no traen estado: pagados, como entonces.
            status = payload.get("status") or PAID
            common = dict(
                date=when,
                description=payload["description"],
                amount=Decimal(payload["amount"]),
                # Lotes clasificados antes de R3-06 no traen tasa: 0, como entonces.
                tax_rate=Decimal(payload.get("tax_rate") or "0"),
                category_id=payload["category_id"],
                project_id=payload.get("project_id"),
                business_unit_id=payload.get("business_unit_id"),
                fiscal_entity_id=payload.get("fiscal_entity_id"),
                financial_account_id=payload.get("financial_account_id"),
                payment_method=payload.get("payment_method"),
                reference=payload.get("reference"),
                notes=payload.get("notes"),
                status=status,
            )
            paid_at = datetime.combine(when, time.min, tzinfo=timezone.utc) if status == PAID else None
            if payload["direction"] == "INCOME":
                income = build_income(
                    db, org_id, IncomeCreate(customer_id=payload.get("customer_id"), **common), created_by=user_id
                )
                if paid_at is not None:
                    income.paid_at = paid_at
                row.result_type, row.result_id = "income", income.id
            else:
                expense = build_expense(
                    db, org_id, ExpenseCreate(vendor_id=payload.get("vendor_id"), **common), created_by=user_id
                )
                if paid_at is not None:
                    expense.paid_at = paid_at
                row.result_type, row.result_id = "expense", expense.id
            row.status, row.message = "CREATED", None
            created += 1
        return created


_BASE_FIELDS = (FECHA, CONCEPTO, MONTO, CATEGORIA, CUENTA, UNIDAD, CONTRIBUYENTE, REFERENCIA, FORMA_PAGO)
_TAX_FIELDS = (SUBTOTAL, IVA, TASA_IVA, NOTAS, PROYECTO, ESTADO)

register(
    GenericKind(
        "INCOMES",
        "Ingresos",
        "Un Excel o CSV de ventas o cobros: cada fila es un ingreso, cobrado o pendiente de cobro.",
        (*_BASE_FIELDS, *_TAX_FIELDS, CLIENTE),
        ("fecha", "concepto", "monto"),
        (D_CATEGORY, D_ACCOUNT, D_UNIT, D_STATUS),
    )
)
register(
    GenericKind(
        "EXPENSES",
        "Gastos",
        "Un Excel o CSV de gastos: cada fila es un gasto, pagado o pendiente de pago.",
        (*_BASE_FIELDS, *_TAX_FIELDS, PROVEEDOR),
        ("fecha", "concepto", "monto"),
        (D_CATEGORY, D_ACCOUNT, D_UNIT, D_STATUS),
    )
)
register(
    GenericKind(
        "CASH",
        "Efectivo",
        "Movimientos de una caja: entradas como ingresos y salidas como gastos. "
        "El monto va con signo, o en dos columnas (entradas y salidas).",
        (FECHA, CONCEPTO, MONTO, INGRESO, EGRESO, CATEGORIA, CUENTA, UNIDAD, CONTRIBUYENTE, REFERENCIA, FORMA_PAGO),
        ("fecha", "concepto", "monto"),
        (D_INCOME_CATEGORY, D_EXPENSE_CATEGORY, D_ACCOUNT, D_UNIT),
    )
)
