"""Utilidades que comparten el flujo de importación y sus kinds.

Viven aparte de `service.py` para que los kinds (`app/domains/imports/kinds/`)
las usen sin importar el service, que a su vez importa el registro de kinds.
"""

from __future__ import annotations

import hashlib
from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models.business_unit import BusinessUnit
from app.models.category import Category
from app.models.financial_account import FinancialAccount
from app.models.import_batch import ImportRow
from app.models.organization import Organization
from app.services.accounting.engine import ClosedPeriodError, _assert_period_open
from app.services.dimensions import normalize_alias
from app.services.imports.values import clean_text
from app.services.operation_dates import company_today

PAYMENT_METHOD_ALIASES = {
    "EFECTIVO": "EFECTIVO",
    "CASH": "EFECTIVO",
    "TRANSFERENCIA": "TRANSFERENCIA",
    "SPEI": "TRANSFERENCIA",
    "TARJETA": "TARJETA",
    "TARJETA DEBITO": "TARJETA_DEBITO",
    "TARJETA DE DEBITO": "TARJETA_DEBITO",
    "DEBITO": "TARJETA_DEBITO",
    "TARJETA CREDITO": "TARJETA_CREDITO",
    "TARJETA DE CREDITO": "TARJETA_CREDITO",
    "CREDITO": "TARJETA_CREDITO",
    "DOMICILIACION": "DOMICILIACION",
    "CHEQUE": "CHEQUE",
    "PASARELA": "PASARELA",
}


def two(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"))


def hash_external_id(when: date_type, amount: Decimal, description: str) -> str:
    """Identidad de una operación sin folio: fecha | monto | concepto normalizado."""
    key = f"{when.isoformat()}|{two(amount)}|{normalize_alias(description)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:40]


def created_external_ids(db: Session, org_id: str, kind: str) -> set[str]:
    rows = (
        db.query(ImportRow.external_id)
        .filter(
            ImportRow.organization_id == org_id,
            ImportRow.kind == kind,
            ImportRow.status == "CREATED",
            ImportRow.external_id.isnot(None),
        )
        .all()
    )
    return {external_id for (external_id,) in rows}


class PeriodCheck:
    """Un mes cerrado se consulta una vez por lote, no una vez por fila."""

    def __init__(self, db: Session, org_id: str) -> None:
        self.db = db
        self.org_id = org_id
        self.cache: dict[tuple[int, int], str | None] = {}
        self.today = company_today(db, org_id)

    def date_message(self, when: date_type) -> str | None:
        """Lo importado ya se cobró o pagó: ni fecha futura ni mes cerrado."""
        if when > self.today:
            return f"Fecha futura ({when.strftime('%d/%m/%Y')}): lo cobrado o pagado ya ocurrió."
        return self.closed_message(when)

    def closed_message(self, when: date_type) -> str | None:
        key = (when.year, when.month)
        if key not in self.cache:
            try:
                _assert_period_open(self.db, self.org_id, when)
                self.cache[key] = None
            except ClosedPeriodError as exc:
                self.cache[key] = f"Mes cerrado: {exc}"
        return self.cache[key]


def unit_index(db: Session, org_id: str) -> dict[str, BusinessUnit]:
    """Nombre y alias normalizados → unidad activa."""
    index: dict[str, BusinessUnit] = {}
    units = (
        db.query(BusinessUnit)
        .filter(BusinessUnit.organization_id == org_id, BusinessUnit.active.is_(True))
        .order_by(BusinessUnit.sort_order, BusinessUnit.name)
        .all()
    )
    for unit in units:
        index.setdefault(normalize_alias(unit.name), unit)
        index.setdefault(normalize_alias(unit.code), unit)
        for alias in unit.aliases or []:
            index.setdefault(normalize_alias(alias), unit)
    return index


def category(db: Session, org_id: str, category_id: str | None, kind: str) -> Category | None:
    if not category_id:
        return None
    return (
        db.query(Category)
        .filter(
            Category.id == category_id,
            Category.organization_id == org_id,
            Category.kind == kind,
            Category.active.is_(True),
        )
        .first()
    )


def normalize_payment_method(value) -> str | None:
    text = normalize_alias(clean_text(value))
    if not text:
        return None
    return PAYMENT_METHOD_ALIASES.get(text, text[:20])


def opening_date(db: Session, org_id: str) -> date_type | None:
    """La fecha de corte de la empresa (None si aún no la fija)."""
    return db.query(Organization.opening_date).filter(Organization.id == org_id).scalar()


def money_account(db: Session, org_id: str, account_id: str | None, *, types: tuple[str, ...] | None = None):
    """Una cuenta de dinero activa de la empresa (opcionalmente de ciertos tipos)."""
    if not account_id:
        return None
    query = db.query(FinancialAccount).filter(
        FinancialAccount.id == account_id,
        FinancialAccount.organization_id == org_id,
        FinancialAccount.active.is_(True),
        FinancialAccount.deleted_at.is_(None),
    )
    if types:
        query = query.filter(FinancialAccount.type.in_(types))
    return query.first()


def account_index(db: Session, org_id: str, types: tuple[str, ...] | None = None) -> dict[str, FinancialAccount]:
    """Nombre normalizado → cuenta de dinero activa de la empresa."""
    query = db.query(FinancialAccount).filter(
        FinancialAccount.organization_id == org_id,
        FinancialAccount.active.is_(True),
        FinancialAccount.deleted_at.is_(None),
    )
    if types:
        query = query.filter(FinancialAccount.type.in_(types))
    return {normalize_alias(account.name): account for account in query.all()}
