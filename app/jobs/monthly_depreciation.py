"""Depreciación automática mensual (R3-15).

    python -m app.jobs.monthly_depreciation [--dry-run] [--org <id>] [--hasta AAAA-MM]

Recorre las empresas con activos por depreciar y pone al día, en orden, cada mes
pendiente desde el último depreciado hasta el último mes cerrable. El mes
cerrable se calcula con la fecha DE LA EMPRESA (su zona horaria), no la del
servidor: el mes en curso nunca se toca (invariante 12).

Es idempotente (invariante 14): `run_depreciation` salta lo ya asentado, así
que el cron puede correrlo varios días seguidos sin duplicar nada.

Cada empresa va en su propia transacción: si falla (p. ej. un mes cerrado,
invariante 16) se revierte completa, se registra el error y se sigue con las
demás. La corrida es del sistema: `user_id=None`.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.domains.fixed_assets.service import remaining_to_depreciate, run_depreciation
from app.models.accounting import JournalEntry
from app.models.fixed_asset import FixedAsset

logger = logging.getLogger("app.jobs.monthly_depreciation")

Month = tuple[int, int]


@dataclass
class OrgResult:
    organization_id: str
    months: list[str] = field(default_factory=list)
    entries: int = 0
    total: Decimal = Decimal("0")
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def _next(month: Month) -> Month:
    year, m = month
    return (year + 1, 1) if m == 12 else (year, m + 1)


def _key(month: Month) -> str:
    return f"{month[0]:04d}-{month[1]:02d}"


def parse_month(value: str) -> Month:
    try:
        parsed = datetime.strptime(value, "%Y-%m")
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"Mes inválido: {value!r}. Usa AAAA-MM.") from error
    return parsed.year, parsed.month


def last_closable_month(db: Session, organization_id: str, now: datetime | None = None) -> Month:
    """El mes anterior al de hoy en la zona de la empresa."""
    today = organization_today(db, organization_id, now)
    return (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)


def _pending_assets(db: Session, organization_id: str | None = None) -> list[FixedAsset]:
    query = db.query(FixedAsset).filter(FixedAsset.status == "ACTIVE")
    if organization_id:
        query = query.filter(FixedAsset.organization_id == organization_id)
    return [asset for asset in query.all() if remaining_to_depreciate(asset) > 0]


def organizations_with_pending(db: Session, organization_id: str | None = None) -> list[str]:
    return sorted({asset.organization_id for asset in _pending_assets(db, organization_id)})


def first_pending_month(db: Session, organization_id: str) -> Month | None:
    """El mes más antiguo que a algún activo le falta: el siguiente a su última
    depreciación o, si nunca se ha depreciado, el siguiente al de compra."""
    candidates: list[Month] = []
    for asset in _pending_assets(db, organization_id):
        keys = [
            source_id.rsplit(":", 1)[1]
            for (source_id,) in db.query(JournalEntry.source_id).filter(
                JournalEntry.organization_id == organization_id,
                JournalEntry.source_type == "depreciation",
                JournalEntry.source_id.like(f"{asset.id}:%"),
            )
        ]
        if keys:
            last = parse_month(max(keys))
        else:
            acquired: date = asset.acquisition_date
            last = (acquired.year, acquired.month)
        candidates.append(_next(last))
    return min(candidates) if candidates else None


def catch_up_organization(
    db: Session,
    organization_id: str,
    *,
    until: Month | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
) -> OrgResult:
    """Pone al día una empresa en una sola transacción. Nunca propaga errores."""
    result = OrgResult(organization_id)
    try:
        end = last_closable_month(db, organization_id, now)
        if until is not None:
            end = min(end, until)
        month = first_pending_month(db, organization_id)
        while month is not None and month <= end:
            run = run_depreciation(db, organization_id, month[0], month[1], user_id=None, commit=False)
            if run["posted"]:
                result.months.append(run["period"])
                result.entries += len(run["posted"])
                result.total += Decimal(run["total"])
            month = _next(month)
        if dry_run:
            db.rollback()
        else:
            db.commit()
    except Exception as error:  # una empresa no detiene a las demás
        db.rollback()
        result.months, result.entries, result.total = [], 0, Decimal("0")
        result.error = str(error) or error.__class__.__name__
        logger.exception("Depreciación automática falló para la empresa %s", organization_id)
    return result


def run(
    db: Session,
    *,
    organization_id: str | None = None,
    until: Month | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
) -> list[OrgResult]:
    organizations = organizations_with_pending(db, organization_id)
    db.rollback()  # cierra la transacción de lectura antes de abrir la de cada empresa
    return [
        catch_up_organization(db, org, until=until, dry_run=dry_run, now=now)
        for org in organizations
    ]


def format_summary(results: list[OrgResult], dry_run: bool = False) -> str:
    prefix = "[simulación] " if dry_run else ""
    if not results:
        return f"{prefix}Sin empresas con activos por depreciar."
    lines = []
    for r in results:
        if not r.ok:
            lines.append(f"{prefix}{r.organization_id}: ERROR · {r.error}")
        elif not r.months:
            lines.append(f"{prefix}{r.organization_id}: al día, nada que asentar")
        else:
            lines.append(
                f"{prefix}{r.organization_id}: {len(r.months)} mes(es) "
                f"[{', '.join(r.months)}] · {r.entries} póliza(s) · ${r.total:,.2f}"
            )
    failed = sum(1 for r in results if not r.ok)
    lines.append(f"{prefix}{len(results)} empresa(s), {failed} con error.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.jobs.monthly_depreciation",
        description="Pone al día la depreciación mensual de todas las empresas.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Calcula sin escribir nada.")
    parser.add_argument("--org", dest="organization_id", help="Sólo esta empresa (id).")
    parser.add_argument("--hasta", type=parse_month, help="Último mes a depreciar (AAAA-MM).")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        results = run(
            db, organization_id=args.organization_id, until=args.hasta, dry_run=args.dry_run
        )
    finally:
        db.close()
    print(f"Depreciación automática · {datetime.now().isoformat(timespec='seconds')}")
    print(format_summary(results, args.dry_run))
    return 1 if any(not r.ok for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
