from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import TaxTreatment

from app.domains.fiscal_mx.schemas import CfdiOperationFields


class IncomeCreate(CfdiOperationFields):
    date: date_type
    customer_id: str | None = None
    description: str = Field(min_length=1, max_length=500)
    amount: Decimal = Field(gt=0, allow_inf_nan=False)  # TOTAL con impuesto
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    tax_treatment: TaxTreatment | None = None
    category_id: str
    project_id: str | None = None
    # Dimensiones del libro: la unidad se hereda de la cuenta si no viene;
    # la entidad fiscal nunca se infiere.
    business_unit_id: str | None = None
    fiscal_entity_id: str | None = None
    financial_account_id: str | None = None
    # Cómo cobraste y con qué referencia: viven en el movimiento, no en el
    # ingreso. Con tarjeta y sin cuenta explícita, el dinero cae al procesador
    # de pagos de la empresa; la importación de Toronja deja aquí su rastro.
    payment_method: str | None = Field(default=None, max_length=30)
    reference: str | None = Field(default=None, max_length=100)
    status: Literal["PENDING", "PAID"] = "PENDING"
    notes: str | None = Field(default=None, max_length=1000)


class IncomeUpdate(CfdiOperationFields):
    """Edición parcial. Pendiente: casi todo es corregible; cobrado, con motivo
    y el mes abierto, categoría, cliente, notas y tratamiento de IVA, y también
    fecha, monto, cuenta y concepto (R3-02: se revierte el cobro y se reemite);
    cancelado, sólo el proyecto. Proyecto y datos para el CFDI, en cualquier
    estado. Cada cambio queda en el historial."""

    date: date_type | None = None
    customer_id: str | None = None
    description: str | None = Field(default=None, min_length=1, max_length=500)
    amount: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    tax_treatment: TaxTreatment | None = None
    category_id: str | None = None
    project_id: str | None = None
    # Sucursal y contribuyente (punto 2 de La Fe). Nulo los quita. En lo
    # pagado o cobrado se corrige con reverso y reemisión.
    business_unit_id: str | None = None
    fiscal_entity_id: str | None = None
    financial_account_id: str | None = None
    notes: str | None = Field(default=None, max_length=1000)
    # Obligatorio para corregir un ingreso cobrado (R2·HU-02.d); queda en el historial.
    reason: str | None = Field(default=None, max_length=500)
    # La corrección cambia el IVA de un mes anterior: quien corrige confirma
    # que lo revisó con su contadora (Abraham, 10-dic).
    confirm_prior_month_tax: bool | None = None


class IncomeBulkChanges(BaseModel):
    # Un campo que no está aquí (monto, fecha…) es un error, no algo a ignorar.
    model_config = ConfigDict(extra="forbid")

    category_id: str | None = None
    # R3-03: tasa y tratamiento juntos; en lo pagado o cobrado registra la
    # póliza de reclasificación de IVA.
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    tax_treatment: TaxTreatment | None = None
    customer_id: str | None = None
    project_id: str | None = None
    confirm_prior_month_tax: bool | None = None


class IncomeBulkUpdate(BaseModel):
    """R2·HU-04.b: la misma corrección a varios ingresos, con vista previa."""

    ids: list[str] = Field(min_length=1, max_length=500)
    # Sólo los campos enviados se cambian; `null` en cliente o proyecto lo quita.
    changes: IncomeBulkChanges
    reason: str = Field(min_length=3, max_length=500)
    dry_run: bool = True


class IncomePay(BaseModel):
    financial_account_id: str | None = None
    date: date_type | None = None
    payment_method: str | None = Field(default=None, max_length=30)


class IncomeCancel(BaseModel):
    # R2·HU-02: cancelar siempre explica por qué; el motivo queda en el historial.
    reason: str = Field(min_length=3, max_length=500)
    # R3-02: "original" fecha el reverso en el mes del cobro (debe estar abierto);
    # "today", el comportamiento de siempre.
    reversal_date: Literal["original", "today"] = "today"


class IncomeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    date: date_type
    customer_id: str | None
    description: str
    amount: Decimal
    subtotal: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    tax_treatment: str = "UNCLASSIFIED"
    category_id: str
    project_id: str | None = None
    business_unit_id: str | None = None
    business_unit_name: str | None = None
    fiscal_entity_id: str | None = None
    fiscal_entity_name: str | None = None
    financial_account_id: str | None
    status: str
    notes: str | None
    paid_at: datetime | None
    created_at: datetime
    cfdi_use: str | None = None
    cfdi_payment_form: str | None = None
    cfdi_payment_method: str | None = None
    # L4-12: fuera de ventas e ingresos operativos (no toca el libro).
    exclude_from_revenue: bool = False
    exclude_reason: str | None = None


class RevenueExclusionUpdate(BaseModel):
    """Excluir de ventas o volver a incluir. El motivo es obligatorio al excluir."""

    exclude: bool
    reason: str | None = Field(default=None, max_length=500)


class CorrectionPreviewLine(BaseModel):
    account_code: str | None
    account_name: str | None
    debit: Decimal
    credit: Decimal


class CorrectionPreviewEntry(BaseModel):
    folio: str
    kind: str
    date: date_type
    description: str
    # REVERSAL (espejo con la fecha original), REISSUE (el pago o cobro con los
    # datos nuevos) o RECLASSIFICATION (categoría o IVA, sin mover dinero).
    role: Literal["REVERSAL", "REISSUE", "RECLASSIFICATION"]
    lines: list[CorrectionPreviewLine]


class CorrectionPreviewMovement(BaseModel):
    financial_account_id: str
    account_name: str | None
    transaction_type: str
    amount: Decimal
    date: date_type


class CorrectionPreviewOperation(BaseModel):
    date: date_type
    description: str
    amount: Decimal
    subtotal: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    tax_treatment: str | None
    financial_account_id: str | None


class TaxPair(BaseModel):
    before: Decimal
    after: Decimal


class RetentionState(BaseModel):
    base: Decimal
    rate: Decimal | None
    amount: Decimal


class RetentionComparison(BaseModel):
    kind: str
    before: RetentionState
    after: RetentionState


class CorrectionTaxes(BaseModel):
    base: TaxPair
    tax_rate: TaxPair
    tax_amount: TaxPair
    retentions: list[RetentionComparison]


class CorrectionTaxReview(BaseModel):
    retention_review_required: bool
    # «noviembre de 2026», o null si la corrección no toca un mes anterior.
    prior_month: str | None
    message: str | None = None


class CorrectionPreview(BaseModel):
    """R3-02 (G5): lo que registraría una corrección de lo pagado o cobrado,
    sin guardar nada. Los folios son provisionales."""

    operation: CorrectionPreviewOperation
    entries: list[CorrectionPreviewEntry]
    movements: list[CorrectionPreviewMovement]
    needs_authorization: bool = False
    # Abraham (10-dic): lo fiscal antes → después, o null si no cambia.
    taxes: "CorrectionTaxes | None" = None
    # Lo que falta confirmar para guardar (retenciones y mes anterior).
    tax_review: "CorrectionTaxReview | None" = None
