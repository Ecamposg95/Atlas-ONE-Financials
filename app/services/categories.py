"""Categorías default por organización (task pack §13), mapeadas al catálogo contable."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.category import Category

# (name, kind, account_code)
DEFAULT_CATEGORIES = (
    ("Ventas", "INCOME", "4100"),
    ("Servicios", "INCOME", "4200"),
    ("Intereses", "INCOME", "4200"),
    ("Otros ingresos", "INCOME", "4100"),
    ("Nómina", "EXPENSE", "5200"),
    ("Renta", "EXPENSE", "5300"),
    ("Servicios", "EXPENSE", "5100"),
    ("Marketing", "EXPENSE", "5500"),
    ("Software", "EXPENSE", "5400"),
    ("Transporte", "EXPENSE", "5600"),
    ("Viáticos", "EXPENSE", "5600"),
    ("Inventario", "EXPENSE", "5100"),
    ("Honorarios", "EXPENSE", "5100"),
    ("Impuestos", "EXPENSE", "5700"),
    ("Equipo", "EXPENSE", "5100"),
    ("Otros", "EXPENSE", "5700"),
    ("Comisiones bancarias", "EXPENSE", "5910"),
)


# (kind, name) de las categorías que los módulos buscan por nombre con
# `ensure_system_category` (liquidaciones de terminal, cortes de caja). No se
# renombran ni se desactivan desde Configuración, y nadie más puede tomar el nombre.
MODULE_CATEGORIES = (
    ("EXPENSE", "Comisiones de terminal"),
    ("EXPENSE", "Diferencias de caja"),
    ("INCOME", "Diferencias de caja"),
)


def seed_default_categories(db: Session, organization_id: str) -> None:
    """Idempotente por (org, kind, name). No hace commit."""
    existing = {
        (kind, name)
        for kind, name in db.query(Category.kind, Category.name)
        .filter(Category.organization_id == organization_id)
        .all()
    }
    for name, kind, account_code in DEFAULT_CATEGORIES:
        if (kind, name) in existing:
            continue
        db.add(
            Category(
                organization_id=organization_id,
                name=name,
                kind=kind,
                account_code=account_code,
                system=True,
            )
        )
    db.flush()


def ensure_system_category(db: Session, organization_id: str, name: str, kind: str, account_code: str) -> Category:
    """Categoría que un módulo necesita ("Comisiones de terminal", "Diferencias
    de caja"): se siembra la primera vez que hace falta. No hace commit."""
    category = (
        db.query(Category)
        .filter(Category.organization_id == organization_id, Category.kind == kind, Category.name == name)
        .first()
    )
    if category is None:
        category = Category(organization_id=organization_id, name=name, kind=kind, account_code=account_code, system=True)
        db.add(category)
        db.flush()
    elif not category.active:
        # Si alguien la desactivó, el módulo la necesita de vuelta.
        category.active = True
    return category


def category_family_ids(db: Session, organization_id: str, category_id: str) -> list[str]:
    """La categoría y sus subcategorías (un nivel), de la misma empresa.

    Filtrar por un padre incluye a sus hijas (L3-5). Si el id no es de la
    empresa, sólo se devuelve él mismo: el filtro no encuentra nada, como antes.
    """
    children = [
        child_id
        for (child_id,) in db.query(Category.id).filter(
            Category.organization_id == organization_id, Category.parent_id == category_id
        )
    ]
    return [category_id, *children]
