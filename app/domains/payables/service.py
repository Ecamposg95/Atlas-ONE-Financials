from __future__ import annotations

from datetime import date as date_type
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.events import event_bus
from app.models.accounting import JournalEntry
from app.models.agent import AgentProposal
from app.models.category import Category
from app.models.contact import Vendor
from app.models.payable import Payable
from app.domains.income.service import resolve_tax, validate_project
from app.domains.periods.service import assert_month_open
from app.services.accounting.engine import _quantize
from app.services.taxes import proportional_tax, split_total
from app.services.accounting.rules import (
    payable_created_entry,
    payable_payment_entry,
)
from app.services.change_log import record_change, snapshot
from app.models.transaction import FinancialTransaction
from app.services.accounting.coa import CODE_ACCOUNTS_PAYABLE, CODE_OPENING_BRIDGE, CODE_VAT_CREDITABLE_PAID
from app.services.reversals import (
    assert_correctable,
    assert_original_months_open,
    entry_is_reversed,
    entry_line_total,
    live_source_entries,
    record_reissue,
    reverse_for_edit,
    reverse_operation,
    reverse_settlement,
    reversed_movement_ids,
    settlement_entry,
    settlement_rows,
)
from app.services.operation_dates import WHEN_IT_HAPPENS_HINT, assert_not_future, company_today
from app.services.dimensions import inherit_business_unit, tag_entry, validate_dimensions
from app.services.transactions import account_ledger_code, record_transaction


def _validate_category(db: Session, org_id: str, category_id: str) -> Category:
    category = (
        db.query(Category)
        .filter(
            Category.id == category_id,
            Category.organization_id == org_id,
            Category.kind == "EXPENSE",
            Category.active.is_(True),
        )
        .first()
    )
    if category is None:
        raise ValueError("La categoría de gasto no es válida.")
    return category


def _validate_vendor(db: Session, org_id: str, vendor_id: str) -> None:
    exists = (
        db.query(Vendor.id)
        .filter(
            Vendor.id == vendor_id,
            Vendor.organization_id == org_id,
            Vendor.deleted_at.is_(None),
        )
        .first()
    )
    if exists is None:
        raise ValueError("El proveedor no existe.")


def create_payable(db: Session, org_id: str, payload, created_by: str) -> Payable:
    payable = build_payable(db, org_id, payload, created_by)
    db.commit()
    db.refresh(payable)
    return payable


def build_payable(
    db: Session,
    org_id: str,
    payload,
    created_by: str,
    *,
    reference: str | None = None,
    opening_date: date_type | None = None,
) -> Payable:
    """Registra la cuenta y su devengo sin commit (lo usa también el importador).

    `opening_date`: la deuda nació antes de la fecha de corte (R3-07). El gasto
    ya quedó en los meses previos al sistema, así que la póliza va fechada en el
    corte y carga la cuenta puente de apertura (3901) en lugar del gasto: la
    deuda entra al balance sin pasar por resultados.
    """
    category = _validate_category(db, org_id, payload.category_id)
    _validate_vendor(db, org_id, payload.vendor_id)
    validate_dimensions(db, org_id, payload.business_unit_id, payload.fiscal_entity_id)
    validate_project(db, org_id, getattr(payload, "project_id", None))
    issue_date = payload.date or date.today()

    tax = resolve_tax(db, org_id, payload)
    payable = Payable(
        organization_id=org_id,
        vendor_id=payload.vendor_id,
        description=payload.description.strip(),
        amount=tax.total,
        subtotal=tax.subtotal,
        tax_rate=tax.tax_rate,
        tax_amount=tax.tax_amount,
        tax_treatment=tax.tax_treatment,
        date=issue_date,
        due_date=payload.due_date,
        category_id=payload.category_id,
        project_id=payload.project_id,
        business_unit_id=payload.business_unit_id,
        fiscal_entity_id=payload.fiscal_entity_id,
        notes=payload.notes,
        reference=reference,
        created_by=created_by,
    )
    db.add(payable)
    db.flush()

    # Devengo: el gasto se reconoce al registrar el compromiso (task pack §18).
    # Anterior al corte: contra la cuenta puente de apertura, en la fecha de corte.
    entry = payable_created_entry(
        db,
        org_id,
        description=payable.description,
        amount=Decimal(payable.amount),
        date=opening_date or issue_date,
        expense_account_code=CODE_OPENING_BRIDGE if opening_date else category.account_code,
        source_id=payable.id,
        created_by=created_by,
        tax_amount=Decimal(payable.tax_amount),
    )
    tag_entry(entry, payable.business_unit_id, payable.fiscal_entity_id)
    event_bus.publish("payable.created", {"payable_id": payable.id, "organization_id": org_id})
    record_change(db, org_id, payable, "CREATE", created_by)
    db.flush()
    return payable


