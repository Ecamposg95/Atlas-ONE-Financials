"""Novedades (R3-16) y avisos previos (lista 4 · 12). Los ve cualquier usuario con sesión, sin importar su rol ni
su empresa."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.domains.releases import service
from app.domains.releases.schemas import NoticesOut, ReleasesOut
from app.models.user import User
from app.security.deps import get_current_user

router = APIRouter(tags=["releases"])


@router.get("/releases", response_model=ReleasesOut)
def list_releases(user: User = Depends(get_current_user)):
    return service.releases_for(user)


@router.post("/releases/seen", response_model=ReleasesOut)
def mark_releases_seen(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return service.mark_seen(db, user)


@router.get("/releases/notices", response_model=NoticesOut)
def list_notices(_user: User = Depends(get_current_user)):
    """Avisos vigentes (p. ej. un mantenimiento programado). Se publican en un despliegue anterior."""
    return service.active_notices()
