from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=30)
    customer_id: str | None = None
    description: str | None = Field(default=None, max_length=1000)
    budget: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    start_date: date_type | None = None
    end_date: date_type | None = None
    # R3-06: otros nombres con que aparece en los archivos; el importador los reconoce.
    aliases: list[str] | None = Field(default=None, max_length=50)
    # R3-12: no cuenta como ingreso en los reportes (dinero de paso).
    exclude_from_revenue: bool = False


class ProjectUpdate(BaseModel):
    """Sólo lo que se manda cambia; `null` borra un dato opcional."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=30)
    customer_id: str | None = None
    description: str | None = Field(default=None, max_length=1000)
    # El monto acordado es el presupuesto del proyecto.
    budget: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    start_date: date_type | None = None
    end_date: date_type | None = None
    # R3-06: otros nombres; `null` o lista vacía los quita todos.
    aliases: list[str] | None = Field(default=None, max_length=50)
    exclude_from_revenue: bool | None = None
    # Eliminar no es un estado que se elige aquí: tiene su propio DELETE.
    status: str | None = Field(default=None, pattern="^(ACTIVE|CLOSED)$")


class ProjectUsage(BaseModel):
    expenses: int
    income: int
    payables: int
    receivables: int
    recurring: int
    total: int


class ProjectDeleted(BaseModel):
    id: str
    unassigned: ProjectUsage


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    code: str | None
    customer_id: str | None
    description: str | None
    budget: Decimal | None
    start_date: date_type | None
    end_date: date_type | None
    status: str
    aliases: list[str] = Field(default_factory=list)
    exclude_from_revenue: bool = False
    created_at: datetime