def lock_payable(db: Session, org_id: str, payable_id: str) -> Payable:
    """La cuenta con su fila bloqueada hasta el commit, con los valores de la base."""
    payable = (
        db.query(Payable)
        .filter(Payable.id == payable_id, Payable.organization_id == org_id)
        .populate_existing()
        # Sólo su fila: el modelo carga relaciones con outer join y PostgreSQL no bloquea ese lado.
        .with_for_update(of=Payable)
        .first()
    )
    if payable is None:
        raise ValueError("La cuenta por pagar ya no existe.")
    return payable


def reserved_for_approval(db: Session, org_id: str, payable_id: str) -> Decimal:
    """Lo que ya espera autorización para pagar esta cuenta."""
    proposals = (
        db.query(AgentProposal.payload)
        .filter(
            AgentProposal.organization_id == org_id,
            AgentProposal.kind == "PAYABLE_PAYMENT",
            AgentProposal.status == "PROPOSED",
        )
        .all()
    )
    total = Decimal("0")
    for (payload,) in proposals:
        if (payload or {}).get("payable_id") == payable_id:
            total += Decimal(str(payload.get("amount") or 0))
    return total


def ensure_payment_fits(db: Session, org_id: str, payable: Payable, amount: Decimal) -> None:
    """Antes de registrar o de mandar a autorización: el pago cabe en el saldo
    que no está apartado por otra autorización pendiente."""
    if payable.status == "CANCELLED":
        raise ValueError("No puedes pagar una cuenta cancelada.")
    if payable.status == "PAID":
        raise ValueError("Esta cuenta ya está pagada por completo.")
    balance = Decimal(payable.amount) - Decimal(payable.amount_paid)
    reserved = reserved_for_approval(db, org_id, payable.id)
    available = balance - reserved
    if _quantize(amount) <= available:
        return
    if reserved > 0:
        raise ValueError(
            f"Ya hay ${reserved:,.2f} de esta cuenta esperando autorización; "
            f"lo disponible para pagar es ${max(available, Decimal('0')):,.2f}."
        )
    raise ValueError(f"El pago excede el saldo pendiente (${balance:,.2f}).")


