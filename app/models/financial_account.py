from sqlalchemy import Boolean, Column, ForeignKey, Integer, Numeric, String, and_, true

from app.database import Base
from app.models.dimensions import BusinessUnitDimension
from app.models.mixins import AuditMixin, SoftDeleteMixin, TenantMixin, UUIDPKMixin

FINANCIAL_ACCOUNT_TYPES = ("CASH", "BANK", "CREDIT_CARD", "PROCESSOR", "OTHER")

# La naturaleza decide TODO: cómo se mueve el saldo y en qué cuenta contable vive.
# Una tarjeta de crédito no guarda tu dinero: registra lo que debes.
ASSET_ACCOUNT_TYPES = ("CASH", "BANK", "PROCESSOR", "OTHER")
LIABILITY_ACCOUNT_TYPES = ("CREDIT_CARD",)

# Disponible es lo que puedes gastar hoy. Un procesador de pagos (NetPay,
# Mercado Pago) es activo tuyo, pero el dinero llega al banco días después y
# menos comisión: está en tránsito, y el tablero lo muestra aparte.
AVAILABLE_ACCOUNT_TYPES = ("CASH", "BANK", "OTHER")
IN_TRANSIT_ACCOUNT_TYPES = ("PROCESSOR",)


def is_liability(account_type: str) -> bool:
    return account_type in LIABILITY_ACCOUNT_TYPES


def is_available(account_type: str, counts_as_available: bool = True) -> bool:
    return account_type in AVAILABLE_ACCOUNT_TYPES and counts_as_available is not False


def is_control(account) -> bool:
    """Cuenta de control (puente, por identificar): activo en los libros, no dinero gastable (L3-4)."""
    return account.type in AVAILABLE_ACCOUNT_TYPES and account.counts_as_available is False


class FinancialAccount(Base, UUIDPKMixin, TenantMixin, AuditMixin, SoftDeleteMixin, BusinessUnitDimension):
    """Dónde existe el dinero (Caja, BBVA Operativa, AMEX, NetPay...).

    current_balance SOLO se modifica vía app/services/transactions.py
    (lock → refresh → re-check). Nunca asignarlo directamente.

    `business_unit_id`: la caja de Morelos pertenece a Morelos. Las operaciones
    pagadas desde esta cuenta heredan su unidad cuando no traen una propia.
    """

    __tablename__ = "financial_accounts"

    name = Column(String(255), nullable=False)
    type = Column(String(20), nullable=False)  # FINANCIAL_ACCOUNT_TYPES
    currency = Column(String(3), nullable=False, default="MXN")
    opening_balance = Column(Numeric(14, 2), nullable=False, default=0)
    current_balance = Column(Numeric(14, 2), nullable=False, default=0)
    institution = Column(String(100), nullable=True)
    last_four = Column(String(4), nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    # Sólo para tarjetas: el límite permite calcular el crédito disponible.
    credit_limit = Column(Numeric(14, 2), nullable=True)
    # Sólo para procesadores: la comisión pactada (0.0350 = 3.5 %), en cuántos
    # días deposita y a qué banco. La tasa se guarda para validar después
    # (HU-15); hoy no calcula nada.
    fee_rate = Column(Numeric(6, 4), nullable=True)
    settlement_days = Column(Integer, nullable=True)
    settlement_account_id = Column(String(36), ForeignKey("financial_accounts.id"), nullable=True)
    # IVA de la comisión por omisión al liquidar (0, 0.08 o 0.16): según el
    # comprobante del procesador. 0 = «sin desglose», todo a 5910 como antes.
    fee_tax_rate = Column(Numeric(5, 4), nullable=False, default=0, server_default="0")
    # Apertura ajustable: si el saldo inicial ya se confirmó con un documento
    # (PROVISIONAL / CONFIRMED, null = nunca revisado) y de dónde sale la cifra
    # ("Estado de cuenta oct-2026", "Pendiente"). `opening_balance` sólo cambia
    # junto con un movimiento de ajuste fechado en el corte (domains/opening).
    opening_status = Column(String(20), nullable=True)
    opening_note = Column(String(255), nullable=True)
    # L3-4 · Cuenta de control: una cuenta puente («Diferencias de efectivo por
    # identificar») sigue en la balanza y el balance, pero no es dinero que se
    # pueda gastar. En false sale del Disponible y se muestra aparte.
    counts_as_available = Column(Boolean, nullable=False, default=True, server_default=true())


def available_condition():
    """Filtro SQL de lo que suma al Disponible: efectivo, bancos y otros, sin cuentas de control."""
    return and_(
        FinancialAccount.type.in_(AVAILABLE_ACCOUNT_TYPES),
        FinancialAccount.counts_as_available.is_(True),
    )


def control_condition():
    """Filtro SQL de las cuentas de control (fuera del Disponible)."""
    return and_(
        FinancialAccount.type.in_(AVAILABLE_ACCOUNT_TYPES),
        FinancialAccount.counts_as_available.is_(False),
    )
