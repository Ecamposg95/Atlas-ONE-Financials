from sqlalchemy import Column, Date, ForeignKey, Numeric, String

from app.database import Base
from app.models.dimensions import BusinessUnitDimension
from app.models.mixins import AuditMixin, TenantMixin, UUIDPKMixin

TRANSACTION_TYPES = (
    "INCOME",
    "EXPENSE",
    "TRANSFER_IN",
    "TRANSFER_OUT",
    "RECEIVABLE_COLLECTION",
    "PAYABLE_PAYMENT",
    "ADJUSTMENT",
    # Ajuste que sube el saldo de un activo (o baja la deuda de una tarjeta).
    # ADJUSTMENT es el de salida: así el tipo dice la dirección, como en todo lo demás.
    "ADJUSTMENT_IN",
    # Reversos: tipos propios para que un "deshacer" no se confunda con un
    # ingreso o un gasto real en la lista de movimientos.
    "REVERSAL_IN",
    "REVERSAL_OUT",
)

# Tipos que aumentan el saldo de la cuenta financiera
INFLOW_TYPES = ("INCOME", "TRANSFER_IN", "RECEIVABLE_COLLECTION", "REVERSAL_IN", "ADJUSTMENT_IN")

# Ajuste de un saldo de apertura (domains/opening). Mueve el saldo de la cuenta
# pero no es dinero que entró o salió en el periodo: el flujo de efectivo y las
# gráficas de entradas/salidas lo excluyen, porque ya viaja en `opening_balance`.
OPENING_ADJUSTMENT_SOURCE = "opening_adjustment"

# Regularización de una cuenta de dinero contra patrimonio (L4-5): la contadora
# determina que una diferencia (p. ej. la de una cuenta de control) es de la
# apertura. Mueve el saldo, pero no es venta, gasto, depósito ni retiro: las
# gráficas de entradas/salidas la excluyen y el flujo de efectivo la muestra
# en su propio renglón («Ajustes contra patrimonio»).
EQUITY_REGULARIZATION_SOURCE = "equity_regularization"

# Cómo se movió el dinero. Normalizado (no texto libre) para poder responder
# "¿con qué gasto?" y para detectar pagos en efectivo no deducibles.
PAYMENT_METHODS = (
    "EFECTIVO",
    "TRANSFERENCIA",
    "TARJETA_DEBITO",
    "TARJETA_CREDITO",
    # Tarjeta sin distinguir débito de crédito: así agrupa Toronja lo que cae al procesador.
    "TARJETA",
    "DOMICILIACION",
    "CHEQUE",
    "PASARELA",
    "OTRO",
)


class FinancialTransaction(Base, UUIDPKMixin, TenantMixin, AuditMixin, BusinessUnitDimension):
    """Movimiento de dinero sobre una cuenta financiera.

    No es un asiento contable: la póliza correspondiente vive en el ledger
    (journal_entries) y referencia a la operación de negocio por source_type/source_id.

    `business_unit_id` es la unidad de la cuenta de dinero al momento de
    registrar; en un traspaso cada pierna lleva la de su cuenta.
    """

    __tablename__ = "financial_transactions"

    financial_account_id = Column(String(36), ForeignKey("financial_accounts.id"), nullable=False, index=True)
    transaction_type = Column(String(30), nullable=False)  # TRANSACTION_TYPES
    amount = Column(Numeric(14, 2), nullable=False)  # siempre positivo; el signo lo da el tipo
    currency = Column(String(3), nullable=False, default="MXN")
    date = Column(Date, nullable=False, index=True)
    description = Column(String(500), nullable=False)
    reference = Column(String(100), nullable=True)
    payment_method = Column(String(20), nullable=True)  # PAYMENT_METHODS
    status = Column(String(20), nullable=False, default="ACTIVE")  # ACTIVE | CANCELLED
    source_type = Column(String(50), nullable=True, index=True)
    # 64, no 36: las claves de idempotencia de procesos periódicos son
    # compuestas (`{entidad}:{AAAA-MM}`) y no caben en un UUID pelón.
    source_id = Column(String(64), nullable=True, index=True)
    transfer_group_id = Column(String(36), nullable=True, index=True)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)


def not_opening_adjustment():
    """Filtro: el movimiento no es un ajuste de apertura. `source_type` puede ser
    NULL y en SQL `NULL != 'x'` no es verdadero; sin el IS NULL esos movimientos
    desaparecerían del flujo."""
    from sqlalchemy import or_

    return or_(
        FinancialTransaction.source_type.is_(None),
        FinancialTransaction.source_type != OPENING_ADJUSTMENT_SOURCE,
    )


def not_balance_adjustment():
    """Filtro para entradas y salidas: ni ajuste de apertura ni regularización
    contra patrimonio. Para reconstruir saldos se usa `not_opening_adjustment`
    (la regularización sí es un cambio del saldo en su fecha)."""
    from sqlalchemy import or_

    return or_(
        FinancialTransaction.source_type.is_(None),
        FinancialTransaction.source_type.notin_((OPENING_ADJUSTMENT_SOURCE, EQUITY_REGULARIZATION_SOURCE)),
    )
