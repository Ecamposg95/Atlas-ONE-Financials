"""Importación con vista previa: Toronja y archivos de Excel/CSV.

Flujo: subir → clasificar cada fila (OK / ERROR / DUPLICATE / SKIPPED) → el
usuario revisa → confirmar crea las operaciones de las filas OK en UNA
transacción (todas o ninguna) a través de los services de ingresos, gastos y
cuentas por cobrar: aquí no se arma ningún asiento ni se toca un saldo.

Privacidad: el `payload` de una fila de Toronja nunca lleva `CLIENTE` ni
`ESTUDIOS`; el parser ya no los entrega y aquí no se vuelven a leer.
"""

from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domains.imports.common import PeriodCheck as _PeriodCheck
from app.domains.imports.common import category as _category
from app.domains.imports.common import created_external_ids as _created_external_ids
from app.domains.imports.common import two as _two
from app.domains.imports.common import unit_index as _unit_index
from app.domains.imports.kinds import all_kinds, get_kind
from app.domains.imports.schemas import DEFAULT_FIELDS, DEFAULT_TORONJA_TAX_TREATMENT
from app.domains.income.schemas import IncomeCreate
from app.domains.income.service import build_income
from app.services.taxes import resolve_treatment
from app.domains.receivables.schemas import ReceivableCreate
from app.domains.receivables.service import build_receivable
from app.models.category import Category
from app.models.contact import Customer
from app.models.financial_account import ASSET_ACCOUNT_TYPES, FinancialAccount
from app.models.import_batch import ImportBatch, ImportRow
from app.models.organization import Organization
from app.services.change_log import change_source, record_change
from app.services.dimensions import normalize_alias
from app.services.imports.tabular import TabularFormatError, read_table

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ROWS = 50_000
PREVIEW_LIMIT = 200

def generic_kinds() -> tuple[str, ...]:
    """Kinds que se leen con mapeo de columnas (hoy INCOMES, EXPENSES y CASH)."""
    return tuple(kind.code for kind in all_kinds() if kind.mappable)


GENERIC_KINDS = generic_kinds()
TORONJA_SUPPORT_VENDOR = "SOPORTE TECNICO DEL SISTEMA"
TORONJA_CUSTOMER_NAME = "Pacientes (Toronja)"
DEFAULT_INCOME_CATEGORY = "Ventas"
RECEIVABLE_DAYS = 30
# Cuentas donde puede caer dinero cobrado. `PROCESSOR` (procesador de tarjetas)
# lo introduce otro bloque: si el tipo no existe aún, cualquier cuenta de dinero
# de activo sirve como procesador.
MONEY_ACCOUNT_TYPES = tuple(ASSET_ACCOUNT_TYPES) + ("PROCESSOR",)

# Forma de pago de Toronja → (clave del payload con la cuenta, método del movimiento, etiqueta)
TORONJA_FORMS = (
    ("cash", "cash_account_id", "EFECTIVO", "efectivo"),
    # L4-9: débito y crédito van al mismo procesador, pero cada uno con su forma
    # de cobro para reportarlos por separado. Antes del 10-dic se sumaban en «TARJETA».
    ("debit_card", "processor_account_id", "TARJETA_DEBITO", "tarjeta de débito"),
    ("credit_card", "processor_account_id", "TARJETA_CREDITO", "tarjeta de crédito"),
    ("transfer", "bank_account_id", "TRANSFERENCIA", "transferencia"),
)
class ImportNotFoundError(LookupError):
    pass


# --- Utilidades ---------------------------------------------------------------


def _jsonable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date_type)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _money(payload: dict, key: str) -> Decimal:
    return Decimal(str(payload.get(key) or "0"))


def _summarize(rows: list[ImportRow], operations: int | None = None) -> dict:
    counts = {"OK": 0, "ERROR": 0, "DUPLICATE": 0, "SKIPPED": 0, "CREATED": 0}
    dates: list[str] = []
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
        if row.status in ("OK", "CREATED") and row.payload.get("date"):
            dates.append(row.payload["date"])
    return {
        "rows": len(rows),
        "ok": counts["OK"],
        "errors": counts["ERROR"],
        "duplicates": counts["DUPLICATE"],
        "skipped": counts["SKIPPED"],
        "created": counts["CREATED"],
        "operations": operations if operations is not None else counts["OK"],
        # Rango de fechas de lo que entra: la UI enlaza a Ingresos / Por cobrar filtrados.
        "from": min(dates) if dates else None,
        "to": max(dates) if dates else None,
    }


