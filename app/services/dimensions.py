"""Unidad de negocio y entidad fiscal: validación, herencia y etiquetado.

Las dos dimensiones son etiquetas del libro, no cuentas: aquí se valida que
pertenezcan a la empresa, se hereda la unidad desde la cuenta de dinero y se
copian a la póliza. Las reglas contables (`rules.py`) no se enteran.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import and_, exists, false, or_, select
from sqlalchemy.orm import Session

from app.models.accounting import JournalEntry
from app.models.business_unit import BusinessUnit
from app.models.financial_account import FinancialAccount
from app.models.fiscal_entity import FiscalEntity
from app.models.income import Income
from app.models.project import Project
from app.models.receivable import Receivable
from app.models.transaction import FinancialTransaction


class DimensionNotFoundError(LookupError):
    """Unidad o entidad que no existe en esta empresa. Responde 404, como
    cualquier recurso ajeno: no se distingue "no existe" de "es de otro"."""


def normalize_alias(text: str) -> str:
    """Sin acentos, mayúsculas, espacios colapsados: 'vnsa   Móvil' == 'VNSA MOVIL'."""
    stripped = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in stripped if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().upper()


def derive_code(name: str) -> str:
    """Código por defecto: el nombre sin acentos ni espacios, en mayúsculas, 12 caracteres."""
    return re.sub(r"[^A-Z0-9]", "", normalize_alias(name))[:12] or "UNIDAD"


def get_business_unit(db: Session, organization_id: str, business_unit_id: str) -> BusinessUnit:
    unit = (
        db.query(BusinessUnit)
        .filter(BusinessUnit.id == business_unit_id, BusinessUnit.organization_id == organization_id)
        .first()
    )
    if unit is None:
        raise DimensionNotFoundError("La unidad de negocio no existe.")
    return unit


def get_fiscal_entity(db: Session, organization_id: str, fiscal_entity_id: str) -> FiscalEntity:
    entity = (
        db.query(FiscalEntity)
        .filter(FiscalEntity.id == fiscal_entity_id, FiscalEntity.organization_id == organization_id)
        .first()
    )
    if entity is None:
        raise DimensionNotFoundError("El contribuyente no existe.")
    return entity


def validate_dimensions(
    db: Session,
    organization_id: str,
    business_unit_id: str | None,
    fiscal_entity_id: str | None,
) -> None:
    """Para operaciones nuevas: la unidad y la entidad deben ser de la empresa y estar activas."""
    if business_unit_id:
        unit = get_business_unit(db, organization_id, business_unit_id)
        if not unit.active:
            raise ValueError(f"La unidad {unit.name} está inactiva: no acepta operaciones nuevas.")
    if fiscal_entity_id:
        entity = get_fiscal_entity(db, organization_id, fiscal_entity_id)
        if not entity.active:
            raise ValueError(f"El contribuyente {entity.name} está inactivo: no acepta operaciones nuevas.")


DIMENSION_FIELDS = ("business_unit_id", "fiscal_entity_id")


def dimension_changes(operation, changes: dict) -> list[str]:
    """Las dimensiones que una edición cambia de verdad (vacío o nulo las quita)."""
    return [
        field
        for field in DIMENSION_FIELDS
        if field in changes and (changes[field] or None) != getattr(operation, field)
    ]


def apply_dimension_changes(db: Session, organization_id: str, operation, changes: dict) -> list[str]:
    """Punto 2 de La Fe: cambia sucursal y contribuyente de una operación ya
    guardada. Valida sólo el valor nuevo: reenviar el que ya tiene no exige que
    siga activo. No toca pólizas; si la operación ya tiene una, el caller la
    revierte y la reemite con las dimensiones nuevas."""
    changed = dimension_changes(operation, changes)
    validate_dimensions(
        db,
        organization_id,
        changes["business_unit_id"] if "business_unit_id" in changed else None,
        changes["fiscal_entity_id"] if "fiscal_entity_id" in changed else None,
    )
    for field in changed:
        setattr(operation, field, changes[field] or None)
    return changed


def inherit_business_unit(
    db: Session,
    organization_id: str,
    business_unit_id: str | None,
    financial_account_id: str | None,
) -> str | None:
    """La unidad de la operación; si no trae, la de la cuenta de dinero.

    Un gasto de Morelos pagado desde la caja central sigue siendo de Morelos:
    gana la de la operación. Nada se infiere para la entidad fiscal.
    """
    if business_unit_id or not financial_account_id:
        return business_unit_id
    account_unit = (
        db.query(FinancialAccount.business_unit_id)
        .filter(FinancialAccount.id == financial_account_id, FinancialAccount.organization_id == organization_id)
        .scalar()
    )
    return account_unit


def tag_entry(entry: JournalEntry, business_unit_id: str | None, fiscal_entity_id: str | None) -> JournalEntry:
    """Copia las dos dimensiones a una póliza ya asentada. No toca sus líneas."""
    entry.business_unit_id = business_unit_id
    entry.fiscal_entity_id = fiscal_entity_id
    return entry


def entry_filters(business_unit_id: str | None, fiscal_entity_id: str | None) -> list:
    """Condiciones sobre `JournalEntry` para balanza, reportes y diario. Sin
    filtros devuelve lista vacía: el resultado es idéntico al de siempre."""
    conditions = []
    if business_unit_id:
        conditions.append(JournalEntry.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        conditions.append(JournalEntry.fiscal_entity_id == fiscal_entity_id)
    return conditions


def movement_entry_match():
    """Une un movimiento con las pólizas de su operación: mismo `source_id`
    (los reversos lo conservan) o, en un traspaso, el grupo del traspaso."""
    return or_(
        JournalEntry.source_id == FinancialTransaction.source_id,
        JournalEntry.source_id == FinancialTransaction.transfer_group_id,
    )


def transaction_filters(business_unit_id: str | None, fiscal_entity_id: str | None) -> list:
    """Condiciones sobre `FinancialTransaction` para movimientos, flujo y tablero.

    La unidad vive en el movimiento. La entidad no: se resuelve por la póliza
    de la operación que lo originó (un movimiento no declara impuestos, su
    operación sí).
    """
    conditions = []
    if business_unit_id:
        conditions.append(FinancialTransaction.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        conditions.append(
            exists().where(
                JournalEntry.organization_id == FinancialTransaction.organization_id,
                JournalEntry.fiscal_entity_id == fiscal_entity_id,
                movement_entry_match(),
            )
        )
    return conditions


# R3-12 · Proyectos fuera de los ingresos. Un proyecto marcado con
# `exclude_from_revenue` (o pedido en `exclude_project_ids`) no cuenta como
# venta en el estado de resultados, Inicio ni la serie de ventas. El libro no
# cambia: la balanza sigue mostrando todo, y los reportes dicen cuánto
# quitaron («Excluido: $X») para que cuadren contra ella.
REVENUE_OPERATIONS = (("income", Income), ("receivable", Receivable))


def excluded_project_ids(
    db: Session,
    organization_id: str,
    extra: list[str] | None = None,
    include_flagged: bool = True,
) -> list[str]:
    """Proyectos a quitar de los ingresos: los marcados (salvo que se pida verlo
    todo) más los que el usuario pida. Sólo de esta empresa: un id ajeno no
    filtra nada."""
    query = db.query(Project.id).filter(Project.organization_id == organization_id)
    conditions = []
    if include_flagged:
        conditions.append(Project.exclude_from_revenue.is_(True))
    if extra:
        conditions.append(Project.id.in_(extra))
    if not conditions:
        return []
    return sorted({project_id for (project_id,) in query.filter(or_(*conditions)).all()})


def project_entry_match(project_ids: list[str], flagged_incomes: bool = False):
    """Condición sobre `JournalEntry`: la póliza viene de un ingreso o una
    cuenta por cobrar de esos proyectos, o (con `flagged_incomes`) de un ingreso
    marcado fuera de ventas (L4-12). Los reversos conservan `source_type` y
    `source_id`, así que una cancelación sale junto con su original."""
    conditions = []
    if flagged_incomes:
        conditions.append(
            and_(
                JournalEntry.source_type == "income",
                exists(
                    select(Income.id).where(
                        Income.id == JournalEntry.source_id,
                        Income.organization_id == JournalEntry.organization_id,
                        Income.exclude_from_revenue.is_(True),
                    )
                ),
            )
        )
    if not project_ids:
        return or_(*conditions) if conditions else false()
    return or_(
        *conditions,
        *(
            and_(
                JournalEntry.source_type == source_type,
                exists(
                    select(model.id).where(
                        model.id == JournalEntry.source_id,
                        model.organization_id == JournalEntry.organization_id,
                        model.project_id.in_(project_ids),
                    )
                ),
            )
            for source_type, model in REVENUE_OPERATIONS
        )
    )


def project_transaction_match(project_ids: list[str], flagged_incomes: bool = False):
    """Lo mismo sobre `FinancialTransaction`: el movimiento cobra un ingreso o
    una cuenta por cobrar de esos proyectos, o un ingreso marcado fuera de ventas."""
    conditions = []
    if flagged_incomes:
        conditions.append(
            and_(
                FinancialTransaction.source_type == "income",
                exists(
                    select(Income.id).where(
                        Income.id == FinancialTransaction.source_id,
                        Income.organization_id == FinancialTransaction.organization_id,
                        Income.exclude_from_revenue.is_(True),
                    )
                ),
            )
        )
    if not project_ids:
        return or_(*conditions) if conditions else false()
    return or_(
        *conditions,
        *(
            and_(
                FinancialTransaction.source_type == source_type,
                exists(
                    select(model.id).where(
                        model.id == FinancialTransaction.source_id,
                        model.organization_id == FinancialTransaction.organization_id,
                        model.project_id.in_(project_ids),
                    )
                ),
            )
            for source_type, model in REVENUE_OPERATIONS
        )
    )
