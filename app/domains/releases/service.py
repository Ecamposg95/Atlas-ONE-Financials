"""Novedades: lee `novedades/*.json` y calcula qué no ha visto cada usuario.

Las notas viajan dentro de la imagen (no en la base): lo que se despliega es lo que se anuncia. Un archivo mal
formado se omite y se registra en el log; nunca tumba la API.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timezone
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.domains.releases.schemas import (
    NoticeFile,
    NoticeOut,
    NoticesOut,
    ReleaseGroupOut,
    ReleaseNoteFile,
    ReleaseNoteOut,
    ReleasesOut,
)
from app.models.user import User

logger = logging.getLogger("financials.releases")

# app/domains/releases/service.py -> raíz del repo (/app en la imagen).
NOVEDADES_DIR = Path(__file__).resolve().parents[3] / "novedades"
# Avisos previos (mantenimiento): misma idea, otra carpeta. Ver avisos/README.md.
AVISOS_DIR = Path(__file__).resolve().parents[3] / "avisos"

# AAAA-MM-DD-<slug>.json; también se acepta AAAA-MM-DD.json (una sola nota en el día).
FILENAME = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-[a-z0-9][a-z0-9-]*)?\.json$")


def load_notes(directory: Path | None = None) -> list[tuple[str, ReleaseNoteFile]]:
    """Todas las notas válidas como (id, nota), la más nueva primero."""
    folder = directory or NOVEDADES_DIR
    if not folder.is_dir():
        return []
    notes: list[tuple[str, ReleaseNoteFile]] = []
    for path in sorted(folder.glob("*.json")):
        match = FILENAME.match(path.name)
        if not match:
            logger.warning("novedades: se omite %s: el nombre no es AAAA-MM-DD-<slug>.json", path.name)
            continue
        try:
            note = ReleaseNoteFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
            logger.warning("novedades: se omite %s: %s", path.name, exc)
            continue
        if note.fecha.isoformat() != match.group(1):
            logger.warning("novedades: se omite %s: la fecha %s no coincide con el nombre", path.name, note.fecha)
            continue
        notes.append((path.stem, note))
    # Más nueva primero; en el mismo día, por nombre de archivo.
    notes.sort(key=lambda item: (-item[1].fecha.toordinal(), item[0]))
    return notes


def _is_unseen(fecha: date, last_seen: date | None) -> bool:
    return last_seen is None or fecha > last_seen


def releases_for(user: User, directory: Path | None = None) -> ReleasesOut:
    notes = load_notes(directory)
    last_seen = user.last_seen_release
    groups: list[ReleaseGroupOut] = []
    for note_id, note in notes:
        unseen = _is_unseen(note.fecha, last_seen)
        if not groups or groups[-1].fecha != note.fecha:
            groups.append(ReleaseGroupOut(fecha=note.fecha, unseen=unseen, notas=[]))
        groups[-1].notas.append(
            ReleaseNoteOut(id=note_id, titulo=note.titulo, modulo=note.modulo, cambios=note.cambios, unseen=unseen)
        )
    return ReleasesOut(
        items=groups,
        total=len(notes),
        unseen_count=sum(1 for _id, note in notes if _is_unseen(note.fecha, last_seen)),
        latest=notes[0][1].fecha if notes else None,
        last_seen=last_seen,
    )


def mark_seen(db: Session, user: User, directory: Path | None = None) -> ReleasesOut:
    """Marca como vistas las notas hasta la fecha más reciente. Nunca retrocede la marca."""
    notes = load_notes(directory)
    if notes:
        latest = notes[0][1].fecha
        if user.last_seen_release is None or latest > user.last_seen_release:
            user.last_seen_release = latest
            db.commit()
            db.refresh(user)
    return releases_for(user, directory)


# --- Avisos previos (lista 4 · 12) ---------------------------------------------------------------------------------


def load_notices(directory: Path | None = None) -> list[tuple[str, NoticeFile]]:
    """Todos los avisos válidos como (id, aviso), por fecha de inicio. Un archivo mal formado se omite."""
    folder = directory or AVISOS_DIR
    if not folder.is_dir():
        return []
    notices: list[tuple[str, NoticeFile]] = []
    for path in sorted(folder.glob("*.json")):
        if not FILENAME.match(path.name):
            logger.warning("avisos: se omite %s: el nombre no es AAAA-MM-DD-<slug>.json", path.name)
            continue
        try:
            notice = NoticeFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
            logger.warning("avisos: se omite %s: %s", path.name, exc)
            continue
        notices.append((path.stem, notice))
    notices.sort(key=lambda item: (item[1].desde, item[0]))
    return notices


def active_notices(now: datetime | None = None, directory: Path | None = None) -> NoticesOut:
    """Los avisos vigentes: `desde` ≤ ahora ≤ `hasta`."""
    moment = now or datetime.now(timezone.utc)
    return NoticesOut(
        items=[
            NoticeOut(id=notice_id, titulo=n.titulo, mensaje=n.mensaje, desde=n.desde, hasta=n.hasta)
            for notice_id, n in load_notices(directory)
            if n.desde <= moment <= n.hasta
        ]
    )
