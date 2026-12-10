"""Esquemas de Novedades y de avisos previos.

`ReleaseNoteFile` valida cada archivo de `novedades/` tal como está en el repo; lo que no cumple se omite al cargar.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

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


# --- Avisos previos (lista 4 · 12) ------------------------------------------------------------------------------

AVISOS_TZ = "America/Mexico_City"


class NoticeFile(BaseModel):
    """Formato de `avisos/AAAA-MM-DD-<slug>.json` (ver avisos/README.md).

    `desde` y `hasta` son fechas-hora ISO. Sin zona se leen en hora del centro de México.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    titulo: str = Field(min_length=1, max_length=120)
    mensaje: str = Field(min_length=1, max_length=500)
    desde: datetime
    hasta: datetime

    @field_validator("desde", "hasta")
    @classmethod
    def _con_zona(cls, value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=ZoneInfo(AVISOS_TZ))

    @model_validator(mode="after")
    def _orden(self) -> "NoticeFile":
        if self.hasta <= self.desde:
            raise ValueError("`hasta` debe ser posterior a `desde`.")
        return self


class NoticeOut(BaseModel):
    id: str
    titulo: str
    mensaje: str
    desde: datetime
    hasta: datetime


class NoticesOut(BaseModel):
    items: list[NoticeOut]