def get_batch(db: Session, org_id: str, batch_id: str) -> ImportBatch:
    batch = (
        db.query(ImportBatch).filter(ImportBatch.id == batch_id, ImportBatch.organization_id == org_id).first()
    )
    if batch is None:
        raise ImportNotFoundError("Esa importación no existe.")
    return batch


def batch_rows(db: Session, org_id: str, batch_id: str):
    """Query de las filas del lote, en orden del archivo; el router pagina."""
    return (
        db.query(ImportRow)
        .filter(ImportRow.batch_id == batch_id, ImportRow.organization_id == org_id)
        .order_by(ImportRow.row_number.asc())
    )


def _cash_by_unit(db: Session, org_id: str) -> dict[str, FinancialAccount]:
    """La caja de cada unidad: la primera cuenta CASH activa por nombre."""
    accounts = (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.organization_id == org_id,
            FinancialAccount.type == "CASH",
            FinancialAccount.active.is_(True),
            FinancialAccount.deleted_at.is_(None),
            FinancialAccount.business_unit_id.isnot(None),
        )
        .order_by(FinancialAccount.name)
        .all()
    )
    result: dict[str, FinancialAccount] = {}
    for account in accounts:
        result.setdefault(account.business_unit_id, account)
    return result


def _money_account(db: Session, org_id: str, account_id: str | None) -> FinancialAccount | None:
    if not account_id:
        return None
    return (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.id == account_id,
            FinancialAccount.organization_id == org_id,
            FinancialAccount.type.in_(MONEY_ACCOUNT_TYPES),
            FinancialAccount.active.is_(True),
            FinancialAccount.deleted_at.is_(None),
        )
        .first()
    )


def _category_by_name(db: Session, org_id: str, name: str, kind: str) -> Category | None:
    wanted = normalize_alias(name)
    for category in (
        db.query(Category)
        .filter(Category.organization_id == org_id, Category.kind == kind, Category.active.is_(True))
        .all()
    ):
        if normalize_alias(category.name) == wanted:
            return category
    return None


def _customer(db: Session, org_id: str, customer_id: str | None) -> Customer | None:
    if not customer_id:
        return None
    return (
        db.query(Customer)
        .filter(Customer.id == customer_id, Customer.organization_id == org_id, Customer.deleted_at.is_(None))
        .first()
    )


# --- Ajustes por empresa ------------------------------------------------------


def get_import_settings(db: Session, org_id: str) -> dict:
    organization = db.get(Organization, org_id)
    settings = dict(organization.import_settings or {})
    toronja = dict(settings.get("toronja") or {})
    if not toronja.get("income_tax_treatment"):
        toronja["income_tax_treatment"] = DEFAULT_TORONJA_TAX_TREATMENT
    settings["toronja"] = toronja
    return settings


def update_import_settings(db: Session, org_id: str, toronja: dict | None, user_id: str | None = None) -> dict:
    """Valida que cada id sea de la empresa y del tipo correcto antes de guardarlo."""
    organization = db.get(Organization, org_id)
    settings = dict(organization.import_settings or {})
    previous_treatment = (settings.get("toronja") or {}).get("income_tax_treatment") or DEFAULT_TORONJA_TAX_TREATMENT
    if toronja is not None:
        current = dict(settings.get("toronja") or {})
        for key in ("bank_account_id", "processor_account_id"):
            if key in toronja:
                value = toronja[key]
                if value and _money_account(db, org_id, value) is None:
                    raise ValueError("Esa cuenta de dinero no existe o no sirve para recibir cobros.")
                current[key] = value or None
        if "receivable_customer_id" in toronja:
            value = toronja["receivable_customer_id"]
            if value and _customer(db, org_id, value) is None:
                raise ValueError("Ese cliente no existe.")
            current["receivable_customer_id"] = value or None
        if "income_category_id" in toronja:
            value = toronja["income_category_id"]
            if value and _category(db, org_id, value, "INCOME") is None:
                raise ValueError("Esa categoría de ingreso no existe.")
            current["income_category_id"] = value or None
        if "income_tax_treatment" in toronja:
            # Las ventas de Toronja se registran a tasa 0: el tratamiento tiene que cuadrar con eso.
            value = toronja["income_tax_treatment"] or DEFAULT_TORONJA_TAX_TREATMENT
            current["income_tax_treatment"] = resolve_treatment(Decimal("0"), value)
        settings["toronja"] = current
        # El tratamiento de IVA es una decisión fiscal: queda en la bitácora.
        record_change(
            db,
            org_id,
            organization,
            "UPDATE",
            user_id,
            before={"income_tax_treatment": previous_treatment},
            after={"income_tax_treatment": current.get("income_tax_treatment") or DEFAULT_TORONJA_TAX_TREATMENT},
            entity_type="import_settings",
            entity_id=org_id,
        )
    organization.import_settings = settings
    db.commit()
    db.refresh(organization)
    return get_import_settings(db, org_id)


