from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import Page

ImportKind = Literal["TORONJA", "INCOMES", "EXPENSES", "CASH", "PAYABLES", "LOANS", "CASH_CUTS"]

# Campos a los que se puede mapear una columna del archivo genérico (la unión
# de todos los kinds). Cada kind declara los suyos en `app/domains/imports/kinds/`;
# la UI los lee de `GET /api/imports/kinds`.
MAPPING_FIELDS = (
    "fecha",
    "concepto",
    "monto",
    "ingreso",
    "egreso",
    "categoria",
    "cuenta",
    "unidad",
    "contribuyente",
    "referencia",
    "forma_pago",
    # R3-06: ingresos y gastos.
    "subtotal",
    "iva",
    "tasa_iva",
    "notas",
    "proyecto",
    "proveedor",
    "cliente",
    # Lista 4 · 6: pagado o pendiente por fila.
    "estado",
    # R3-07 / R3-08: por pagar, préstamos y cortes.
    "vence",
    "acreedor",
    "plazo",
    "tasa",
    "dia_pago",
    "saldo",
    "caja",
    "contado",
    "entregado",
    "destino",
    "explicacion",
)
DEFAULT_FIELDS = (
    "category_id",
    "income_category_id",
    "expense_category_id",
    "financial_account_id",
    "business_unit_id",
    # Cortes: a dónde se entrega el efectivo si el archivo no lo dice.
    "to_account_id",
    # Lista 4 · 6: ingresos y gastos, pagados (por omisión) o pendientes.
    "status",
)


class ImportKindField(BaseModel):
    key: str
    label: str
    hint: str | None = None
    required: bool = False


class ImportKindDefault(BaseModel):
    key: str
    label: str
    hint: str | None = None


class ImportKindRead(BaseModel):
    """Un tipo de archivo que se puede importar y los campos que entiende."""

    code: str
    label: str
    description: str
    # False: formato fijo, sin mapeo de columnas (Toronja).
    mappable: bool
    fields: list[ImportKindField]
    required: list[str]
    defaults: list[ImportKindDefault]


class ImportRowRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    row_number: int
    external_id: str | None
    payload: dict[str, Any]
    status: str
    message: str | None
    result_type: str | None
    result_id: str | None


class ImportBatchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    filename: str
    status: str
    mapping: dict[str, Any]
    options: dict[str, Any]
    summary: dict[str, Any]
    confirmed_at: datetime | None
    created_at: datetime


class ImportBatchDetail(ImportBatchRead):
    rows: Page[ImportRowRead]


class MappingRequest(BaseModel):
    mapping: dict[str, str | None] = Field(default_factory=dict)
    defaults: dict[str, str | None] = Field(default_factory=dict)


# Tratamiento de IVA de las ventas importadas de Toronja: se registran a tasa 0,
# así que sólo caben los tratamientos sin IVA. Lo decide contabilidad; mientras
# no lo haga, quedan sin clasificar.
ToronjaTaxTreatment = Literal["UNCLASSIFIED", "ZERO_RATED", "EXEMPT", "NOT_OBJECT"]
DEFAULT_TORONJA_TAX_TREATMENT = "UNCLASSIFIED"


class ToronjaSettings(BaseModel):
    bank_account_id: str | None = None
    processor_account_id: str | None = None
    receivable_customer_id: str | None = None
    income_category_id: str | None = None
    income_tax_treatment: ToronjaTaxTreatment | None = None


class ToronjaSettingsRead(ToronjaSettings):
    income_tax_treatment: ToronjaTaxTreatment = DEFAULT_TORONJA_TAX_TREATMENT


class ImportSettingsRead(BaseModel):
    toronja: ToronjaSettingsRead = Field(default_factory=ToronjaSettingsRead)


class ImportSettingsUpdate(BaseModel):
    toronja: ToronjaSettings | None = None
