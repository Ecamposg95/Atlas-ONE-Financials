"""Alta y edición de categorías (HU-15.a).

Una categoría es el nombre de empresario de una cuenta contable: "Renta" se
registra en 5300. Reglas que protegen lo ya registrado:

- La cuenta contable sólo se elige mientras la categoría no tiene operaciones.
  Las pólizas guardan la cuenta, no la categoría, así que cambiarla no
  reescribiría nada; pero una reclasificación posterior (corregir la categoría
  de un gasto pagado) saca la base de la cuenta ACTUAL de la categoría, y si
  ésta ya no es la que recibió el asiento, descuadraría las dos cuentas.
- Desactivar no borra: la categoría sigue en el historial y en los filtros,
  pero ya no se ofrece al capturar.
- Las categorías que usan los módulos (comisiones de terminal, diferencias de
  caja) se buscan por nombre: no se renombran ni se desactivan.
- Subcategorías de un nivel (L3-5): una hija tiene el mismo tipo que su padre,
  un padre no tiene padre y una hija no tiene hijas. La hija hereda la cuenta
  del padre si no se elige otra. Agrupar no toca pólizas: moverla de padre no
  reescribe nada. Un padre con hijas activas no se desactiva, y una hija no se
  reactiva con el padre desactivado.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy.orm import Session

from app.models.accounting import Account
from app.models.category import Category
from app.models.expense import Expense
from app.models.income import Income
from app.models.organization import Organization
from app.models.payable import Payable
from app.models.receivable import Receivable
from app.models.recurring import RecurringRule
from app.services.accounting.coa import (
    CODE_DEPRECIATION_EXPENSE,
    CODE_OPERATING_EXPENSES,
    CODE_SALES,
)
from app.services.change_log import record_change, snapshot
from app.services.categories import MODULE_CATEGORIES

# Tipo de cuenta que corresponde a cada clase de categoría.
ACCOUNT_TYPE_FOR_KIND = {"INCOME": "REVENUE", "EXPENSE": "EXPENSE"}
# Si no se elige cuenta, la genérica de su clase (las mismas que usa la siembra).
DEFAULT_ACCOUNT_FOR_KIND = {"INCOME": CODE_SALES, "EXPENSE": CODE_OPERATING_EXPENSES}
# La depreciación sólo llega a resultados desde activos fijos (invariante 13).
EXCLUDED_CODES = {CODE_DEPRECIATION_EXPENSE}

KIND_NOUN = {"INCOME": "ingreso", "EXPENSE": "gasto"}


class CategoryError(ValueError):
    """Regla de categorías violada; el mensaje es apto para el usuario."""


def normalize_name(name: str) -> str:
    """Para comparar: sin acentos, sin mayúsculas y con espacios simples."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", text).strip().casefold()


def clean_name(name: str) -> str:
    name = re.sub(r"\s+", " ", name or "").strip()
    if not 1 <= len(name) <= 100:
        raise CategoryError("La categoría necesita un nombre de hasta 100 caracteres.")
    return name


def is_module_category(category: Category) -> bool:
    return (category.kind, normalize_name(category.name)) in {
        (kind, normalize_name(name)) for kind, name in MODULE_CATEGORIES
    }


def valid_accounts(db: Session, org_id: str, kind: str) -> list[Account]:
    """Cuentas de detalle activas del tipo de la categoría (no las mayores)."""
    return (
        db.query(Account)
        .filter(
            Account.organization_id == org_id,
            Account.type == ACCOUNT_TYPE_FOR_KIND[kind],
            Account.active.is_(True),
            Account.parent_id.is_not(None),
            Account.code.not_in(EXCLUDED_CODES),
        )
        .order_by(Account.code)
        .all()
    )


