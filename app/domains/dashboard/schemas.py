"""Respuesta de `GET /dashboard/today` (Inicio «Tablero del día»)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class MoneyRow(BaseModel):
    key: Literal["central", "branches", "banks", "processor"]
    label: str
    amount: Decimal
    status: Literal["CONFIRMED", "PROVISIONAL", "TO_COLLECT", "TO_DEPOSIT"] | None


class NextSettlement(BaseModel):
    account: str
    amount: Decimal
    expected_on: date


class ControlAccount(BaseModel):
    id: str
    name: str
    amount: Decimal


class ControlPanel(BaseModel):
    """L3-4: cuentas de control (puente, por identificar), fuera del Disponible."""

    total: Decimal
    accounts: list[ControlAccount]


class MoneyPanel(BaseModel):
    total: Decimal
    available: Decimal
    in_transit: Decimal
    previous_close: Decimal
    delta: Decimal
    rows: list[MoneyRow]
    next_settlement: NextSettlement | None
    needs_opening: bool
    control: ControlPanel | None = None


class WeekDay(BaseModel):
    date: date
    amount: Decimal
    pending_approval_amount: Decimal


class WeekItem(BaseModel):
    payable_id: str
    due_date: date
    overdue: bool
    vendor: str
    description: str
    amount: Decimal
    running_balance: Decimal
    approval: Literal["PENDING", "REQUIRED"] | None


class WeekPanel(BaseModel):
    start: date
    end: date
    # R2·HU-09.d: null = la semana (lunes a domingo); un número = de hoy a N días.
    lead_days: int | None = None
    days: list[WeekDay]
    items: list[WeekItem]
    total: Decimal


class PendingApproval(BaseModel):
    proposal_id: str
    summary: str
    amount: Decimal | None
    requested_by_name: str | None


class ApprovalsPanel(BaseModel):
    pending: list[PendingApproval]
    can_authorize: bool


class SparkPoint(BaseModel):
    date: date
    value: Decimal


class BranchRow(BaseModel):
    business_unit_id: str
    name: str
    sales: Decimal
    share: Decimal
    delta_pct: Decimal | None
    delta_basis: Literal["previous_year", "avg_3m", "previous_period"] | None
    sparkline: list[SparkPoint]
    cut: Literal["DELIVERED", "LATE", "MISSING", "NA"]


class BranchesPanel(BaseModel):
    month: date | None
    origin: Literal["live", "historical"]
    rows: list[BranchRow]
    # HU-10.a: con un periodo elegido, las ventas son de `start` a `end` y
    # `month` es null; sin periodo (el mes en curso) ambos son null.
    start: date | None = None
    end: date | None = None


class PeriodInfo(BaseModel):
    preset: Literal["this_month", "last_month", "quarter", "year", "custom"]
    start: date
    end: date
    days: int
    previous_start: date
    previous_end: date


class DashboardToday(BaseModel):
    period: PeriodInfo
    money: MoneyPanel
    week: WeekPanel
    approvals: ApprovalsPanel
    branches: BranchesPanel


# --- «Lo que pide atención hoy» (GET /dashboard/attention) ---------------------


class AttentionPayables(BaseModel):
    overdue_count: int
    overdue_amount: Decimal
    upcoming_count: int
    upcoming_amount: Decimal
    upcoming_days: int


class AttentionCounts(BaseModel):
    income_count: int
    expense_count: int


class AttentionMonths(BaseModel):
    count: int
    oldest: date | None


class DashboardAttention(BaseModel):
    today: date
    payables: AttentionPayables
    unclassified: AttentionCounts
    future_dated: AttentionCounts
    open_months: AttentionMonths
    can_close_months: bool
