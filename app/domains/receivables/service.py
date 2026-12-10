from __future__ import annotations

from datetime import date as date_type
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.events import event_bus
from app.domains.fiscal_mx.service import OPERATION_FIELDS, check_operation
from app.models.accounting import JournalEntry
from app.models.category import Category
from app.models.contact import Customer
from app.models.receivable import Receivable
from app.domains.income.service import resolve_tax, validate_project
from app.domains.periods.service import assert_month_open
from app.domains.fiscal_mx.documentos import rearmar_tras_correccion
from app.models.fiscal_document import FD_CANCELADO, FD_CON_UUID, ORIGEN_CXC, FiscalDocument
from app.services.accounting.engine import _quantize
from app.services.taxes import ALLOWED_RATES, proportional_tax, resolve_treatment, split_total
from app.services.accounting.rules import (
    receivable_collected_entry,
    receivable_created_entry,
    reversal_of,
)
from app.services.change_log import record_change, snapshot
from app.models.transaction import FinancialTransaction
from app.services.accounting.coa import CODE_ACCOUNTS_RECEIVABLE, CODE_VAT_CHARGED_COLLECTED
from app.services.reversals import (
    assert_correctable,
    entry_is_reversed,
    entry_line_total,
    live_source_entries,
    live_source_movements,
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
            Category.kind == "INCOME",
            Category.active.is_(True),
        )
        .first()
    )
    if category is None:
        raise ValueError("La categoría de ingreso no es válida.")
    return category


def _validate_customer(db: Session, org_id: str, customer_id: str) -> None:
    exists = (
        db.query(Customer.id)
        .filter(
            Customer.id == customer_id,
            Customer.organization_id == org_id,
            Customer.deleted_at.is_(None),
        )
        .first()
    )
    if exists is None:
        raise ValueError("El cliente no existe.")


def create_receivable(db: Session, org_id: str, payload, created_by: str) -> Receivable:
    receivable = build_receivable(db, org_id, payload, created_by)
    db.commit()
    db.refresh(receivable)
    return receivable


def build_receivable(db: Session, org_id: str, payload, created_by: str) -> Receivable:
    """Crea y contabiliza la CxC en la transacción del caller, sin commit."""
    category = _validate_category(db, org_id, payload.category_id)
    _validate_customer(db, org_id, payload.customer_id)
    validate_dimensions(db, org_id, payload.business_unit_id, payload.fiscal_entity_id)
    validate_project(db, org_id, getattr(payload, "project_id", None))
    fiscal = {field: getattr(payload, field, None) for field in OPERATION_FIELDS}
    check_operation(db, org_id, customer_id=payload.customer_id, **fiscal)
    issue_date = payload.date or date.today()

    tax = resolve_tax(db, org_id, payload)
    receivable = Receivable(
        organization_id=org_id,
        customer_id=payload.customer_id,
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
        created_by=created_by,
        **fiscal,
    )
    db.add(receivable)
    db.flush()

    # Devengo: la CxC reconoce el ingreso al emitirse (task pack §18)
    entry = receivable_created_entry(
        db,
        org_id,
        description=receivable.description,
        amount=Decimal(receivable.amount),
        date=issue_date,
        revenue_account_code=category.account_code,
        source_id=receivable.id,
        created_by=created_by,
        tax_amount=Decimal(receivable.tax_amount),
    )
    tag_entry(entry, receivable.business_unit_id, receivable.fiscal_entity_id)
    event_bus.publish("receivable.created", {"receivable_id": receivable.id, "organization_id": org_id})
    record_change(db, org_id, receivable, "CREATE", created_by)
    return receivable