def _resolve_account_code(db: Session, org_id: str, kind: str, account_code: str | None) -> str:
    code = (account_code or "").strip() or DEFAULT_ACCOUNT_FOR_KIND[kind]
    if code not in {account.code for account in valid_accounts(db, org_id, kind)}:
        noun = "ingresos" if kind == "INCOME" else "gastos"
        raise CategoryError(f"La cuenta {code} no es una cuenta de {noun} disponible para esta categoría.")
    return code


def _assert_unique(db: Session, org_id: str, kind: str, name: str, exclude_id: str | None = None) -> None:
    target = normalize_name(name)
    rows = db.query(Category.id, Category.name).filter(Category.organization_id == org_id, Category.kind == kind)
    for category_id, existing in rows:
        if category_id != exclude_id and normalize_name(existing) == target:
            raise CategoryError(f"Ya existe la categoría de {KIND_NOUN[kind]} «{existing}».")
    # Aún sin sembrar: un módulo la creará con ese nombre cuando la necesite.
    if (kind, target) in {(k, normalize_name(n)) for k, n in MODULE_CATEGORIES}:
        raise CategoryError(f"«{name}» la usa Atlas Financials para registros automáticos; elige otro nombre.")


def operations_count(db: Session, org_id: str, category_id: str) -> int:
    total = 0
    for model in (Expense, Income, Payable, Receivable):
        total += (
            db.query(model.id)
            .filter(model.organization_id == org_id, model.category_id == category_id)
            .count()
        )
    return total


def categories_in_use(db: Session, org_id: str) -> set[str]:
    """Ids de las categorías con al menos una operación (una consulta por tabla)."""
    used: set[str] = set()
    for model in (Expense, Income, Payable, Receivable):
        rows = db.query(model.category_id).filter(model.organization_id == org_id).distinct().all()
        used.update(category_id for (category_id,) in rows)
    return used


def _assert_can_deactivate(db: Session, org_id: str, category: Category) -> None:
    if is_module_category(category):
        raise CategoryError(
            f"«{category.name}» la usa Atlas Financials para registros automáticos; no se puede desactivar."
        )
    children = _active_children(db, org_id, category.id)
    if children:
        names = ", ".join(f"«{name}»" for name in children[:3])
        more = f" y {len(children) - 3} más" if len(children) > 3 else ""
        raise CategoryError(
            f"Tiene subcategorías activas ({names}{more}). Desactívalas o muévelas a otra categoría antes de "
            "desactivar ésta."
        )
    rules = (
        db.query(RecurringRule.description)
        .filter(
            RecurringRule.organization_id == org_id,
            RecurringRule.category_id == category.id,
            RecurringRule.status == "ACTIVE",
        )
        .all()
    )
    if rules:
        names = ", ".join(f"«{description}»" for (description,) in rules[:3])
        raise CategoryError(
            f"La usan operaciones recurrentes activas ({names}). Cámbiales la categoría o pausa esas "
            "recurrentes antes de desactivarla."
        )
    organization = db.get(Organization, org_id)
    toronja = (organization.import_settings or {}).get("toronja") or {}
    if toronja.get("income_category_id") == category.id:
        raise CategoryError(
            "Es la categoría de las ventas importadas de Toronja. Elige otra en Configuración → Importación "
            "antes de desactivarla."
        )


def _active_children(db: Session, org_id: str, category_id: str) -> list[str]:
    return [
        name
        for (name,) in db.query(Category.name)
        .filter(
            Category.organization_id == org_id,
            Category.parent_id == category_id,
            Category.active.is_(True),
        )
        .order_by(Category.name)
    ]


