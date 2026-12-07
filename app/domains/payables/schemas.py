from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.core.company_date import company_today
from app.schemas.common import TaxTreatment


class PayableCreate(BaseModel):
    vendor_id: str
    description: str = Field(min_length=1, max_length=500)
    amount: Decimal = Field(gt=0, allow_inf_nan=False)  # TOTAL con impuesto
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    tax_treatment: TaxTreatment | None = None
    date: date_type | None = None  # registro del compromiso; default hoy
    due_date: date_type
    category_id: str
    project_id: str | None = None
    # Dimensiones del libro. La entidad fiscal nunca se infiere.
    business_unit_id: str | None = None
    fiscal_entity_id: str | None = None
    notes: str | None = Field(default=None, max_length=1000)


class PaymentCreate(BaseModel):
    amount: Decimal = Field(gt=0, allow_inf_nan=False)
    financial_account_id: str
    date: date_type | None = None


class DebtCancel(BaseModel):
    # R2·HU-02: cancelar siempre explica por qué; el motivo queda en el historial.
    reason: str = Field(min_length=3, max_length=500)
    # R3-04: "original" fecha cada reverso con la fecha de su póliza (el
    # registro y cada pago; sus meses deben estar abiertos); "today", hoy.
    reversal_date: Literal["original", "today"] = "today"


class PayableUpdate(BaseModel):
    """R3-04 (G4): corregir una cuenta por pagar viva.

    Monto y fecha reemiten sólo el registro (devengo) con reverso en su fecha
    original; los pagos no se tocan. El monto nunca queda debajo de lo pagado y
    el IVA se recalcula con la tasa que ya tiene. Proveedor, concepto,
    referencia, vencimiento y notas no mueven la contabilidad."""

    model_config = ConfigDict(extra="forbid")

    amount: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    date: date_type | None = None
    due_date: date_type | None = None
    vendor_id: str | None = None
    description: str | None = Field(default=None, min_length=1, max_length=500)
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=1000)
    # Obligatorio si cambia monto o fecha; queda en el historial.
    reason: str | None = Field(default=None, max_length=500)


class PaymentReverse(BaseModel):
    # R2·HU-02.a: revertir un pago siempre explica por qué; queda en el historial.
    reason: str = Field(min_length=3, max_length=300)


class SettlementRead(BaseModel):
    """Un pago (o cobro) de la cuenta y si ya se revirtió."""

    id: str
    date: date_type
    amount: Decimal
    financial_account_id: str
    created_at: datetime
    reversed: bool
    reversal_date: date_type | None = None
    reversed_at: datetime | None = None


class PayableRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    vendor_id: str
    description: str
    amount: Decimal
    subtotal: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    tax_treatment: str = "UNCLASSIFIED"
    amount_paid: Decimal
    date: date_type
    due_date: date_type
    category_id: str
    project_id: str | None = None
    business_unit_id: str | None = None
    business_unit_name: str | None = None
    fiscal_entity_id: str | None = None
    fiscal_entity_name: str | None = None
    status: str
    notes: str | None
    reference: str | None = None
    created_at: datetime

    @computed_field
    @property
    def balance(self) -> Decimal:
        return self.amount - self.amount_paid

    @computed_field
    @property
    def is_overdue(self) -> bool:
        # Con la fecha de la empresa, no la del servidor (R2·HU-09.b).
        return self.status in ("OPEN", "PARTIAL") and self.due_date < company_today()

    @computed_field
    @property
    def display_status(self) -> str:
        return "OVERDUE" if self.is_overdue else self.status
