from decimal import Decimal

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint

from app.database import Base
from app.models.mixins import AuditMixin, TenantMixin, UUIDPKMixin

LOAN_STATUSES = ("ACTIVE", "PAID", "CANCELLED")
# Tratamiento configurable por préstamo (L4-7): la contadora decide; ninguno se
# supone. NONE deja el préstamo como funcionaba antes.
INTEREST_VAT_MODES = ("NONE", "ON_INTEREST")
INSURANCE_MODES = ("NONE", "EXPENSE", "PREPAID")
PAYMENT_STATUSES = ("ACTIVE", "REVERSED")


class Loan(Base, UUIDPKMixin, TenantMixin, AuditMixin):
    """Un crédito con su tabla de amortización.

    La razón de existir: el pago de un préstamo NO es todo gasto. La mayor parte
    reduce la deuda (2300) y sólo los intereses son gasto (5900). Sin separarlos,
    un crédito distorsiona el resultado del mes y el patrimonio nunca cuadra.
    """

    __tablename__ = "loans"

    lender = Column(String(200), nullable=False)
    description = Column(String(500), nullable=False)
    principal = Column(Numeric(14, 2), nullable=False)  # monto original
    outstanding = Column(Numeric(14, 2), nullable=False)  # capital que aún debes
    # Tasa ANUAL en decimal: 0.2400 = 24%. La mensual se deriva al calcular.
    annual_rate = Column(Numeric(6, 4), nullable=False, default=0)
    term_months = Column(Integer, nullable=False)
    start_date = Column(Date, nullable=False)
    payment_day = Column(Integer, nullable=False, default=1)
    # Dónde entró el dinero prestado.
    financial_account_id = Column(
        String(36), ForeignKey("financial_accounts.id"), nullable=True, index=True
    )
    status = Column(String(20), nullable=False, default="ACTIVE")
    notes = Column(String(1000), nullable=True)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    # L4-7: datos del contrato y tratamiento de IVA y seguro.
    contract_folio = Column(String(100), nullable=True)
    interest_vat_mode = Column(String(20), nullable=False, default="NONE", server_default="NONE")
    interest_vat_rate = Column(Numeric(5, 4), nullable=False, default=Decimal("0.16"), server_default="0.16")
    insurance_mode = Column(String(20), nullable=False, default="NONE", server_default="NONE")
    # Seguro que se cobra con cada cuota (sugerido; el pago puede traer otro).
    insurance_amount = Column(Numeric(14, 2), nullable=False, default=Decimal("0"), server_default="0")
    cancel_reason = Column(String(500), nullable=True)


class LoanPayment(Base, UUIDPKMixin, TenantMixin, AuditMixin):
    """Un pago del crédito, ya partido en capital e intereses."""

    __tablename__ = "loan_payments"

    loan_id = Column(String(36), ForeignKey("loans.id"), nullable=False, index=True)
    date = Column(Date, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)  # lo que sale del banco
    principal_part = Column(Numeric(14, 2), nullable=False)
    interest_part = Column(Numeric(14, 2), nullable=False)
    financial_account_id = Column(
        String(36), ForeignKey("financial_accounts.id"), nullable=False, index=True
    )
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    # L4-7: desglose completo de la cuota. `amount` = capital + interés + IVA + seguro.
    installment_number = Column(Integer, nullable=True)
    interest_vat = Column(Numeric(14, 2), nullable=False, default=Decimal("0"), server_default="0")
    insurance = Column(Numeric(14, 2), nullable=False, default=Decimal("0"), server_default="0")
    # Seguro a gasto o a pago anticipado, según el préstamo al momento del pago.
    insurance_mode = Column(String(20), nullable=False, default="NONE", server_default="NONE")
    status = Column(String(20), nullable=False, default="ACTIVE", server_default="ACTIVE")
    reversed_at = Column(DateTime(timezone=True), nullable=True)
    reversed_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    reversal_reason = Column(String(500), nullable=True)


class LoanInsuranceAccrual(Base, UUIDPKMixin, TenantMixin, AuditMixin):
    """Devengo mensual del seguro pagado por anticipado (1350 → 5920).

    Uno por préstamo y mes: repetir la acción no duplica el gasto.
    """

    __tablename__ = "loan_insurance_accruals"
    __table_args__ = (UniqueConstraint("loan_id", "year", "month", name="uq_loan_insurance_accrual_month"),)

    loan_id = Column(String(36), ForeignKey("loans.id"), nullable=False, index=True)
    year = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)
    journal_entry_id = Column(String(36), ForeignKey("journal_entries.id"), nullable=False)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)