def _resolve_parent(db: Session, org_id: str, kind: str, parent_id: str, child: Category | None = None) -> Category:
    """El padre válido de una subcategoría: de la empresa, mismo tipo, de primer nivel y activo."""
    parent = db.query(Category).filter(Category.id == parent_id, Category.organization_id == org_id).first()
    if parent is None:
        raise CategoryError("La categoría padre no existe.")
    if child is not None and parent.id == child.id:
        raise CategoryError("Una categoría no puede ser subcategoría de sí misma.")
    if parent.kind != kind:
        raise CategoryError(
            f"«{parent.name}» es de {KIND_NOUN[parent.kind]}s: una subcategoría va bajo una categoría de su mismo tipo."
        )
    if parent.parent_id is not None:
        raise CategoryError(f"«{parent.name}» ya es subcategoría: las subcategorías son de un solo nivel.")
    if not parent.active:
        raise CategoryError(f"«{parent.name}» está desactivada: actívala antes de agregarle subcategorías.")
    if child is not None:
        has_children = (
            db.query(Category.id)
            .filter(Category.organization_id == org_id, Category.parent_id == child.id)
            .first()
            is not None
        )
        if has_children:
            raise CategoryError(
                f"«{child.name}» tiene subcategorías: no puede ser a su vez subcategoría. Las subcategorías son "
                "de un solo nivel."
            )
    return parent


def create_category(
    db: Session,
    org_id: str,
    user_id: str,
    *,
    name: str,
    kind: str,
    account_code: str | None,
    parent_id: str | None = None,
) -> Category:
    """Alta con bitácora. No hace commit."""
    name = clean_name(name)
    _assert_unique(db, org_id, kind, name)
    parent = _resolve_parent(db, org_id, kind, parent_id) if parent_id else None
    # La hija hereda la cuenta del padre salvo que se elija otra.
    if parent is not None and not (account_code or "").strip():
        account_code = parent.account_code
    code = _resolve_account_code(db, org_id, kind, account_code)
    category = Category(
        organization_id=org_id,
        name=name,
        kind=kind,
        account_code=code,
        system=False,
        active=True,
        parent_id=parent.id if parent else None,
    )
    db.add(category)
    db.flush()
    record_change(db, org_id, category, "CREATE", user_id, after=snapshot(category))
    return category


def update_category(db: Session, org_id: str, category: Category, user_id: str, changes: dict) -> Category:
    """Renombrar, cambiar la cuenta (sólo sin operaciones), moverla de padre o (des)activar. No hace commit."""
    before = snapshot(category)
    if "parent_id" in changes:
        parent_id = changes["parent_id"] or None
        if parent_id != category.parent_id:
            if parent_id is not None:
                _resolve_parent(db, org_id, category.kind, parent_id, child=category)
            category.parent_id = parent_id
    if "name" in changes and changes["name"] is not None:
        name = clean_name(changes["name"])
        if name != category.name:
            if is_module_category(category):
                raise CategoryError(
                    f"«{category.name}» la usa Atlas Financials para registros automáticos; no se puede renombrar."
                )
            _assert_unique(db, org_id, category.kind, name, exclude_id=category.id)
            category.name = name
    if "account_code" in changes and changes["account_code"] is not None:
        code = _resolve_account_code(db, org_id, category.kind, changes["account_code"])
        if code != category.account_code:
            if is_module_category(category):
                raise CategoryError(
                    f"«{category.name}» la usa Atlas Financials para registros automáticos; su cuenta no se cambia."
                )
            if operations_count(db, org_id, category.id):
                raise CategoryError(
                    "Esta categoría ya tiene operaciones: su cuenta contable no se cambia para no descuadrar lo "
                    "registrado. Crea una categoría nueva con la otra cuenta y desactiva ésta."
                )
            category.account_code = code
    if "active" in changes and changes["active"] is not None and changes["active"] != category.active:
        if not changes["active"]:
            _assert_can_deactivate(db, org_id, category)
        elif category.parent_id is not None:
            parent = db.get(Category, category.parent_id)
            if parent is not None and not parent.active:
                raise CategoryError(
                    f"Su categoría «{parent.name}» está desactivada: actívala primero o mueve esta subcategoría."
                )
        category.active = bool(changes["active"])
    record_change(db, org_id, category, "UPDATE", user_id, before=before, after=snapshot(category))
    return category