def collect_receivable(
    db: Session,
    org_id: str,
    receivable: Receivable,
    amount: Decimal,
    financial_account_id: str,
    collection_date: date_type | None,
    user_id: str,
) -> Receivable:
    # Bloquea la fila y la relee: dos cobros simultáneos no pasan ambos la
    # validación de saldo con la misma foto vieja.
    locked = (
        db.query(Receivable)
        .filter(Receivable.id == receivable.id, Receivable.organization_id == org_id)
        .populate_existing()
        # Sólo su fila: el modelo carga relaciones con outer join y PostgreSQL no bloquea ese lado.
        .with_for_update(of=Receivable)
        .first()
    )
    if locked is None:
        raise ValueError("La cuenta por cobrar ya no existe.")
    receivable = locked
    if receivable.status == "CANCELLED":
        raise ValueError("No puedes cobrar una cuenta cancelada.")
    if receivable.status == "PAID":
        raise ValueError("Esta cuenta ya está cobrada por completo.")

    amount = _quantize(amount)
    before = snapshot(receivable)
    balance = Decimal(receivable.amount) - Decimal(receivable.amount_paid)
    if amount > balance:
        raise ValueError(f"El cobro excede el saldo pendiente (${balance}).")

    # Sin fecha, hoy de la empresa: el del servidor (UTC) ya es mañana por la noche.
    when = collection_date or company_today(db, org_id)
    assert_not_future(db, org_id, when, WHEN_IT_HAPPENS_HINT)
    # IVA que aún no se ha trasladado a "cobrado" para esta cuenta.
    remaining_tax = Decimal(receivable.tax_amount) - Decimal(receivable.tax_collected)
    tax_now = proportional_tax(
        Decimal(receivable.tax_amount), amount, Decimal(receivable.amount), remaining_tax
    )
    if Decimal(receivable.amount_paid) + amount >= Decimal(receivable.amount):
        tax_now = _quantize(remaining_tax)
    record_transaction(
        db,
        organization_id=org_id,
        financial_account_id=financial_account_id,
        transaction_type="RECEIVABLE_COLLECTION",
        amount=amount,
        date=when,
        description=f"Cobro: {receivable.description}",
        source_type="receivable",
        source_id=receivable.id,
        created_by=user_id,
    )
    entry = receivable_collected_entry(
        db,
        org_id,
        description=f"Cobro: {receivable.description}",
        amount=amount,
        date=when,
        source_id=receivable.id,
        created_by=user_id,
        cash_account_code=account_ledger_code(db, org_id, financial_account_id),
        tax_amount=tax_now,
    )
    # El cobro es de la misma unidad que la cuenta por cobrar; si ésta no trae,
    # de la caja donde entró el dinero.
    tag_entry(
        entry,
        inherit_business_unit(db, org_id, receivable.business_unit_id, financial_account_id),
        receivable.fiscal_entity_id,
    )
    receivable.amount_paid = Decimal(receivable.amount_paid) + amount
    receivable.tax_collected = Decimal(receivable.tax_collected) + tax_now
    receivable.status = "PAID" if receivable.amount_paid >= Decimal(receivable.amount) else "PARTIAL"
    if receivable.status == "PAID":
        event_bus.publish("receivable.paid", {"receivable_id": receivable.id, "organization_id": org_id})
    record_change(
        db,
        org_id,
        receivable,
        "PAY",
        user_id,
        before=before,
        after={**snapshot(receivable), "payment_account_id": financial_account_id, "payment_date": when},
    )
    db.commit()
    db.refresh(receivable)
    return receivable


def cancel_receivable(db: Session, org_id: str, receivable: Receivable, user_id: str, reason: str | None) -> Receivable:
    if receivable.status == "CANCELLED":
        raise ValueError("Esta cuenta ya está cancelada.")
    before = snapshot(receivable)
    # Con cobros registrados no basta cancelar: hay que revertir la póliza del
    # registro Y la de cada cobro, y devolver el dinero a su cuenta.
    if Decimal(receivable.amount_paid) > 0:
        reverse_operation(
            db,
            org_id,
            source_type="receivable",
            source_id=receivable.id,
            description=f"Reverso: {receivable.description}",
            date=date.today(),
            user_id=user_id,
        )
        receivable.status = "CANCELLED"
        receivable.cancelled_at = datetime.now(timezone.utc)
        receivable.cancelled_by = user_id
        receivable.cancellation_reason = reason
        record_change(db, org_id, receivable, "CANCEL", user_id, before=before, after=snapshot(receivable), reason=reason)
        db.commit()
        db.refresh(receivable)
        return receivable

    original = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == org_id,
            JournalEntry.source_type == "receivable",
            JournalEntry.source_id == receivable.id,
        )
        .order_by(JournalEntry.created_at)
        .first()
    )
    if original is not None:
        mirror = reversal_of(
            db,
            org_id,
            original,
            description=f"Cancelación: {receivable.description}",
            date=date.today(),
            created_by=user_id,
        )
        tag_entry(mirror, original.business_unit_id, original.fiscal_entity_id)
    receivable.status = "CANCELLED"
    receivable.cancelled_at = datetime.now(timezone.utc)
    receivable.cancelled_by = user_id
    receivable.cancellation_reason = reason
    record_change(db, org_id, receivable, "CANCEL", user_id, before=before, after=snapshot(receivable), reason=reason)
    db.commit()
    db.refresh(receivable)
    return receivable


