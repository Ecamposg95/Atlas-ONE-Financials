from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# L4-7: tratamiento configurable por préstamo (lo decide la contadora).
InterestVatMode = Literal["NONE", "ON_INTEREST"]
InsuranceMode = Literal["NONE", "EXPENSE", "PREPAID"]


class LoanCreate(BaseModel):
    lender: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=500)
    principal: Decimal = Field(gt=0, allow_inf_nan=False)
    # Tasa ANUAL: 0.24 = 24%. Se convierte a mensual al amortizar.
    annual_rate: Decimal = Field(default=Decimal("0"), ge=0, le=2, allow_inf_nan=False)
    term_months: int = Field(gt=0, le=600)
    start_date: date_type
    payment_day: int = Field(default=1, ge=1, le=28)
    financial_account_id: str | None = None
    notes: str | None = Field(default=None, max_length=1000)
    contract_folio: str | None = Field(default=None, max_length=100)
    interest_vat_mode: InterestVatMode = "NONE"
    interest_vat_rate: Decimal = Field(default=Decimal("0.16"), ge=0, le=1, allow_inf_nan=False)
    insurance_mode: InsuranceMode = "NONE"
    insurance_amount: Decimal = Field(default=Decimal("0"), ge=0, allow_inf_nan=False)


class LoanUpdate(BaseModel):
    """Sólo lo que se manda cambia. Acreedor, concepto, día de pago y notas se
    corrigen siempre; monto, tasa, plazo, fecha y cuenta sólo mientras no haya
    pagos y con motivo."""

    lender: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1, max_length=500)
    notes: str | None = Field(default=None, max_length=1000)
    payment_day: int | None = Field(default=None, ge=1, le=28)
    principal: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    annual_rate: Decimal | None = Field(default=None, ge=0, le=2, allow_inf_nan=False)
    term_months: int | None = Field(default=None, gt=0, le=600)
    start_date: date_type | None = None
    financial_account_id: str | None = None
    contract_folio: str | None = Field(default=None, max_length=100)
    # El tratamiento se cambia siempre y aplica a los pagos que vengan.
    interest_vat_mode: InterestVatMode | None = None
    interest_vat_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    insurance_mode: InsuranceMode | None = None
    insurance_amount: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    reason: str | None = Field(default=None, max_length=500)


class LoanPaymentCreate(BaseModel):
    """`amount` es lo que salió del banco. Interés, IVA y seguro son opcionales:
    sin ellos Atlas los calcula con el tratamiento del préstamo; con ellos se
    respeta lo que diga el estado de cuenta. El capital es lo que sobra."""

    amount: Decimal = Field(gt=0, allow_inf_nan=False)
    financial_account_id: str
    date: date_type | None = None
    interest: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    interest_vat: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    insurance: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    installment_number: int | None = Field(default=None, ge=1, le=600)


class ReasonBody(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class InsuranceAccrualCreate(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    amount: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)


class InsuranceAccrualRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    loan_id: str
    year: int
    month: int
    amount: Decimal
    journal_entry_id: str
    created_at: datetime


class LoanRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    lender: str
    description: str
    principal: Decimal
    outstanding: Decimal
    annual_rate: Decimal
    term_months: int
    start_date: date_type
    payment_day: int
    financial_account_id: str | None
    status: str
    notes: str | None
    created_at: datetime
    contract_folio: str | None = None
    interest_vat_mode: str = "NONE"
    interest_vat_rate: Decimal = Decimal("0.16")
    insurance_mode: str = "NONE"
    insurance_amount: Decimal = Decimal("0")
    cancel_reason: str | None = None

    # Lo que el dueño necesita saber sin abrir la tabla completa.
    monthly_payment: Decimal
    paid_principal: Decimal
    # Por qué ya no se pueden corregir sus datos financieros (None: sí se puede).
    financial_lock: str | None = None
    # Seguro pagado por anticipado que falta devengar (PREPAID).
    prepaid_insurance: Decimal = Decimal("0")


class LoanPaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    loan_id: str
    date: date_type
    amount: Decimal
    principal_part: Decimal
    interest_part: Decimal
    interest_vat: Decimal = Decimal("0")
    insurance: Decimal = Decimal("0")
    insurance_mode: str = "NONE"
    installment_number: int | None = None
    financial_account_id: str
    status: str = "ACTIVE"
    reversal_reason: str | None = None
    created_at: datetime
