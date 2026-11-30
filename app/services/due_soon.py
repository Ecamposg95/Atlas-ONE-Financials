"""Qué cuenta como "por vencer" (R2·HU-09.d).

Cada empresa decide con cuántos días de anticipación quiere ver lo que vence
(`Organization.due_soon_days`). Sin decidirlo, "por vencer" es la semana en
curso: de hoy al domingo, como siempre ha sido. Lo vencido nunca entra aquí:
eso es "vencido".
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session

# Más allá de dos meses ya no es un aviso, es la proyección de flujo.
MIN_DUE_SOON_DAYS = 1
MAX_DUE_SOON_DAYS = 60


def due_soon_end(due_soon_days: int | None, today: date) -> date:
    """Último día (inclusive) que cuenta como "por vencer" a partir de `today`."""
    if due_soon_days:
        return today + timedelta(days=due_soon_days)
    return today + timedelta(days=6 - today.weekday())


def organization_due_soon_days(db: Session, organization_id: str) -> int | None:
    from app.models.organization import Organization

    organization = db.get(Organization, organization_id)
    return organization.due_soon_days if organization else None
