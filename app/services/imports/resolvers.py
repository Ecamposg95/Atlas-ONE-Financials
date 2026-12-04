"""Resolvedores de nombres para el importador (R3-06).

Un archivo dice «VNSA» o «Laboratorio Vanessa S.A. de C.V.» y hay que saber
qué proveedor es. Cada resolvedor indexa, normalizados con `normalize_alias`
(sin acentos, mayúsculas, espacios colapsados), los nombres con que se conoce a
cada entidad de la empresa:

- proveedor: nombre, razón social, RFC y otros nombres (`aliases`);
- proyecto: nombre, clave y otros nombres (`aliases`);
- cliente: nombre y RFC.

Si un texto coincide con dos entidades distintas es **ambiguo** y la fila queda
en error: nunca se elige una al azar. Si no coincide con ninguna, el mensaje
sugiere darla de alta o agregar el texto como otro nombre de una existente.

Todo índice se arma filtrando por `organization_id`: un nombre de otra empresa
jamás resuelve.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from sqlalchemy.orm import Session

from app.models.contact import Customer, Vendor
from app.models.project import Project
from app.services.dimensions import normalize_alias


class ResolveError(ValueError):
    """El texto no identifica a una sola entidad; el mensaje va a la fila."""


@dataclass(frozen=True)
class Resolved:
    id: str
    name: str


@dataclass
class NameIndex:
    """Nombre normalizado → entidades que lo llevan (por id, sin repetir)."""

    noun: str  # «proveedor», «proyecto», «cliente»
    hint: str  # dónde se agrega como otro nombre
    keys: dict[str, dict[str, str]] = field(default_factory=dict)

    def add(self, entity_id: str, display: str, names: Iterable[str | None]) -> None:
        for name in names:
            if not name or not str(name).strip():
                continue
            self.keys.setdefault(normalize_alias(str(name)), {})[entity_id] = display

    def resolve(self, text: str) -> Resolved:
        matches = self.keys.get(normalize_alias(text)) or {}
        if len(matches) == 1:
            (entity_id, display), = matches.items()
            return Resolved(entity_id, display)
        if not matches:
            raise ResolveError(f"{self.noun.capitalize()} desconocido: «{text}». {self.hint}")
        names = sorted(matches.values())
        listed = ", ".join(f"«{n}»" for n in names[:-1]) + f" y «{names[-1]}»"
        raise ResolveError(
            f"{self.noun.capitalize()} ambiguo: «{text}» coincide con {listed}. "
            "Usa el RFC o un nombre que distinga a uno solo."
        )


def vendor_index(db: Session, org_id: str) -> NameIndex:
    index = NameIndex(
        "proveedor",
        "Dalo de alta en Proveedores o agrégalo como otro nombre de uno que ya exista.",
    )
    for vendor in db.query(Vendor).filter(Vendor.organization_id == org_id, Vendor.deleted_at.is_(None)).all():
        index.add(vendor.id, vendor.name, [vendor.name, vendor.legal_name, vendor.tax_id, *(vendor.aliases or [])])
    return index


def project_index(db: Session, org_id: str) -> NameIndex:
    index = NameIndex(
        "proyecto",
        "Dalo de alta en Proyectos o agrégalo como otro nombre de uno que ya exista.",
    )
    projects = (
        db.query(Project)
        # Un proyecto eliminado ya no recibe operaciones (igual que `validate_project`).
        .filter(Project.organization_id == org_id, Project.status != "CANCELLED")
        .all()
    )
    for project in projects:
        index.add(project.id, project.name, [project.name, project.code, *(project.aliases or [])])
    return index


def customer_index(db: Session, org_id: str) -> NameIndex:
    index = NameIndex("cliente", "Dalo de alta en Clientes con ese nombre o RFC.")
    for customer in (
        db.query(Customer).filter(Customer.organization_id == org_id, Customer.deleted_at.is_(None)).all()
    ):
        index.add(customer.id, customer.name, [customer.name, customer.tax_id])
    return index


def clean_aliases(values: Iterable[str] | None, max_items: int = 50, max_length: int = 120) -> list[str]:
    """Otros nombres capturados: sin vacíos ni repetidos (comparados normalizados)."""
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = " ".join(str(value or "").split())[:max_length]
        key = normalize_alias(text)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(text)
    if len(result) > max_items:
        raise ValueError(f"Caben hasta {max_items} otros nombres.")
    return result
