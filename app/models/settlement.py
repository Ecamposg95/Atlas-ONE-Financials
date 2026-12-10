from sqlalchemy import Column, Date, DateTime, ForeignKey, Numeric, String

from app.database import Base
from app.models.mixins import AuditMixin, TenantMixin, UUIDPKMixin

SETTLEMENT_STATUSES = ("ACTIVE", "CANCELLED")


class ProcessorSettlement(Base, UUIDPKMixin, TenantMixin, AuditMixin):
    """Liquidación de un procesador de pagos (NetPay deposita al banco).

    No mueve dinero por sí misma: es la cabecera de dos operaciones ya
    existentes, un traspaso procesador → banco por el neto y un gasto de
    comisión pagado desde el procesador. Cancelar la revierte con el
    mecanismo de reverso; la fila queda como CANCELLED (nunca se borra).
    """

    __tablename__ = "processor_settlements"

    processor_account_id = Column(String(36), ForeignKey("financial_accounts.id"), nullable=False, index=True)
    bank_account_id = Column(String(36), ForeignKey("financial_accounts.id"), nullable=False)
    date = Column(Date, nullable=False, index=True)
    gross_amount = Column(Numeric(14, 2), nullable=False)  # lo que cobró el procesador
    fee_amount = Column(Numeric(14, 2), nullable=False, default=0)  # su comisión
    net_amount = Column(Numeric(14, 2), nullable=False)  # lo que llegó al banco
    # Folio del depósito. Única por empresa y procesador entre liquidaciones
    # vigentes (se valida en el service: una cancelada no estorba).
    reference = Column(String(100), nullable=True, index=True)
    notes = Column(String(1000), nullable=True)
    status = Column(String(20), nullable=False, default="ACTIVE")  # SETTLEMENT_STATUSES
    transfer_group_id = Column(String(36), nullable=False, index=True)
    expense_id = Column(String(36), ForeignKey("expenses.id"), nullable=True)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    # NP4 · Liquidar contra un movimiento que ya está en el banco. Sin liga, la
    # liquidación creó su traspaso (lo de siempre). Con liga:
    #   TRANSFER: el traspaso procesador → banco ya existía; sólo se asentó la comisión.
    #   DUPLICATE_INCOME: el depósito se había capturado como venta en el banco
    #   (contada dos veces: ya estaba al bruto en el procesador). La venta se
    #   canceló con su reverso y se registró el traspaso en su lugar.
    linked_transaction_id = Column(String(36), ForeignKey("financial_transactions.id"), nullable=True, index=True)
    link_kind = Column(String(30), nullable=True)  # LINK_KINDS
    cancelled_income_id = Column(String(36), ForeignKey("incomes.id"), nullable=True)
    link_reason = Column(String(500), nullable=True)
    # Al cancelar una DUPLICATE_INCOME la venta se reemite (nunca se "descancela").
    restored_income_id = Column(String(36), ForeignKey("incomes.id"), nullable=True)


LINK_KINDS = ("TRANSFER", "DUPLICATE_INCOME")


CUTOFF_CLOSE_STATUSES = ("ACTIVE", "REVERSED")


class ProcessorCutoffClose(Base, UUIDPKMixin, TenantMixin, AuditMixin):
    """Cierre de un procesador a la fecha de corte (L3-3).

    Lo que el procesador traía al corte (ventas con tarjeta anteriores) ya está
    en la apertura de los bancos. El cierre lo cancela contra 3901 con una
    póliza fechada en el corte y un ajuste de apertura del procesador. Uno
    vigente por procesador; deshacerlo emite la póliza espejo y la fila queda
    como REVERSED (nunca se borra).
    """

    __tablename__ = "processor_cutoff_closes"

    processor_account_id = Column(String(36), ForeignKey("financial_accounts.id"), nullable=False, index=True)
    cutoff_date = Column(Date, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)  # saldo del procesador al iniciar el día del corte
    reason = Column(String(500), nullable=False)
    status = Column(String(20), nullable=False, default="ACTIVE")  # CUTOFF_CLOSE_STATUSES
    journal_entry_id = Column(String(36), ForeignKey("journal_entries.id"), nullable=False)
    transaction_id = Column(String(36), ForeignKey("financial_transactions.id"), nullable=False)
    created_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    reversed_at = Column(DateTime(timezone=True), nullable=True)
    reversed_by = Column(String(36), ForeignKey("users.id"), nullable=True)
    reversal_reason = Column(String(500), nullable=True)
    reversal_entry_id = Column(String(36), ForeignKey("journal_entries.id"), nullable=True)