def pay_payable(
    db: Session,
    org_id: str,
    payable: Payable,
    amount: Decimal,
    financial_account_id: str,
    payment_date: date_type | None,
    user_id: str,
) -> Payable:
    # Bloquea la fila y la relee: dos pagos simultáneos no pasan ambos la
    # validación de saldo con la misma foto vieja.
    payable = lock_payable(db, org_id, payable.id)
    if payable.status == "CANCELLED":
        raise ValueError("No puedes pagar una cuenta cancelada.")
    if payable.status == "PAID":
        raise ValueError("Esta cuenta ya está pagada por completo.")

    amount = _quantize(amount)
    before = snapshot(payable)
    balance = Decimal(payable.amount) - Decimal(payable.amount_paid)
    if amount > balance:
        raise ValueError(f"El pago excede el saldo pendiente (${balance}).")

    # Sin fecha, hoy de la empresa: el del servidor (UTC) ya es mañana por la noche.
    when = payment_date or company_today(db, org_id)
    assert_not_future(db, org_id, when, WHEN_IT_HAPPENS_HINT)
    remaining_tax = Decimal(payable.tax_amount) - Decimal(payable.tax_paid)
    tax_now = proportional_tax(
        Decimal(payable.tax_amount), amount, Decimal(payable.amount), remaining_tax
    )
    if Decimal(payable.amount_paid) + amount >= Decimal(payable.amount):
        tax_now = _quantize(remaining_tax)
    record_transaction(
        db,
        organization_id=org_id,
        financial_account_id=financial_account_id,
        transaction_type="PAYABLE_PAYMENT",
        amount=amount,
        date=when,
        description=f"Pago: {payable.description}",
        source_type="payable",
        source_id=payable.id,
        created_by=user_id,
    )
    entry = payable_payment_entry(
        db,
        org_id,
        description=f"Pago: {payable.description}",
        amount=amount,
        date=when,
        source_id=payable.id,
        created_by=user_id,
        cash_account_code=account_ledger_code(db, org_id, financial_account_id),
        tax_amount=tax_now,
    )
    # El pago es de la misma unidad que la cuenta por pagar; si ésta no trae,
    # de la cuenta con la que se pagó.
    tag_entry(
        entry,
        inherit_business_unit(db, org_id, payable.business_unit_id, financial_account_id),
        payable.fiscal_entity_id,
    )
    payable.amount_paid = Decimal(payable.amount_paid) + amount
    payable.tax_paid = Decimal(payable.tax_paid) + tax_now
    payable.status = "PAID" if payable.amount_paid >= Decimal(payable.amount) else "PARTIAL"
    if payable.status == "PAID":
        event_bus.publish("payable.paid", {"payable_id": payable.id, "organization_id": org_id})
    record_change(
        db,
        org_id,
        payable,
        "PAY",
        user_id,
        before=before,
        after={**snapshot(payable), "payment_account_id": financial_account_id, "payment_date": when},
    )
    db.commit()
    db.refresh(payable)
    return payable


def cancel_payable(
    db: Session,
    org_id: str,
    payable: Payable,
    user_id: str,
    reason: str | None,
    on_original_date: bool = False,
) -> Payable:
    """Revierte lo vivo de la cuenta (registro y pagos no revertidos) y la cancela.

    `on_original_date` (R3-04): cada póliza y movimiento se revierte en su
    propia fecha, en el mes donde ocurrió; esos meses deben estar abiertos. Si
    no, el reverso va con la fecha de hoy de la empresa. Tras una corrección
    sólo se revierte el registro reemitido, nunca el ya revertido."""
    payable = lock_payable(db, org_id, payable.id)
    if payable.status == "CANCELLED":
        raise ValueError("Esta cuenta ya está cancelada.")
    if on_original_date:
        assert_original_months_open(db, org_id, "payable", payable.id)
    before = snapshot(payable)
    # Con pagos hay que revertir también cada pago y devolver el dinero a su cuenta.
    paid = Decimal(payable.amount_paid) > 0
    word = "Reverso" if paid else "Cancelación"
    if live_source_entries(db, org_id, "payable", payable.id) or paid:
        reverse_operation(
            db,
            org_id,
            source_type="payable",
            source_id=payable.id,
            description=f"{word}: {payable.description}",
            date=None if on_original_date else company_today(db, org_id),
            user_id=user_id,
        )
    payable.status = "CANCELLED"
    payable.cancelled_at = datetime.now(timezone.utc)
    payable.cancelled_by = user_id
    payable.cancellation_reason = reason
    record_change(db, org_id, payable, "CANCEL", user_id, before=before, after=snapshot(payable), reason=reason)
    db.commit()
    db.refresh(payable)
    return payable


# R3-04 (G4): lo que reemite el registro (devengo) y lo que sólo cambia datos.
REPOST_FIELDS = ("amount", "date")
PLAIN_FIELDS = ("due_date", "vendor_id", "description", "reference", "notes")
# Lo que describe la operación del mes y por eso respeta su cierre. El
# vencimiento no: renegociar cuándo se paga no cambia lo declarado.
CLOSED_MONTH_FIELDS = ("vendor_id", "description", "reference", "notes")


def _is_accrual(entry: JournalEntry) -> bool:
    """La póliza del registro: Diario. Los pagos son Egreso."""
    return entry.kind == "DIARIO"