def _resolved_toronja_settings(db: Session, org_id: str) -> dict:
    """Ids efectivos para Toronja (con los defaults sembrados) o None por cada uno."""
    raw = get_import_settings(db, org_id).get("toronja") or {}
    bank = _money_account(db, org_id, raw.get("bank_account_id"))
    processor = _money_account(db, org_id, raw.get("processor_account_id"))
    category = _category(db, org_id, raw.get("income_category_id"), "INCOME") or _category_by_name(
        db, org_id, DEFAULT_INCOME_CATEGORY, "INCOME"
    )
    customer = _customer(db, org_id, raw.get("receivable_customer_id"))
    return {
        "bank_account_id": bank.id if bank else None,
        "processor_account_id": processor.id if processor else None,
        "income_category_id": category.id if category else None,
        "receivable_customer_id": customer.id if customer else None,
        "income_tax_treatment": raw.get("income_tax_treatment") or DEFAULT_TORONJA_TAX_TREATMENT,
    }


# --- Subir ---------------------------------------------------------------------


def create_batch(
    db: Session,
    org_id: str,
    kind: str,
    filename: str,
    content: bytes,
    sheet: str | None,
    created_by: str,
) -> ImportBatch:
    spec = get_kind(kind)
    if not content:
        raise ValueError("El archivo está vacío.")
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("El archivo pesa más de 20 MB.")

    batch = ImportBatch(
        organization_id=org_id,
        kind=kind,
        filename=(filename or "archivo")[:255],
        status="PREVIEW",
        mapping={},
        options={},
        summary={},
        created_by=created_by,
    )
    db.add(batch)
    db.flush()

    if not spec.mappable:
        rows, operations = spec.parse(db, org_id, batch, content)
    else:
        try:
            table = read_table(content, filename, sheet)
        except TabularFormatError as exc:
            raise ValueError(str(exc)) from exc
        if len(table.rows) > MAX_ROWS:
            raise ValueError("El archivo tiene más de 50,000 filas.")
        batch.options = {"columns": table.columns, "sheets": table.sheets, "sheet": table.sheet, "defaults": {}}
        rows = []
        for raw in table.rows:
            row_number = raw.pop("_row_number")
            rows.append(
                ImportRow(
                    organization_id=org_id,
                    batch_id=batch.id,
                    kind=kind,
                    row_number=row_number,
                    payload={"raw": {k: _jsonable(v) for k, v in raw.items()}},
                    status="SKIPPED",
                    message="Sin mapeo de columnas.",
                )
            )
        operations = 0

    db.add_all(rows)
    batch.summary = _summarize(rows, operations)
    db.commit()
    db.refresh(batch)
    return batch


# --- Toronja: clasificación ---------------------------------------------------


