from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domains.financial_accounts.schemas import FeeTaxRate, SettlementCandidate


class TransactionBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    date: date_type
    description: str
    reference: str | None = None
    transaction_type: str
    amount: Decimal  # con signo: entrada positiva, salida negativa
    status: str


class Suggestion(BaseModel):
    kind: str  # EXACT | GROUP
    transactions: list[TransactionBrief]


class LineRead(BaseModel):
    id: str
    row_number: int
    date: date_type
    description: str
    reference: str | None = None
    amount: Decimal
    status: str
    difference: Decimal | None = None
    note: str | None = None
    # MATCH | TRANSFER | SETTLEMENT (R3-14): ligado a lo que existía o creado desde el renglón.
    resolution: str | None = None
    source_type: str | None = None
    source_id: str | None = None
    matches: list[TransactionBrief] = []
    suggestions: list[Suggestion] = []


class Alert(BaseModel):
    kind: str
    count: int
    amount: Decimal | None = None
    message: str


class Summary(BaseModel):
    lines_count: int
    deposits: Decimal
    withdrawals: Decimal
    pending_count: int
    matched_count: int
    ignored_count: int
    differences_count: int
    differences_total: Decimal
    ignored_total: Decimal
    book_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    in_transit_in: Decimal
    in_transit_out: Decimal
    unexplained: Decimal | None = None
    alerts: list[Alert]


class StatementRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    financial_account_id: str
    account_name: str | None = None
    filename: str
    period_start: date_type
    period_end: date_type
    status: str
    closing_balance: Decimal | None = None
    closed_at: datetime | None = None
    created_at: datetime
    lines_count: int = 0
    pending_count: int = 0
    differences_count: int = 0


class StatementDetail(BaseModel):
    statement: StatementRead
    summary: Summary
    lines: list[LineRead]
    in_transit: list[TransactionBrief]
    # Sólo al importar: renglones que ya estaban cargados con otro estado de
    # cuenta de la misma cuenta y no se volvieron a guardar.
    duplicates_skipped: int = 0


class MatchRequest(BaseModel):
    transaction_ids: list[str] = Field(min_length=1, max_length=200)


class IgnoreRequest(BaseModel):
    note: str = Field(min_length=1, max_length=500)


class CloseRequest(BaseModel):
    closing_balance: Decimal | None = Field(default=None, allow_inf_nan=False, max_digits=14, decimal_places=2)


class ResetRequest(BaseModel):
    # Si el renglón creó un traspaso o una liquidación: el reverso va en su
    # fecha original (su mes debe estar abierto) o con la fecha de hoy.
    reversal_date: Literal["original", "today"] = "original"


class TransferFromLineRequest(BaseModel):
    counterpart_account_id: str = Field(min_length=1, max_length=36)
    description: str | None = Field(default=None, max_length=500)


class SettlementFromLineRequest(BaseModel):
    processor_account_id: str = Field(min_length=1, max_length=36)
    fee_amount: Decimal = Field(ge=0, allow_inf_nan=False, max_digits=14, decimal_places=2)
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=1000)
    # NP3b: IVA de la comisión según su comprobante (0, 0.08, 0.16); sin valor, el del procesador.
    fee_tax_rate: FeeTaxRate | None = None
    # NP4: el depósito ya está en el banco (traspaso o venta duplicada): se liga.
    existing_transaction_id: str | None = Field(default=None, max_length=36)
    reason: str | None = Field(default=None, max_length=500)
    confirm_duplicate_income: bool = False


class SettlementPreview(BaseModel):
    processor_account_id: str
    processor_name: str
    bank_account_id: str
    bank_name: str
    date: date_type
    reference: str | None = None
    net_amount: Decimal
    fee_rate: Decimal | None = None
    # NP3b: IVA de la comisión por omisión del procesador.
    fee_tax_rate: Decimal = Decimal("0")
    suggested_fee: Decimal
    gross_amount: Decimal
    available: Decimal
    enough: bool
    # NP4: movimientos del banco del mismo monto que podrían ser este depósito.
    existing_candidates: list[SettlementCandidate] = []


class BalanceRequest(BaseModel):
    closing_balance: Decimal | None = Field(default=None, allow_inf_nan=False, max_digits=14, decimal_places=2)