def update_receivable_fiscal(db: Session, org_id: str, receivable: Receivable, changes: dict, user_id: str) -> Receivable:
    """Uso de CFDI, forma y método de pago. No tocan el libro: editables en cualquier estado."""
    fiscal = {field: changes.get(field, getattr(receivable, field)) for field in OPERATION_FIELDS}
    check_operation(db, org_id, customer_id=receivable.customer_id, **fiscal)
    before = snapshot(receivable)
    for field, value in fiscal.items():
        setattr(receivable, field, value)
    record_change(db, org_id, receivable, "UPDATE", user_id, before=before, after=snapshot(receivable))
    db.commit()
    db.refresh(receivable)
    return receivable


# --- G6a: corregir una cuenta por cobrar (L3-1, L3-7) -------------------------

# Lo que reemite el devengo y lo que sólo cambia el dato.
REPOST_FIELDS = ("amount", "date", "tax_rate")
PLAIN_FIELDS = ("customer_id", "description", "due_date", "notes")
# Lo que describe la operación del mes y por eso respeta su cierre. El
# vencimiento no: renegociar cuándo se cobra no cambia lo declarado.
CLOSED_MONTH_FIELDS = ("customer_id", "description", "notes")
# Con un CFDI timbrado vigente, lo que el comprobante ya dice no se cambia aquí.
STAMPED_LOCKED = ("amount", "tax_rate", "customer_id")


def _is_accrual(entry: JournalEntry) -> bool:
    """La póliza del registro: Diario. Los cobros son Ingreso."""
    return entry.kind == "DIARIO"


def has_stamped_cfdi(db: Session, org_id: str, receivable_id: str) -> bool:
    """¿La cuenta tiene un CFDI con UUID vigente ante el SAT?"""
    return (
        db.query(FiscalDocument.id)
        .filter(
            FiscalDocument.organization_id == org_id,
            FiscalDocument.origen_tipo == ORIGEN_CXC,
            FiscalDocument.origen_id == receivable_id,
            FiscalDocument.estado.in_([state for state in FD_CON_UUID if state != FD_CANCELADO]),
        )
        .first()
        is not None
    )


def lock_receivable(db: Session, org_id: str, receivable_id: str) -> Receivable:
    """Relee la fila con FOR UPDATE: una corrección y un cobro no se cruzan."""
    db.flush()
    receivable = (
        db.query(Receivable)
        .filter(Receivable.id == receivable_id, Receivable.organization_id == org_id)
        .populate_existing()
        .with_for_update(of=Receivable)
        .first()
    )
    if receivable is None:
        raise LookupError("La cuenta por cobrar no existe.")
    return receivable


def _normalize_changes(receivable: Receivable, changes: dict) -> dict:
    """Sólo lo que de verdad cambia, limpio y validado en forma."""
    clean: dict = {}
    for field in REPOST_FIELDS + PLAIN_FIELDS:
        if field not in changes:
            continue
        value = changes[field]
        if value is None and field != "notes":
            raise ValueError("Ese dato no se puede dejar vacío.")
        if field == "description":
            value = value.strip()
            if not value:
                raise ValueError("El concepto no puede quedar vacío.")
        if field == "notes" and value is not None:
            value = value.strip() or None
        if field == "amount":
            value = _quantize(value)
        if field == "tax_rate":
            value = Decimal(value)
            if value not in ALLOWED_RATES:
                raise ValueError("La tasa de IVA debe ser 16 %, 8 % o 0 %.")
            if value == Decimal(receivable.tax_rate):
                continue
        current = getattr(receivable, field)
        if field == "amount" and value == Decimal(current):
            continue
        if field != "amount" and value == current:
            continue
        clean[field] = value
    return clean