def _classify_toronja(db: Session, org_id: str, batch: ImportBatch, parsed: list[dict]) -> list[ImportRow]:
    settings = _resolved_toronja_settings(db, org_id)
    units = _unit_index(db, org_id)
    cash_by_unit = _cash_by_unit(db, org_id)
    created = _created_external_ids(db, org_id, "TORONJA")
    periods = _PeriodCheck(db, org_id)
    seen: set[str] = set()
    rows: list[ImportRow] = []

    for item in parsed:
        payload = {
            "folio": item.get("folio"),
            "date": _jsonable(item.get("date")),
            "vendor": item.get("vendor"),
            "cash": _jsonable(item.get("cash")),
            "debit_card": _jsonable(item.get("debit_card")),
            "credit_card": _jsonable(item.get("credit_card")),
            "transfer": _jsonable(item.get("transfer")),
            "credit": _jsonable(item.get("credit")),
            "discount": _jsonable(item.get("discount")),
            "debt": _jsonable(item.get("debt")),
            "gran_total": _jsonable(item.get("gran_total")),
            "total": _jsonable(item.get("total")),
            "cancelled": item.get("cancelled") or "",
            "cancelled_by": item.get("cancelled_by") or "",
            "edited": item.get("edited") or "",
        }
        row = ImportRow(
            organization_id=org_id,
            batch_id=batch.id,
            kind="TORONJA",
            row_number=item.get("row_number", 0),
            external_id=(item.get("folio") or None),
            payload=payload,
        )
        rows.append(row)
        status, message = _classify_toronja_row(item, payload, settings, units, cash_by_unit, created, seen, periods)
        row.status, row.message = status, message
    return rows


def _classify_toronja_row(item, payload, settings, units, cash_by_unit, created, seen, periods) -> tuple[str, str | None]:
    if item.get("error"):
        return "ERROR", f"No se pudo leer la fila: {item['error']}"
    folio = item.get("folio") or ""
    if not folio:
        return "ERROR", "Fila sin folio."
    if item.get("cancelled"):
        return "SKIPPED", "Ticket cancelado."
    vendor = item.get("vendor") or ""
    if normalize_alias(vendor) == TORONJA_SUPPORT_VENDOR:
        return "SKIPPED", "Soporte técnico del sistema."

    cash = item.get("cash") or Decimal("0")
    card = (item.get("debit_card") or Decimal("0")) + (item.get("credit_card") or Decimal("0"))
    transfer = item.get("transfer") or Decimal("0")
    owed = (item.get("credit") or Decimal("0")) + (item.get("debt") or Decimal("0"))
    gran_total = item.get("gran_total") or Decimal("0")
    if gran_total == 0 and owed == 0 and cash + card + transfer == 0:
        return "SKIPPED", "Ticket en cero."
    if folio in seen:
        return "DUPLICATE", "Folio repetido en el archivo."
    seen.add(folio)
    if folio in created:
        return "DUPLICATE", "Este folio ya se importó antes."

    unit = units.get(normalize_alias(vendor))
    if unit is None:
        return "ERROR", f"Vendedor sin unidad: {vendor}. Agrégalo como alias en Configuración."
    payload["unit_id"] = unit.id
    payload["unit_name"] = unit.name
    payload["unit_code"] = unit.code

    closed = periods.date_message(item["date"])
    if closed:
        return "ERROR", closed

    if settings["income_category_id"] is None:
        return "ERROR", "No hay una categoría de ingreso para las ventas. Elígela en Configuración → Importación."
    payload["category_id"] = settings["income_category_id"]

    if cash > 0:
        account = cash_by_unit.get(unit.id)
        if account is None:
            return "ERROR", f"La unidad {unit.name} no tiene caja."
        payload["cash_account_id"] = account.id
    if card > 0:
        if settings["processor_account_id"] is None:
            return "ERROR", "Configura la cuenta del procesador de tarjetas en Configuración → Importación."
        payload["processor_account_id"] = settings["processor_account_id"]
    if transfer > 0:
        if settings["bank_account_id"] is None:
            return "ERROR", "Configura la cuenta de banco para transferencias en Configuración → Importación."
        payload["bank_account_id"] = settings["bank_account_id"]
    payload["card"] = str(_two(card))
    payload["owed"] = str(_two(owed))
    return "OK", None


