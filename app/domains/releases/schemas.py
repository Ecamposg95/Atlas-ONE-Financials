"""Esquemas de Novedades.

`ReleaseNoteFile` valida cada archivo de `novedades/` tal como está en el repo; lo que no cumple se omite al cargar.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Cambio = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ReleaseNoteFile(BaseModel):
    """Formato de `novedades/AAAA-MM-DD-<slug>.json` (ver novedades/README.md)."""

    # Un campo de más no invalida la nota: se ignora.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    fecha: date
    titulo: str = Field(min_length=1, max_length=200)
    modulo: str = Field(min_length=1, max_length=80)
    cambios: list[Cambio] = Field(min_length=1, max_length=50)


class ReleaseNoteOut(BaseModel):
    id: str
    titulo: str
    modulo: str
    cambios: list[str]
    unseen: bool


class ReleaseGroupOut(BaseModel):
    fecha: date
    unseen: bool
    notas: list[ReleaseNoteOut]


class ReleasesOut(BaseModel):
    items: list[ReleaseGroupOut]
    total: int
    unseen_count: int
    latest: date | None
    last_seen: date | None
