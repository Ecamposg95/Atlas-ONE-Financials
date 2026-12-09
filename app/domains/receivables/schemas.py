from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.core.company_date import company_today
from app.schemas.common import TaxTreatment

from app.domains.fiscal_mx.schemas import CfdiOperationFields


class ReceivableCreate(CfdiOperationFields):
    customer_id: str
    description: str = Field(min_length=1, max_length=500)
    amount: Decimal = Field(gt=0, allow_inf_nan=False)  # TOTAL con impuesto
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    tax_treatment: TaxTreatment | None = None
    date: date_type | None = None  # emisión; default hoy
    due_date: date_type
    category_id: str
    project_id: str | None = None
    # Dimensiones del libro. La entidad fiscal nunca se infiere.
    business_unit_id: str | None = None
    fiscal_entity_id: str | None = None
    notes: str | None = Field(default=None, max_length=1000)


class ReceivableFiscalUpdate(CfdiOperationFields):
    """Datos para el CFDI: editables en cualquier estado porque no tocan el libro."""


class ReceivableUpdate(ReceivableFiscalUpdate):
    """G6a (L3-1): corregir una cuenta por cobrar.

    Fecha, monto e IVA reemiten el devengo con reverso en su fecha original y
    piden motivo. Cliente, concepto, vencimiento y notas sólo cambian el dato.
    """

    date: date_type | None = None
    amount: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    customer_id: str | None = None
    description: str | None = Field(default=None, min_length=1, max_length=500)
    due_date: date_type | None = None
    notes: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=500)


class CollectionCreate(BaseModel):
    amount: Decimal = Field(gt=0, allow_inf_nan=False)
    financial_account_id: str
    date: date_type | None = None


class DebtCancel(BaseModel):
    # R2·HU-02: cancelar siempre explica por qué; el motivo queda en el historial.
    reason: str = Field(min_length=3, max_length=500)


class ReceivableRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    customer_id: str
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
    created_at: datetime
    cfdi_use: str | None = None
    cfdi_payment_form: str | None = None
    cfdi_payment_method: str | None = None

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