def _toronja_groups(rows: list[ImportRow]) -> tuple[dict, dict]:
    """Ingresos por (unidad, fecha, forma) y adeudos por (unidad, fecha), a partir de filas OK."""
    incomes: dict[tuple, dict] = {}
    receivables: dict[tuple, dict] = {}
    for row in rows:
        payload = row.payload
        for amount_key, account_key, method, label in TORONJA_FORMS:
            amount = _money(payload, amount_key)
            if amount <= 0:
                continue
            key = (payload["unit_id"], payload["date"], method)
            group = incomes.setdefault(
                key,
                {
                    "unit_id": payload["unit_id"],
                    "unit_name": payload["unit_name"],
                    "unit_code": payload.get("unit_code") or payload["unit_name"],
                    "date": payload["date"],
                    "method": method,
                    "label": label,
                    "account_id": payload[account_key],
                    "category_id": payload["category_id"],
                    "amount": Decimal("0"),
                    "rows": [],
                },
            )
            group["amount"] += amount
            group["rows"].append(row)
        owed = _money(payload, "owed")
        if owed > 0:
            key = (payload["unit_id"], payload["date"])
            group = receivables.setdefault(
                key,
                {
                    "unit_id": payload["unit_id"],
                    "unit_name": payload["unit_name"],
                    "date": payload["date"],
                    "category_id": payload["category_id"],
                    "amount": Decimal("0"),
                    "rows": [],
                },
            )
            group["amount"] += owed
            group["rows"].append(row)
    return incomes, receivables


def _count_toronja_operations(rows: list[ImportRow]) -> int:
    incomes, receivables = _toronja_groups([row for row in rows if row.status == "OK"])
    return len(incomes) + len(receivables)


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _ensure_toronja_customer(db: Session, org_id: str, customer_id: str | None) -> str:
    customer = _customer(db, org_id, customer_id)
    if customer is None:
        customer = (
            db.query(Customer)
            .filter(
                Customer.organization_id == org_id,
                Customer.name == TORONJA_CUSTOMER_NAME,
                Customer.deleted_at.is_(None),
            )
            .first()
        )
    if customer is None:
        customer = Customer(
            organization_id=org_id,
            name=TORONJA_CUSTOMER_NAME,
            notes="Adeudos de pacientes importados del reporte de ventas de Toronja.",
        )
        db.add(customer)
        db.flush()
    return customer.id


def _confirm_toronja(db: Session, org_id: str, batch: ImportBatch, rows: list[ImportRow], user_id: str) -> int:
    ok_rows = [row for row in rows if row.status == "OK"]
    incomes, receivables = _toronja_groups(ok_rows)
    results: dict[str, list[dict]] = {row.id: [] for row in ok_rows}
    created = 0
    settings = _resolved_toronja_settings(db, org_id)
    # Lo decide contabilidad en Configuración → Importación; sólo aplica a lo que se importa de aquí en adelante.
    tax_treatment = resolve_treatment(Decimal("0"), settings["income_tax_treatment"])

    for group in incomes.values():
        when = date_type.fromisoformat(group["date"])
        n = len(group["rows"])
        payload = IncomeCreate(
            date=when,
            description=f"Ventas Toronja · {group['unit_name']} · {group['label']} · {_plural(n, 'ticket', 'tickets')}",
            amount=_two(group["amount"]),
            tax_rate=Decimal("0"),
            tax_treatment=tax_treatment,
            category_id=group["category_id"],
            business_unit_id=group["unit_id"],
            financial_account_id=group["account_id"],
            payment_method=group["method"],
            reference=f"toronja:{group['date']}:{group['unit_code']}:{group['label']}"[:100],
            status="PAID",
        )
        income = build_income(db, org_id, payload, created_by=user_id)
        income.paid_at = datetime.combine(when, time.min, tzinfo=timezone.utc)
        created += 1
        for row in group["rows"]:
            results[row.id].append({"type": "income", "id": income.id})

    customer_id = None
    if receivables:
        customer_id = _ensure_toronja_customer(db, org_id, settings["receivable_customer_id"])
    for group in receivables.values():
        when = date_type.fromisoformat(group["date"])
        n = len(group["rows"])
        payload = ReceivableCreate(
            customer_id=customer_id,
            description=f"Adeudos Toronja · {group['unit_name']} · {group['date']} · {_plural(n, 'folio', 'folios')}",
            amount=_two(group["amount"]),
            tax_rate=Decimal("0"),
            date=when,
            due_date=when + timedelta(days=RECEIVABLE_DAYS),
            category_id=group["category_id"],
            business_unit_id=group["unit_id"],
        )
        receivable = build_receivable(db, org_id, payload, created_by=user_id)
        created += 1
        for row in group["rows"]:
            results[row.id].append({"type": "receivable", "id": receivable.id})

    for row in ok_rows:
        made = results[row.id]
        if not made:
            row.status, row.message = "SKIPPED", "Sin montos que registrar."
            continue
        row.status = "CREATED"
        row.message = None
        row.result_type, row.result_id = made[0]["type"], made[0]["id"]
        row.payload = {**row.payload, "results": made}
    return created