def apply_receivable_update(
    db: Session, org_id: str, receivable_id: str, changes: dict, user_id: str, reason: str | None
) -> Receivable:
    """La corrección sin commit: la usan el PATCH, la vista previa y el refechado.

    Fecha, monto o IVA: con motivo, revierten el devengo vivo en SU fecha y lo
    reemiten con los datos nuevos (folio del mes de la fecha nueva). Los cobros
    y su dinero no se tocan; el saldo se recalcula. Lo demás sólo cambia el
    dato. Los datos de CFDI siguen su propia validación.
    """
    receivable = lock_receivable(db, org_id, receivable_id)
    if receivable.status == "CANCELLED":
        raise ValueError("Una cuenta cancelada no se corrige.")
    reason = (reason or "").strip() or None
    fiscal_changes = {field: changes[field] for field in OPERATION_FIELDS if field in changes}
    clean = _normalize_changes(receivable, changes)
    reposting = any(field in clean for field in REPOST_FIELDS)
    if reposting and (not reason or len(reason) < 3):
        raise ValueError("Explica el motivo de la corrección: queda en el historial.")
    if any(field in clean for field in STAMPED_LOCKED) and has_stamped_cfdi(db, org_id, receivable.id):
        raise ValueError(
            "Esta cuenta tiene un CFDI timbrado: su monto, IVA y cliente no se cambian aquí. "
            "Cancela el CFDI y emite uno nuevo."
        )
    if clean.get("customer_id"):
        _validate_customer(db, org_id, clean["customer_id"])
    if any(field in clean for field in CLOSED_MONTH_FIELDS):
        # Sin póliza no hay candado del motor: el mes cerrado se respeta aquí.
        assert_month_open(db, org_id, receivable.date, "corregir esta cuenta por cobrar")
    before = snapshot(receivable)
    if reposting:
        _repost_accrual(db, org_id, receivable, clean, user_id, reason)
    for field in PLAIN_FIELDS:
        if field in clean:
            setattr(receivable, field, clean[field])
    if fiscal_changes or "customer_id" in clean:
        fiscal = {field: fiscal_changes.get(field, getattr(receivable, field)) for field in OPERATION_FIELDS}
        check_operation(db, org_id, customer_id=receivable.customer_id, **fiscal)
        for field, value in fiscal.items():
            setattr(receivable, field, value)
    record_change(db, org_id, receivable, "UPDATE", user_id, before=before, after=snapshot(receivable), reason=reason)
    if clean or fiscal_changes:
        # El borrador de CFDI toma los datos corregidos (monto, IVA, cliente, fecha).
        db.flush()
        rearmar_tras_correccion(db, org_id, ORIGEN_CXC, receivable.id)
    return receivable


def update_receivable(
    db: Session, org_id: str, receivable_id: str, changes: dict, user_id: str, reason: str | None
) -> Receivable:
    """Corrige una cuenta por cobrar (G6a) en una sola transacción."""
    receivable = apply_receivable_update(db, org_id, receivable_id, changes, user_id, reason)
    db.commit()
    db.refresh(receivable)
    return receivable


def _first_live_collection(db: Session, org_id: str, receivable_id: str) -> date_type | None:
    movements = [
        movement
        for movement in live_source_movements(db, org_id, "receivable", receivable_id)
        if movement.transaction_type == "RECEIVABLE_COLLECTION"
    ]
    return min((movement.date for movement in movements), default=None)


def _repost_accrual(
    db: Session, org_id: str, receivable: Receivable, changes: dict, user_id: str, reason: str | None
) -> None:
    """Reverso del devengo en su fecha y devengo nuevo. No hace commit."""
    amount_paid = Decimal(receivable.amount_paid)
    tax_collected = Decimal(receivable.tax_collected)
    new_amount = changes.get("amount", Decimal(receivable.amount))
    new_date = changes.get("date", receivable.date)
    new_rate = changes.get("tax_rate", Decimal(receivable.tax_rate))
    if new_amount <= 0:
        raise ValueError("El monto debe ser mayor a cero.")
    if new_amount < amount_paid:
        raise ValueError(
            f"El monto no puede ser menor a lo ya cobrado (${amount_paid:,.2f}). "
            "Si sobra un cobro, reviértelo primero."
        )
    if "tax_rate" in changes and amount_paid > 0:
        raise ValueError("Esta cuenta ya tiene cobros: para cambiar la tasa de IVA revierte primero los cobros.")
    first_collection = _first_live_collection(db, org_id, receivable.id)
    if first_collection is not None and new_date > first_collection:
        raise ValueError(
            f"La fecha no puede ser posterior a su primer cobro ({first_collection.strftime('%d/%m/%Y')})."
        )

    tax = split_total(new_amount, new_rate)
    subtotal, tax_amount = tax.subtotal, tax.tax_amount
    if new_amount == amount_paid:
        # Cobrada por completo: el IVA es el que ya pasó a cobrado; nada queda pendiente.
        tax_amount = tax_collected
        subtotal = new_amount - tax_collected
    elif tax_amount < tax_collected:
        raise ValueError("Con ese monto el IVA quedaría debajo del ya cobrado.")

    category = db.get(Category, receivable.category_id)
    if category is None or category.organization_id != org_id:
        raise ValueError("La categoría de la cuenta no existe.")
    live = [entry for entry in live_source_entries(db, org_id, "receivable", receivable.id) if _is_accrual(entry)]
    assert_correctable(
        db,
        org_id,
        source_type="receivable",
        source_id=receivable.id,
        new_date=new_date,
        entries=_is_accrual,
        movements=lambda _movement: False,
        future_hint="Registra la cuenta el día que la emitas.",
    )
    description = changes.get("description") or receivable.description
    reverse_for_edit(
        db,
        org_id,
        source_type="receivable",
        source_id=receivable.id,
        description=f"Corrección: {receivable.description}",
        user_id=user_id,
        entries=_is_accrual,
        movements=lambda _movement: False,
        reason=reason,
    )
    receivable.amount = new_amount
    receivable.subtotal = subtotal
    receivable.tax_amount = tax_amount
    if "tax_rate" in changes:
        receivable.tax_rate = new_rate
        receivable.tax_treatment = resolve_treatment(new_rate, None, current=receivable.tax_treatment)
    receivable.date = new_date
    receivable.status = "PAID" if amount_paid >= new_amount else ("PARTIAL" if amount_paid > 0 else "OPEN")
    db.flush()
    entry = receivable_created_entry(
        db,
        org_id,
        description=description,
        amount=new_amount,
        date=new_date,
        revenue_account_code=category.account_code,
        source_id=receivable.id,
        created_by=user_id,
        tax_amount=tax_amount,
    )
    tag_entry(entry, receivable.business_unit_id, receivable.fiscal_entity_id)
    record_reissue(db, org_id, entry, live[0] if live else None, user_id, reason)


