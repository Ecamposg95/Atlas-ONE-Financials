"""Registro de *kinds* del importador (R3-06, decisión §4 de la ronda 3).

Un flujo común (subir → mapear → vista previa → confirmar) y un *kind* por
tipo de archivo. Cada kind declara:

- ``code``, ``label`` y ``description``: cómo se llama y qué crea;
- ``fields``: los campos a los que se puede mapear una columna, con etiqueta
  en español; ``required``: cuáles son obligatorios;
- ``defaults``: los valores por defecto que acepta el lote (cuenta, categoría…);
- ``classify(ctx, raw, payload)``: lee una fila y devuelve
  ``(estado, mensaje)`` con estado OK / ERROR / DUPLICATE / SKIPPED, dejando en
  ``payload`` lo resuelto (ids, montos);
- ``confirm(db, org_id, batch, rows, user_id)``: crea las operaciones de las
  filas OK **sin commit**, llamando al service de su entidad (aquí no se arma
  un asiento ni se toca un saldo). ``confirm_batch`` envuelve todo en una
  transacción: todas o ninguna.

Un kind sin mapeo (``mappable=False``, como Toronja) lee el archivo él mismo con
``parse``. Para agregar un kind: subclase de ``ImportKind``, ``register(...)``
y su código en ``IMPORT_KINDS`` (`app/models/import_batch.py`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.import_batch import ImportBatch, ImportRow


@dataclass(frozen=True)
class KindField:
    key: str
    label: str
    hint: str | None = None


class ImportKind:
    code: str = ""
    label: str = ""
    description: str = ""
    # False: el archivo trae un formato fijo y el kind lo lee solo (Toronja).
    mappable: bool = True
    fields: tuple[KindField, ...] = ()
    required: tuple[str, ...] = ()
    defaults: tuple[KindField, ...] = ()

    # --- Mapeo y clasificación (kinds con mapeo) -----------------------------

    def field_keys(self) -> tuple[str, ...]:
        return tuple(f.key for f in self.fields)

    def check_mapping(self, mapping: dict[str, str]) -> None:
        """Valida que el mapeo traiga lo obligatorio. ValueError con el porqué."""
        unknown = [key for key in mapping if key not in self.field_keys()]
        if unknown:
            raise ValueError(f"Campo de mapeo desconocido: {', '.join(unknown)}.")
        missing = [key for key in self.required if key not in mapping]
        if missing:
            labels = {f.key: f.label for f in self.fields}
            raise ValueError(f"Indica qué columna es {', '.join(labels.get(k, k) for k in missing)}.")

    def resolve_defaults(self, db: Session, org_id: str, defaults: dict) -> dict:
        """Valida los valores por defecto del lote; sólo se aceptan los que el kind declara."""
        allowed = {f.key for f in self.defaults}
        unknown = [key for key in defaults if key not in allowed]
        if unknown:
            raise ValueError(f"Valor por defecto desconocido: {', '.join(unknown)}.")
        return dict(defaults)

    def prepare(self, db: Session, org_id: str, mapping: dict, defaults: dict) -> Any:
        """Contexto del lote (índices, cachés) que `classify` reutiliza fila por fila."""
        return None

    def classify(self, ctx: Any, raw: dict, payload: dict) -> tuple[str, str | None]:
        raise NotImplementedError

    # --- Kinds sin mapeo ----------------------------------------------------

    def parse(self, db: Session, org_id: str, batch: ImportBatch, content: bytes) -> tuple[list[ImportRow], int]:
        """Lee el archivo y clasifica sus filas. Devuelve (filas, operaciones a crear)."""
        raise NotImplementedError

    # --- Confirmar ----------------------------------------------------------

    def confirm(self, db: Session, org_id: str, batch: ImportBatch, rows: list[ImportRow], user_id: str) -> int:
        raise NotImplementedError

    def describe(self) -> dict:
        return {
            "code": self.code,
            "label": self.label,
            "description": self.description,
            "mappable": self.mappable,
            "fields": [
                {"key": f.key, "label": f.label, "hint": f.hint, "required": f.key in self.required}
                for f in self.fields
            ],
            "required": list(self.required),
            "defaults": [{"key": f.key, "label": f.label, "hint": f.hint} for f in self.defaults],
        }


_REGISTRY: dict[str, ImportKind] = {}


def register(kind: ImportKind) -> ImportKind:
    if kind.code in _REGISTRY:
        raise ValueError(f"El kind {kind.code} ya está registrado.")
    _REGISTRY[kind.code] = kind
    return kind


def get_kind(code: str) -> ImportKind:
    try:
        return _REGISTRY[code]
    except KeyError:
        raise ValueError("Formato de importación desconocido.") from None


def all_kinds() -> list[ImportKind]:
    return list(_REGISTRY.values())


# Registro de los kinds incluidos (al final: importan de este módulo).
from app.domains.imports.kinds import cash_cuts, generic, loans, payables, toronja  # noqa: E402, F401
