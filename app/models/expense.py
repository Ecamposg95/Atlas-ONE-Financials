from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import column_property, relationship

from app.database import Base
from app.models.dimensions import BusinessUnitDimension, FiscalEntityDimension
from app.models.mixins import AuditMixin, TenantMixin, UUIDPKMixin

EXPENSE_STATUSES = ("PENDING", "PAID", "CANCELLED")


class Expense(Base, UUIDPKMixin, TenantMixin, AuditMixin, BusinessUnitDimension, FiscalEntityDimension):
    """Operación de negocio "compré / gasté / pagué". Al pagarse genera
    FinancialTransaction + póliza contable (nunca directamente aquí)."""

    __tablename__ = "expenses"

    date = Column(Date, nullable=False, index=True)
    vendor_id = Column(String(36), ForeignKey("vendors.id"), nullable=True)
    description = Column(String(500), nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)  # TOTAL: lo que se mueve en efectivo
    subtotal = Column(Numeric(14, 2), nullable=False, default=0)  # base gravable
    tax_rate = Column(Numeric(5, 4), nullable=False, default=0)  # 0.1600 = 16%
    tax_amount = Column(Numeric(14, 2), nullable=False, default=0)
    # R2·HU-05: por qué lleva o no IVA (TAX_TREATMENTS en app/services/taxes.py).
    tax_treatment = Column(String(20), nullable=False, default="UNCLASSIFIED", server_default="UNCLASSIFIED")
    # Retenciones: lo que NO le pagas al proveedor porque se lo entregas al SAT.
    # El proveedor cobra amount − retenciones; tú debes el resto al fisco.
    retention_isr = Column(Numeric(14, 2), nullable=False, default=0)
    retention_iva = Column(Numeric(14, 2), nullable=False, default=0)
    # Tasa sobre la base con que se calculó cada retención; nula si se capturó el importe.
    retention_isr_rate = Column(Numeric(7, 6), nullable=True)
    retention_iva_rate = Column(Numeric(7, 6), nullable=True)
    category_id = Column(String(36), ForeignKey("categories.id"), nullable=False)
    # Dimensión analítica opcional: no toca el ledger.
    project_id = Column(String(36), ForeignKey("projects.id"), nullable=True, index=True)
    financial_account_id = Column(String(36), ForeignKey("financial_accounts.id"), nullable=True)
    payment_method = Column(String(30), nullable=True)
    reference = Column(String(100), nullable=True)
    status = Column(String(20), nullable=False, default="PENDING")  # EXPENSE_STATUSES
    notes = Column(String(1000), nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    cancellation_reason = Column(String(500), nullable=True)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    # Punto 4 de La Fe: la factura (CFDI) recibida. El UUID no se repite entre
    # gastos vivos de la empresa (índice parcial en PostgreSQL y validación en
    # el servicio). El XML vive como adjunto del gasto.
    cfdi_uuid = Column(String(36), nullable=True, index=True)
    cfdi_issuer_rfc = Column(String(13), nullable=True)
    cfdi_series = Column(String(25), nullable=True)
    cfdi_folio = Column(String(40), nullable=True)
    cfdi_date = Column(DateTime(timezone=False), nullable=True)
    cfdi_total = Column(Numeric(14, 2), nullable=True)
    # Renglones vivos del gasto, en orden. `selectin`: la lista los trae en una
    # sola consulta adicional, sin N+1.
    lines = relationship(
        "ExpenseLine",
        primaryjoin="Expense.id == foreign(ExpenseLine.expense_id)",
        order_by="ExpenseLine.sort_order",
        lazy="selectin",
        viewonly=True,
    )


class ExpenseLine(Base, UUIDPKMixin, TenantMixin, AuditMixin):
    """Punto 3 de La Fe: renglón de un gasto repartido entre categorías,
    unidades o proyectos. Un gasto sin renglones funciona como siempre (una
    categoría, una unidad). Con renglones, la suma de `amount` es el total del
    gasto al centavo, y la base y el IVA de cada renglón son su parte del gasto
    (comparten la tasa y el tratamiento del gasto)."""

    __tablename__ = "expense_lines"

    expense_id = Column(String(36), ForeignKey("expenses.id"), nullable=False, index=True)
    description = Column(String(500), nullable=True)
    amount = Column(Numeric(14, 2), nullable=False)  # total del renglón, con IVA
    subtotal = Column(Numeric(14, 2), nullable=False, default=0)
    tax_amount = Column(Numeric(14, 2), nullable=False, default=0)
    category_id = Column(String(36), ForeignKey("categories.id"), nullable=False)
    business_unit_id = Column(String(36), ForeignKey("business_units.id"), nullable=True, index=True)
    project_id = Column(String(36), ForeignKey("projects.id"), nullable=True, index=True)
    sort_order = Column(Integer, nullable=False, default=0)


def _attachments_count():
    """Adjuntos vivos del gasto, como subconsulta correlacionada: la lista de
    gastos lo trae en la misma consulta (sin N+1) y sin tocar los bytes."""
    from sqlalchemy import func, select

    from app.models.attachment import Attachment

    return column_property(
        select(func.count(Attachment.id))
        .where(
            Attachment.organization_id == Expense.organization_id,
            Attachment.owner_type == "expense",
            Attachment.owner_id == Expense.id,
            Attachment.deleted_at.is_(None),
        )
        .correlate_except(Attachment)
        .scalar_subquery()
    )


Expense.attachments_count = _attachments_count()