def update_payable(
    db: Session, org_id: str, payable_id: str, changes: dict, user_id: str, reason: str | None
) -> Payable:
    """Corrige una cuenta por pagar (R3-04).

    Monto o fecha: con motivo, revierte el registro vivo con su fecha original
    y lo reemite con los datos nuevos (folio del mes de la fecha nueva). Los
    pagos y su dinero no se tocan; el saldo se recalcula. Lo demás sólo cambia
    el dato. Todo queda en la bitácora. Una sola transacción."""
    payable = lock_payable(db, org_id, payable_id)
    if payable.status == "CANCELLED":
        raise ValueError("Una cuenta cancelada no se edita.")
    reason = (reason or "").strip() or None
    changes = {key: value for key, value in changes.items() if key in REPOST_FIELDS + PLAIN_FIELDS}
    if changes.get("description") is not None:
        changes["description"] = changes["description"].strip()
        if not changes["description"]:
            raise ValueError("El concepto no puede quedar vacío.")
    for field in ("amount", "date", "due_date", "vendor_id", "description"):
        if field in changes and changes[field] is None:
            raise ValueError("Ese dato no se puede dejar vacío.")
    if "amount" in changes:
        changes["amount"] = _quantize(changes["amount"])
    reposting = any(field in changes and changes[field] != getattr(payable, field) for field in REPOST_FIELDS)
    if reposting and (not reason or len(reason) < 3):
        raise ValueError("Explica el motivo de la corrección: queda en el historial.")
    if changes.get("vendor_id") and changes["vendor_id"] != payable.vendor_id:
        _validate_vendor(db, org_id, changes["vendor_id"])

    if any(
        field in changes and changes[field] != getattr(payable, field) for field in CLOSED_MONTH_FIELDS
    ):
        # Sin póliza no hay candado del motor: el mes cerrado se respeta aquí.
        assert_month_open(db, org_id, payable.date, "corregir esta cuenta por pagar")
    before = snapshot(payable)
    if reposting:
        _repost_accrual(db, org_id, payable, changes, user_id, reason)
    for field in PLAIN_FIELDS:
        if field in changes:
            setattr(payable, field, changes[field])
    record_change(db, org_id, payable, "UPDATE", user_id, before=before, after=snapshot(payable), reason=reason)
    db.commit()
    db.refresh(payable)
    return payable


def _repost_accrual(
    db: Session, org_id: str, payable: Payable, changes: dict, user_id: str, reason: str | None
) -> None:
    """Reverso del registro en su fecha y registro nuevo. No hace commit."""
    if Decimal(payable.retention_isr) > 0 or Decimal(payable.retention_iva) > 0:
        raise ValueError("Esta cuenta tiene retenciones: su monto y fecha todavía no se corrigen aquí.")
    amount_paid = Decimal(payable.amount_paid)
    new_amount = changes.get("amount", Decimal(payable.amount))
    new_date = changes.get("date", payable.date)
    if new_amount < amount_paid:
        raise ValueError(
            f"El monto no puede ser menor a lo ya pagado (${amount_paid:,.2f}). "
            "Si sobra un pago, reviértelo primero."
        )
    reserved = reserved_for_approval(db, org_id, payable.id)
    if reserved > 0 and new_amount < amount_paid + reserved:
        raise ValueError(
            f"Hay ${reserved:,.2f} de esta cuenta esperando autorización: "
            f"el monto no puede bajar de ${amount_paid + reserved:,.2f}."
        )

    tax = split_total(new_amount, Decimal(payable.tax_rate))
    subtotal, tax_amount = tax.subtotal, tax.tax_amount
    tax_paid = Decimal(payable.tax_paid)
    if new_amount == amount_paid:
        # Saldada: el IVA es el que ya se acreditó con los pagos; nada queda pendiente.
        tax_amount = tax_paid
        subtotal = new_amount - tax_paid
    elif tax_amount < tax_paid:
        raise ValueError("Con ese monto el IVA quedaría debajo del ya acreditado en los pagos.")

    category = db.get(Category, payable.category_id)
    if category is None or category.organization_id != org_id:
        raise ValueError("La categoría de la cuenta no existe.")
    live = [entry for entry in live_source_entries(db, org_id, "payable", payable.id) if _is_accrual(entry)]
    assert_correctable(
        db,
        org_id,
        source_type="payable",
        source_id=payable.id,
        new_date=new_date,
        entries=_is_accrual,
        movements=lambda _movement: False,
        future_hint="Registra la cuenta el día que la recibas.",
    )
    reverse_for_edit(
        db,
        org_id,
        source_type="payable",
        source_id=payable.id,
        description=f"Corrección: {payable.description}",
        user_id=user_id,
        entries=_is_accrual,
        movements=lambda _movement: False,
        reason=reason,
    )
    payable.amount = new_amount
    payable.subtotal = subtotal
    payable.tax_amount = tax_amount
    payable.date = new_date
    payable.status = "PAID" if amount_paid >= new_amount else ("PARTIAL" if amount_paid > 0 else "OPEN")
    description = (changes.get("description") or payable.description)
    db.flush()
    entry = payable_created_entry(
        db,
        org_id,
        description=description,
        amount=new_amount,
        date=new_date,
        expense_account_code=category.account_code,
        source_id=payable.id,
        created_by=user_id,
        tax_amount=tax_amount,
    )
    tag_entry(entry, payable.business_unit_id, payable.fiscal_entity_id)
    record_reissue(db, org_id, entry, live[0] if live else None, user_id, reason)


