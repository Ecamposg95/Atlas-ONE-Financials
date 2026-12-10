from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.schemas.common import TaxTreatment


class ExpenseLineIn(BaseModel):
    """Punto 3 de La Fe: un renglón del gasto repartido. `amount` es su total
    con IVA; la base y el IVA salen de la tasa del gasto."""

    description: str | None = Field(default=None, max_length=500)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2, allow_inf_nan=False)
    category_id: str
    business_unit_id: str | None = None
    project_id: str | None = None


class ExpenseLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    description: str | None
    amount: Decimal
    subtotal: Decimal
    tax_amount: Decimal
    category_id: str
    business_unit_id: str | None = None
    project_id: str | None = None
    sort_order: int = 0


class ExpenseCreate(BaseModel):
    date: date_type
    vendor_id: str | None = None
    description: str = Field(min_length=1, max_length=500)
    amount: Decimal = Field(gt=0, allow_inf_nan=False)  # TOTAL con impuesto
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    category_id: str
    project_id: str | None = None
    # Dimensiones del libro: la unidad se hereda de la cuenta si no viene;
    # la entidad fiscal nunca se infiere.
    business_unit_id: str | None = None
    fiscal_entity_id: str | None = None
    # Retenciones al proveedor. Se capturan; Atlas Financials sugiere pero no impone.
    retention_isr: Decimal = Field(default=Decimal("0"), ge=0, allow_inf_nan=False)
    retention_iva: Decimal = Field(default=Decimal("0"), ge=0, allow_inf_nan=False)
    # Con tasa (sobre la base), el importe se calcula: 0.10 = ISR de honorarios.
    retention_isr_rate: Decimal | None = Field(default=None, ge=0, le=Decimal("0.35"), allow_inf_nan=False)
    retention_iva_rate: Decimal | None = Field(default=None, ge=0, le=Decimal("0.16"), allow_inf_nan=False)
    # R2·HU-05. Sin tratamiento: con IVA es gravado; sin IVA, sin clasificar.
    tax_treatment: TaxTreatment | None = None
    financial_account_id: str | None = None
    payment_method: str | None = Field(default=None, max_length=30)
    reference: str | None = Field(default=None, max_length=100)
    status: Literal["PENDING", "PAID"] = "PENDING"
    notes: str | None = Field(default=None, max_length=1000)
    # Renglones (punto 3): si vienen, suman el total al centavo y cada uno lleva
    # su categoría, unidad y proyecto. Sin renglones, el gasto es como siempre.
    lines: list[ExpenseLineIn] | None = Field(default=None, max_length=100)


class ExpenseUpdate(BaseModel):
    """Edición parcial. Pendiente: casi todo es corregible. Pagado, con motivo y
    el mes abierto: categoría, proveedor, referencia, notas y tratamiento de IVA,
    y también fecha, monto, cuenta y concepto (R3-02: se revierte el pago y se
    reemite). Cancelado, sólo el proyecto. Cada cambio queda en el historial."""

    date: date_type | None = None
    vendor_id: str | None = None
    description: str | None = Field(default=None, min_length=1, max_length=500)
    amount: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    tax_treatment: TaxTreatment | None = None
    retention_isr: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    retention_iva: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    retention_isr_rate: Decimal | None = Field(default=None, ge=0, le=Decimal("0.35"), allow_inf_nan=False)
    retention_iva_rate: Decimal | None = Field(default=None, ge=0, le=Decimal("0.16"), allow_inf_nan=False)
    category_id: str | None = None
    project_id: str | None = None
    # Sucursal y contribuyente (punto 2 de La Fe). Nulo los quita. En lo
    # pagado o cobrado se corrige con reverso y reemisión.
    business_unit_id: str | None = None
    fiscal_entity_id: str | None = None
    financial_account_id: str | None = None
    payment_method: str | None = Field(default=None, max_length=30)
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=1000)
    # Obligatorio para corregir un gasto pagado (R2·HU-02); queda en el historial.
    reason: str | None = Field(default=None, max_length=500)
    # Abraham (10-dic): con retenciones, si la base cambia el usuario acepta las
    # retenciones recalculadas que vio en la vista previa (o manda las suyas).
    recalculate_retentions: bool | None = None
    # La corrección cambia el IVA o las retenciones de un mes anterior: quien
    # corrige confirma que lo revisó con su contadora.
    confirm_prior_month_tax: bool | None = None
    # Renglones nuevos (punto 3). `[]` quita el reparto; en lo pagado se
    # revierte y reemite el pago con el reparto nuevo.
    lines: list[ExpenseLineIn] | None = Field(default=None, max_length=100)


class ExpenseBulkChanges(BaseModel):
    # Un campo que no está aquí (monto, fecha…) es un error, no algo a ignorar.
    model_config = ConfigDict(extra="forbid")

    category_id: str | None = None
    # R3-03: tasa y tratamiento juntos; en lo pagado o cobrado registra la
    # póliza de reclasificación de IVA.
    tax_rate: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    tax_treatment: TaxTreatment | None = None
    vendor_id: str | None = None
    project_id: str | None = None
    confirm_prior_month_tax: bool | None = None


class ExpenseBulkUpdate(BaseModel):
    """R2·HU-04: la misma corrección a varios gastos, con vista previa."""

    ids: list[str] = Field(min_length=1, max_length=500)
    # Sólo los campos enviados se cambian; `null` en proveedor o proyecto lo quita.
    changes: ExpenseBulkChanges
    reason: str = Field(min_length=3, max_length=500)
    dry_run: bool = True


class ExpensePay(BaseModel):
    financial_account_id: str | None = None
    date: date_type | None = None


class ExpenseCancel(BaseModel):
    # R2·HU-02: cancelar siempre explica por qué; el motivo queda en el historial.
    reason: str = Field(min_length=3, max_length=500)
    # R3-02: "original" fecha el reverso en el mes del pago (debe estar abierto);
    # "today", el comportamiento de siempre.
    reversal_date: Literal["original", "today"] = "today"


class ExpenseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    date: date_type
    vendor_id: str | None
    description: str
    amount: Decimal
    subtotal: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    tax_treatment: str = "UNCLASSIFIED"
    retention_isr: Decimal
    retention_iva: Decimal
    retention_isr_rate: Decimal | None = None
    retention_iva_rate: Decimal | None = None
    category_id: str
    project_id: str | None = None
    business_unit_id: str | None = None
    business_unit_name: str | None = None
    fiscal_entity_id: str | None = None
    fiscal_entity_name: str | None = None
    financial_account_id: str | None
    payment_method: str | None
    reference: str | None
    status: str
    notes: str | None
    paid_at: datetime | None
    created_at: datetime
    # Evidencia (ticket, PDF/XML de la factura): la lista muestra el clip.
    attachments_count: int = 0
    # Punto 4: la factura recibida.
    cfdi_uuid: str | None = None
    cfdi_issuer_rfc: str | None = None
    cfdi_series: str | None = None
    cfdi_folio: str | None = None
    cfdi_date: datetime | None = None
    cfdi_total: Decimal | None = None
    # Punto 3: el reparto, vacío si el gasto no está repartido.
    lines: list[ExpenseLineRead] = []

    @computed_field
    @property
    def deductibility_warning(self) -> str | None:
        """Aviso fiscal calculado en el backend: la UI sólo lo muestra."""
        from app.services.deductibility import cash_warning

        return cash_warning(self.amount, self.payment_method)
