from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.company_date import organization_today
from app.domains.dashboard import attention, service, today
from app.domains.dashboard.period import PRESETS, Period, PeriodError, resolve_period
from app.domains.dashboard.schemas import DashboardAttention, DashboardToday
from app.domains.reports.router import income_exclusion, project_exclusion
from app.models.organization import OrganizationMember
from app.security.deps import get_current_membership, get_current_org_id

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

PRESET_PATTERN = "^(" + "|".join(PRESETS) + ")$"


def period_params(
    period: str | None = Query(default=None, pattern=PRESET_PATTERN),
    start: date | None = Query(default=None),
    end: date | None = Query(default=None),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
) -> Period:
    """Periodo de las cifras de periodo (HU-10.a): atajo o rango; por defecto,
    el mes en curso de la empresa."""
    try:
        return resolve_period(organization_today(db, org_id), period, start, end)
    except PeriodError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/summary")
def dashboard_summary(
    business_unit_id: str | None = Query(default=None),
    fiscal_entity_id: str | None = Query(default=None),
    period: Period = Depends(period_params),
    excluded: list[str] = Depends(project_exclusion),
    flagged_incomes: bool = Depends(income_exclusion),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return service.summary(
        db,
        org_id,
        business_unit_id=business_unit_id,
        fiscal_entity_id=fiscal_entity_id,
        period=period,
        exclude_project_ids=excluded,
        exclude_flagged_incomes=flagged_incomes,
    )


@router.get("/cash-flow")
def dashboard_cash_flow(
    granularity: str = Query(default="month", pattern="^(month|week)$"),
    business_unit_id: str | None = Query(default=None),
    fiscal_entity_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return service.cash_flow_series(
        db, org_id, granularity, business_unit_id=business_unit_id, fiscal_entity_id=fiscal_entity_id
    )


@router.get("/today", response_model=DashboardToday)
def dashboard_today(
    week_of: date | None = Query(default=None),
    business_unit_id: str | None = Query(default=None),
    fiscal_entity_id: str | None = Query(default=None),
    period: Period = Depends(period_params),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    membership: OrganizationMember = Depends(get_current_membership),  # todos los roles
):
    """Dinero, semana y autorizaciones son de hoy; sólo las ventas por sucursal
    siguen el periodo."""
    return today.today(
        db,
        org_id,
        membership,
        week_of=week_of,
        business_unit_id=business_unit_id or None,
        fiscal_entity_id=fiscal_entity_id or None,
        period=period,
    )


@router.get("/attention", response_model=DashboardAttention)
def dashboard_attention(
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    membership: OrganizationMember = Depends(get_current_membership),  # todos los roles
):
    """Lo que pide atención hoy: sólo conteos, sin tocar saldos."""
    return attention.attention(db, org_id, membership)