def list_payments(db: Session, org_id: str, payable: Payable) -> list[dict]:
    """Los pagos de la cuenta, cada uno con si ya se revirtió y cuándo."""
    movements = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == org_id,
            FinancialTransaction.source_type == "payable",
            FinancialTransaction.source_id == payable.id,
            FinancialTransaction.transaction_type == "PAYABLE_PAYMENT",
        )
        .order_by(FinancialTransaction.date, FinancialTransaction.created_at)
        .all()
    )
    return settlement_rows(db, org_id, movements)


def reverse_payment(
    db: Session, org_id: str, payable_id: str, payment_id: str, user_id: str, reason: str
) -> Payable:
    """Revierte UN pago (R2·HU-02.a): vuelve el dinero a su cuenta, la deuda
    sube otra vez y la cuenta recalcula su estado. El resto de los pagos y el
    registro de la cuenta quedan como estaban.

    Como la cancelación, el reverso se fecha hoy (de la empresa): si el mes
    del pago ya se cerró, la corrección entra al mes en curso; si el mes en
    curso está cerrado, la póliza no entra y no pasa nada.
    """
    payable = lock_payable(db, org_id, payable_id)
    if payable.status == "CANCELLED":
        raise ValueError("Esta cuenta está cancelada: sus pagos ya se revirtieron.")
    movement = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.id == payment_id,
            FinancialTransaction.organization_id == org_id,
            FinancialTransaction.source_type == "payable",
            FinancialTransaction.source_id == payable.id,
            FinancialTransaction.transaction_type == "PAYABLE_PAYMENT",
        )
        .first()
    )
    if movement is None:
        raise LookupError("Ese pago no existe en esta cuenta.")
    if reversed_movement_ids(db, org_id, [movement.id]):
        raise ValueError("Este pago ya fue revertido.")
    entry = settlement_entry(
        db, org_id, movement, kind="EGRESO", control_code=CODE_ACCOUNTS_PAYABLE, control_side="debit"
    )
    if entry is None or entry_is_reversed(db, org_id, entry):
        raise ValueError("No encontré la póliza de este pago; pide a contabilidad que la revise.")

    amount = Decimal(movement.amount)
    tax_back = entry_line_total(db, entry, CODE_VAT_CREDITABLE_PAID, "debit")
    before = snapshot(payable)
    text = f"Reverso de pago: {payable.description} · Motivo: {reason.strip()}"[:500]
    reverse_settlement(
        db, org_id, movement, entry, description=text, date=company_today(db, org_id), user_id=user_id
    )
    payable.amount_paid = _quantize(Decimal(payable.amount_paid) - amount)
    payable.tax_paid = _quantize(max(Decimal(payable.tax_paid) - tax_back, Decimal("0")))
    # Vencida no se guarda: se calcula con la fecha de la empresa al leer.
    payable.status = "PARTIAL" if payable.amount_paid > 0 else "OPEN"
    record_change(
        db,
        org_id,
        payable,
        "REVERSE",
        user_id,
        before=before,
        after={**snapshot(payable), "payment_account_id": movement.financial_account_id, "payment_date": movement.date},
        reason=reason,
    )
    db.commit()
    db.refresh(payable)
    return payable
