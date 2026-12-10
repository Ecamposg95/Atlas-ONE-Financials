"""Lectura de la bitácora: filtros, nombres de usuario y referencias legibles.

Todo se resuelve en lote y SIEMPRE filtrado por organización: una referencia
a una categoría o cuenta de otra empresa nunca se traduce a su nombre.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy.orm import Session

from app.domains.history.schemas import FieldChange, HistoryEvent
from app.models.agent import AgentProposal
from app.models.business_unit import BusinessUnit
from app.models.category import Category
from app.models.change_log import ChangeLog
from app.models.contact import Customer, Vendor
from app.models.expense import Expense
from app.models.financial_account import FinancialAccount
from app.models.fiscal_entity import FiscalEntity
from app.models.fiscal_year import FiscalYearLock
from app.models.fixed_asset import FixedAsset
from app.models.income import Income
from app.models.loan import Loan
from app.models.payable import Payable
from app.models.period import PeriodLock
from app.models.project import Project
from app.models.receivable import Receivable
from app.models.transaction import FinancialTransaction
from app.models.user import User

# campo → (etiqueta, tipo, modelo referido)
FIELD_META: dict[str, tuple[str, str, type | None]] = {
    "amount": ("Monto", "money", None),
    "amount_paid": ("Pagado", "money", None),
    "opening_balance": ("Saldo inicial", "money", None),
    "opening_date": ("Fecha de corte", "date", None),
    "opening_status": ("Estado de la apertura", "status", None),
    "opening_note": ("Fuente", "text", None),
    "balancing_code": ("Cuenta de cuadre", "text", None),
    "credit_limit": ("Límite de crédito", "money", None),
    "date": ("Fecha", "date", None),
    "due_date": ("Vencimiento", "date", None),
    "payment_date": ("Fecha del pago", "date", None),
    "description": ("Concepto", "text", None),
    "name": ("Nombre", "text", None),
    "summary": ("Resumen", "text", None),
    "notes": ("Notas", "text", None),
    "reference": ("Referencia", "text", None),
    "institution": ("Institución", "text", None),
    "last_four": ("Últimos 4 dígitos", "text", None),
    "type": ("Tipo", "text", None),
    "kind": ("Tipo", "text", None),
    "account_code": ("Cuenta contable", "text", None),
    "payment_method": ("Forma de pago", "text", None),
    "cfdi_use": ("Uso de CFDI", "text", None),
    "cfdi_payment_form": ("Forma de pago (SAT)", "text", None),
    "cfdi_payment_method": ("Método de pago (SAT)", "text", None),
    "settlement_days": ("Días para liquidar", "text", None),
    "fee_rate": ("Comisión", "rate", None),
    "status": ("Estado", "status", None),
    "active": ("Activa", "bool", None),
    "exclude_from_revenue": ("Excluido de ventas", "bool", None),
    "category_id": ("Categoría", "ref", Category),
    "parent_id": ("Categoría padre", "ref", Category),
    "financial_account_id": ("Cuenta", "ref", FinancialAccount),
    "payment_account_id": ("Cuenta del pago", "ref", FinancialAccount),
    "settlement_account_id": ("Banco donde liquida", "ref", FinancialAccount),
    "vendor_id": ("Proveedor", "ref", Vendor),
    "customer_id": ("Cliente", "ref", Customer),
    "project_id": ("Proyecto", "ref", Project),
    "business_unit_id": ("Unidad", "ref", BusinessUnit),
    "fiscal_entity_id": ("Contribuyente", "ref", FiscalEntity),
    "from_account_id": ("Sale de", "ref", FinancialAccount),
    "to_account_id": ("Entra a", "ref", FinancialAccount),
    "attachment": ("Comprobante", "text", None),
    "tax_rate": ("Tasa de IVA", "rate", None),
    "tax_treatment": ("Tratamiento de IVA", "treatment", None),
    "income_tax_treatment": ("Tratamiento de IVA de lo importado", "treatment", None),
    "retention_isr": ("ISR retenido", "money", None),
    "retention_iva": ("IVA retenido", "money", None),
    "legal_name": ("Razón social", "text", None),
    "tax_id": ("RFC", "text", None),
    "email": ("Correo", "text", None),
    "phone": ("Teléfono", "text", None),
    "fiscal_regime": ("Régimen fiscal", "text", None),
    "fiscal_postal_code": ("C.P. fiscal", "text", None),
    "default_cfdi_use": ("Uso de CFDI habitual", "text", None),
    "person_type": ("Tipo de cliente", "text", None),
    "group_name": ("Grupo", "text", None),
    "role": ("Permiso", "role", None),
    "can_authorize": ("Puede autorizar", "bool", None),
    "approval_threshold": ("Monto que pide autorización", "money", None),
    "member_capture_limit": ("Límite de captura", "money", None),
    "due_soon_days": ("Días de anticipación para «por vencer»", "text", None),
    "due_days": ("Plazo de vencimiento (días)", "text", None),
    # Proyectos (R2·HU-19.a): el monto acordado es el presupuesto.
    "code": ("Clave", "text", None),
    "budget": ("Monto acordado", "money", None),
    "start_date": ("Inicio", "date", None),
    "end_date": ("Término", "date", None),
    "unassigned_operations": ("Operaciones que quedaron sin proyecto", "text", None),
    # Activos fijos y préstamos (R2·HU-17.a).
    "category": ("Categoría", "text", None),
    "acquisition_date": ("Fecha de compra", "date", None),
    "cost": ("Costo sin IVA", "money", None),
    "tax_amount": ("IVA", "money", None),
    "salvage_value": ("Valor de rescate", "money", None),
    "useful_life_months": ("Vida útil (meses)", "text", None),
    "lender": ("Acreedor", "text", None),
    "principal": ("Monto prestado", "money", None),
    "annual_rate": ("Tasa anual", "rate", None),
    "term_months": ("Plazo (meses)", "text", None),
    "payment_day": ("Día de pago", "text", None),
}

PERSON_TYPE_LABELS = {"INDIVIDUAL": "Particular", "COMPANY": "Empresa"}

MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)

# tipo de registro → (modelo, columna que lo nombra)
ENTITY_MODELS: dict[str, tuple[type, str]] = {
    "expense": (Expense, "description"),
    "income": (Income, "description"),
    "payable": (Payable, "description"),
    "receivable": (Receivable, "description"),
    "financial_account": (FinancialAccount, "name"),
    "category": (Category, "name"),
    "proposal": (AgentProposal, "summary"),
    "customer": (Customer, "name"),
    "vendor": (Vendor, "name"),
    "project": (Project, "name"),
    "fixed_asset": (FixedAsset, "name"),
    "loan": (Loan, "lender"),
}


def _special_labels(db: Session, org_id: str, entity_type: str, ids: set[str]) -> dict[str, str]:
    """Registros que no se nombran con una sola columna de su tabla."""
    if entity_type == "period":
        rows = db.query(PeriodLock.id, PeriodLock.year, PeriodLock.month).filter(
            PeriodLock.organization_id == org_id, PeriodLock.id.in_(ids)
        )
        return {row[0]: f"Mes de {MONTHS[row[2] - 1]} de {row[1]}" for row in rows}
    if entity_type == "fiscal_year":
        rows = db.query(FiscalYearLock.id, FiscalYearLock.year).filter(
            FiscalYearLock.organization_id == org_id, FiscalYearLock.id.in_(ids)
        )
        return {row[0]: f"Ejercicio {row[1]}" for row in rows}
    if entity_type == "member":
        # El id es el de la persona: su nombre sigue aunque ya no esté en el equipo.
        # Sólo se nombra a quien está o estuvo en ESTA empresa (hay bitácora suya aquí).
        return dict(db.query(User.id, User.name).filter(User.id.in_(ids)).all())
    if entity_type == "organization":
        return {entity_id: "Reglas de autorización" for entity_id in ids if entity_id == org_id}
    if entity_type == "import_settings":
        return {entity_id: "Importación de ventas de Toronja" for entity_id in ids if entity_id == org_id}
    if entity_type == "reminder_settings":
        return {entity_id: "Anticipación de vencimientos" for entity_id in ids if entity_id == org_id}
    if entity_type == "transfer":
        rows = (
            db.query(FinancialTransaction.transfer_group_id, FinancialTransaction.description)
            .filter(
                FinancialTransaction.organization_id == org_id,
                FinancialTransaction.transfer_group_id.in_(ids),
            )
            .all()
        )
        return {group_id: description for group_id, description in rows}
    return {}


def _dynamic_meta(field: str) -> tuple[str, str, type | None]:
    """Campos sin catálogo fijo: las cuentas de la apertura viajan como
    `line:<código> <nombre>` con su saldo."""
    if field.startswith("line:"):
        return field[len("line:"):], "money", None
    return field, "text", None


def _names(db: Session, org_id: str, model: type, ids: set[str], column: str = "name") -> dict[str, str]:
    if not ids:
        return {}
    rows = (
        db.query(model.id, getattr(model, column))
        .filter(model.organization_id == org_id, model.id.in_(ids))
        .all()
    )
    return {row[0]: row[1] for row in rows}


def _start_of(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def history_page(
    db: Session,
    org_id: str,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    user_id: str | None = None,
    action: str | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    query = db.query(ChangeLog).filter(ChangeLog.organization_id == org_id)
    if entity_type:
        query = query.filter(ChangeLog.entity_type == entity_type)
    if entity_id:
        query = query.filter(ChangeLog.entity_id == entity_id)
    if user_id:
        query = query.filter(ChangeLog.user_id == user_id)
    if action:
        query = query.filter(ChangeLog.action == action)
    if start:
        query = query.filter(ChangeLog.created_at >= _start_of(start))
    if end:
        query = query.filter(ChangeLog.created_at < _start_of(end + timedelta(days=1)))

    total = query.count()
    rows = (
        query.order_by(ChangeLog.created_at.desc(), ChangeLog.id.desc()).limit(limit).offset(offset).all()
    )
    return {
        "items": serialize_events(db, org_id, rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def serialize_events(db: Session, org_id: str, rows: list[ChangeLog]) -> list[HistoryEvent]:
    user_ids = {row.user_id for row in rows if row.user_id}
    users = dict(db.query(User.id, User.name).filter(User.id.in_(user_ids)).all()) if user_ids else {}

    # Referencias a resolver, agrupadas por modelo.
    wanted: dict[type, set[str]] = defaultdict(set)
    for row in rows:
        for field, change in (row.changes or {}).items():
            model = FIELD_META.get(field, (None, None, None))[2]
            if model is None:
                continue
            for value in (change.get("old"), change.get("new")):
                if value:
                    wanted[model].add(str(value))
    resolved = {model: _names(db, org_id, model, ids) for model, ids in wanted.items()}

    by_type: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        by_type[row.entity_type].add(row.entity_id)
    labels: dict[tuple[str, str], str] = {}
    for entity_type, ids in by_type.items():
        spec = ENTITY_MODELS.get(entity_type)
        found = (
            _names(db, org_id, spec[0], ids, spec[1])
            if spec is not None
            else _special_labels(db, org_id, entity_type, ids)
        )
        for entity_id, label in found.items():
            labels[(entity_type, entity_id)] = label

    events: list[HistoryEvent] = []
    for row in rows:
        changes: list[FieldChange] = []
        for field, change in (row.changes or {}).items():
            label, kind, model = FIELD_META.get(field) or _dynamic_meta(field)
            names = resolved.get(model, {}) if model else {}
            old, new = change.get("old"), change.get("new")
            if field == "person_type":
                # Valores fijos: se nombran aquí, como los ve el usuario.
                names = PERSON_TYPE_LABELS
            changes.append(
                FieldChange(
                    field=field,
                    label=label,
                    kind=kind,
                    old=old,
                    new=new,
                    old_display=names.get(str(old)) if names and old else None,
                    new_display=names.get(str(new)) if names and new else None,
                )
            )
        events.append(
            HistoryEvent(
                id=row.id,
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                entity_label=labels.get((row.entity_type, row.entity_id)),
                action=row.action,
                source=row.source,
                reason=row.reason,
                user_id=row.user_id,
                user_name=users.get(row.user_id) if row.user_id else None,
                created_at=row.created_at,
                changes=changes,
            )
        )
    return events
