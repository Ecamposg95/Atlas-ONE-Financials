from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

OpeningStatus = Literal["PROVISIONAL", "CONFIRMED"]


class OpeningSettingsUpdate(BaseModel):
    """Fecha de corte y estado general de la apertura. Sólo lo enviado cambia."""

    opening_date: date_type | None = None
    opening_status: OpeningStatus | None = None
    reason: str | None = Field(default=None, max_length=500)


class AccountOpeningAdjustment(BaseModel):
    # Saldo al corte en la naturaleza de la cuenta: en una tarjeta, lo que se debía.
    target_opening_balance: Decimal = Field(ge=0, max_digits=14, decimal_places=2, allow_inf_nan=False)
    reason: str = Field(min_length=5, max_length=500)
    status: OpeningStatus | None = None
    # De dónde sale la cifra ("Estado de cuenta oct-2026", "Pendiente"). Null la deja como está.
    note: str | None = Field(default=None, max_length=255)


class OpeningFromBalanceApply(BaseModel):
    # Saldo real a `as_of` en la naturaleza de la cuenta: en una tarjeta, lo que se debe.
    balance: Decimal = Field(ge=0, max_digits=14, decimal_places=2, allow_inf_nan=False)
    as_of: date_type
    reason: str = Field(min_length=5, max_length=500)
    status: OpeningStatus | None = None
    note: str | None = Field(default=None, max_length=255)


class OpeningSuspectMovement(BaseModel):
    id: str
    date: date_type
    description: str
    transaction_type: str
    amount: Decimal
    # Efecto en el saldo, en la naturaleza de la cuenta (+ sube lo que tienes o lo que debes).
    signed_amount: Decimal


class OpeningFromBalancePreview(BaseModel):
    account_id: str
    account_name: str
    is_liability: bool
    opening_date: date_type
    as_of: date_type
    balance: Decimal
    current_opening: Decimal
    required_opening: Decimal
    # required_opening − current_opening: lo que movería el ajuste.
    difference: Decimal
    net_movements: Decimal
    movement_count: int
    # Movimientos fechados antes del corte: entran al cálculo, pero merecen revisión.
    pre_cutoff_count: int
    pre_cutoff_amount: Decimal
    warning: str | None
    is_negative: bool
    message: str | None
    suspects: list[OpeningSuspectMovement]


class OpeningAccountRow(BaseModel):
    id: str
    name: str
    type: str
    active: bool
    is_liability: bool
    opening_balance: Decimal
    current_balance: Decimal
    opening_status: OpeningStatus
    opening_note: str | None


class OpeningLoanRow(BaseModel):
    id: str
    lender: str
    description: str
    principal: Decimal
    outstanding: Decimal
    start_date: date_type


class OpeningAssetRow(BaseModel):
    id: str
    name: str
    cost: Decimal
    accumulated_depreciation: Decimal
    book_value: Decimal
    acquisition_date: date_type


class OpeningOtherRow(BaseModel):
    account_id: str
    code: str
    name: str
    type: str
    amount: Decimal


class OpeningCandidate(BaseModel):
    account_id: str
    code: str
    name: str
    type: str


class OpeningSummary(BaseModel):
    organization_id: str
    opening_date: date_type | None
    opening_status: OpeningStatus | None
    # Saldo acreedor de 3901: lo capturado que aún no tiene documento.
    bridge_balance: Decimal
    accounts: list[OpeningAccountRow]
    loans: list[OpeningLoanRow]
    fixed_assets: list[OpeningAssetRow]
    other_entry_id: str | None
    other_entry_folio: str | None
    other_balancing_code: str | None
    others: list[OpeningOtherRow]
    other_candidates: list[OpeningCandidate]


# --- Cierre de un procesador al corte (L3-3) ---


class ProcessorCutoffCloseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    processor_account_id: str
    cutoff_date: date_type
    amount: Decimal
    reason: str
    status: str
    journal_entry_id: str
    reversal_entry_id: str | None = None
    created_at: datetime
    reversed_at: datetime | None = None
    reversal_reason: str | None = None


class ProcessorCutoffPreview(BaseModel):
    processor_account_id: str
    processor_name: str
    cutoff_date: date_type
    # Lo que se cierra: el saldo con el que el procesador abre el día del corte.
    amount: Decimal
    opening_balance: Decimal
    before_cutoff: Decimal
    # Del corte en adelante: sigue por liquidar.
    after_cutoff: Decimal
    current_balance: Decimal
    can_close: bool
    active_close: ProcessorCutoffCloseRead | None = None


class ProcessorCutoffCloseApply(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class ProcessorCutoffCloseReverse(BaseModel):
    reason: str = Field(min_length=5, max_length=500)