def list_collections(db: Session, org_id: str, receivable: Receivable) -> list[dict]:
    """Los cobros de la cuenta, cada uno con si ya se revirtió y cuándo."""
    movements = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.organization_id == org_id,
            FinancialTransaction.source_type == "receivable",
            FinancialTransaction.source_id == receivable.id,
            FinancialTransaction.transaction_type == "RECEIVABLE_COLLECTION",
        )
        .order_by(FinancialTransaction.date, FinancialTransaction.created_at)
        .all()
    )
    return settlement_rows(db, org_id, movements)


def reverse_collection(
    db: Session, org_id: str, receivable_id: str, collection_id: str, user_id: str, reason: str
) -> Receivable:
    """Revierte UN cobro (R2·HU-02.a): el dinero sale de la cuenta donde entró,
    el cliente vuelve a deber ese monto y la cuenta recalcula su estado.

    Fechado hoy (de la empresa), como la cancelación: un cobro de un mes
    cerrado se corrige en el mes en curso; si éste está cerrado, no entra.
    """
    receivable = (
        db.query(Receivable)
        .filter(Receivable.id == receivable_id, Receivable.organization_id == org_id)
        .populate_existing()
        .with_for_update(of=Receivable)
        .first()
    )
    if receivable is None:
        raise LookupError("La cuenta por cobrar no existe.")
    if receivable.status == "CANCELLED":
        raise ValueError("Esta cuenta está cancelada: sus cobros ya se revirtieron.")
    movement = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.id == collection_id,
            FinancialTransaction.organization_id == org_id,
            FinancialTransaction.source_type == "receivable",
            FinancialTransaction.source_id == receivable.id,
            FinancialTransaction.transaction_type == "RECEIVABLE_COLLECTION",
        )
        .first()
    )
    if movement is None:
        raise LookupError("Ese cobro no existe en esta cuenta.")
    if reversed_movement_ids(db, org_id, [movement.id]):
        raise ValueError("Este cobro ya fue revertido.")
    entry = settlement_entry(
        db, org_id, movement, kind="INGRESO", control_code=CODE_ACCOUNTS_RECEIVABLE, control_side="credit"
    )
    if entry is None or entry_is_reversed(db, org_id, entry):
        raise ValueError("No encontré la póliza de este cobro; pide a contabilidad que la revise.")

    amount = Decimal(movement.amount)
    tax_back = entry_line_total(db, entry, CODE_VAT_CHARGED_COLLECTED, "credit")
    before = snapshot(receivable)
    text = f"Reverso de cobro: {receivable.description} · Motivo: {reason.strip()}"[:500]
    reverse_settlement(
        db, org_id, movement, entry, description=text, date=company_today(db, org_id), user_id=user_id
    )
    receivable.amount_paid = _quantize(Decimal(receivable.amount_paid) - amount)
    receivable.tax_collected = _quantize(max(Decimal(receivable.tax_collected) - tax_back, Decimal("0")))
    # Vencida no se guarda: se calcula con la fecha de la empresa al leer.
    receivable.status = "PARTIAL" if receivable.amount_paid > 0 else "OPEN"
    record_change(
        db,
        org_id,
        receivable,
        "REVERSE",
        user_id,
        before=before,
        after={
            **snapshot(receivable),
            "payment_account_id": movement.financial_account_id,
            "payment_date": movement.date,
        },
        reason=reason,
    )
    db.commit()
    db.refresh(receivable)
    return receivable