# --- Genérico: mapeo y clasificación -------------------------------------------


def apply_mapping(db: Session, org_id: str, batch: ImportBatch, mapping: dict, defaults: dict) -> ImportBatch:
    spec = get_kind(batch.kind)
    if not spec.mappable:
        raise ValueError("El reporte de Toronja no necesita mapeo de columnas.")
    if batch.status != "PREVIEW":
        raise ValueError("Esta importación ya se cerró.")
    columns = set(batch.options.get("columns") or [])

    clean_mapping = {k: v for k, v in mapping.items() if v}
    spec.check_mapping(clean_mapping)
    missing_cols = [v for v in clean_mapping.values() if v not in columns]
    if missing_cols:
        raise ValueError(f"El archivo no tiene la columna {missing_cols[0]}.")

    clean_defaults = {k: v for k, v in defaults.items() if v}
    unknown = [k for k in clean_defaults if k not in DEFAULT_FIELDS]
    if unknown:
        raise ValueError(f"Valor por defecto desconocido: {', '.join(unknown)}.")
    resolved_defaults = spec.resolve_defaults(db, org_id, clean_defaults)

    rows = batch_rows(db, org_id, batch.id).all()
    ctx = spec.prepare(db, org_id, clean_mapping, resolved_defaults)
    for row in rows:
        raw = dict(row.payload.get("raw") or {})
        payload = {"raw": raw}
        row.result_type = row.result_id = None
        row.status, row.message = spec.classify(ctx, raw, payload)
        row.external_id = payload.get("external_id")
        row.payload = payload

    batch.mapping = clean_mapping
    batch.options = {**batch.options, "defaults": clean_defaults}
    batch.summary = _summarize(rows)
    db.commit()
    db.refresh(batch)
    return batch


# --- Confirmar / descartar ----------------------------------------------------


def confirm_batch(db: Session, org_id: str, batch: ImportBatch, user_id: str) -> ImportBatch:
    """Crea las operaciones de las filas OK: todas o ninguna."""
    if batch.status == "CONFIRMED":
        raise ValueError("Esta importación ya se hizo.")
    if batch.status == "DISCARDED":
        raise ValueError("Esta importación se descartó; vuelve a subir el archivo.")

    rows = batch_rows(db, org_id, batch.id).all()
    # Alguien pudo confirmar otro lote con los mismos folios entre la vista previa y ahora.
    already = _created_external_ids(db, org_id, batch.kind)
    for row in rows:
        if row.status == "OK" and row.external_id and row.external_id in already:
            row.status, row.message = "DUPLICATE", "Este folio ya se importó antes."

    try:
        # Cada operación creada queda en el historial con origen "importación".
        with change_source("import"):
            created = get_kind(batch.kind).confirm(db, org_id, batch, rows, user_id)
        batch.status = "CONFIRMED"
        batch.confirmed_at = datetime.now(timezone.utc)
        batch.summary = {**_summarize(rows, created), "created": created}
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise ValueError(f"No se importó nada: {exc}") from exc
    except Exception as exc:  # noqa: BLE001 - todo o nada; el detalle va al log
        db.rollback()
        raise ValueError("No se importó nada: ocurrió un error inesperado al crear las operaciones.") from exc
    db.refresh(batch)
    return batch


def discard_batch(db: Session, org_id: str, batch: ImportBatch) -> ImportBatch:
    if batch.status == "CONFIRMED":
        raise ValueError("Esta importación ya se hizo; cancela sus operaciones una por una si hace falta.")
    batch.status = "DISCARDED"
    db.commit()
    db.refresh(batch)
    return batch
