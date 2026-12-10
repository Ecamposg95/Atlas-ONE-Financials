from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.events import event_bus
from app.domains.fiscal_mx.service import OPERATION_FIELDS, check_operation
from app.domains.income.corrections import assert_allowed_rate, has_stamped_cfdi, payment_date, rate_changes
from app.models.category import Category
from app.models.contact import Customer
from app.models.financial_account import FinancialAccount
from app.models.income import Income
from app.models.project import Project
from app.domains.periods.service import assert_month_open
from app.services.accounting.rules import (
    income_paid_entry,
    income_reclassification_entry,
    income_vat_reclassification_entry,
)
from app.services.taxes import resolve_treatment, split_total, with_treatment
from app.services import tax_review
from app.services.change_log import record_change, snapshot
from app.services.operation_dates import assert_not_future, company_today
from app.services.reversals import (
    assert_correctable,
    assert_original_months_open,
    live_source_entries,
    live_source_movements,
    lock_operation,
    record_reissue,
    reverse_for_edit,
    reverse_operation,
)
from app.services.dimensions import (
    DIMENSION_FIELDS,
    apply_dimension_changes,
    dimension_changes,
    inherit_business_unit,
    tag_entry,
    validate_dimensions,
)
from app.services.transactions import account_ledger_code, record_transaction


def resolve_tax(db: Session, org_id: str, payload):
    """Desglose de la operación.

    Si el cliente NO manda tasa, se asume 0. La tasa por defecto de la
    organización es una preferencia de la interfaz (el formulario la
    preselecciona), no del servidor: aplicar IVA en silencio a quien no lo
    pidió cambiaría montos de dinero sin que nadie lo decida.
    """
    tax = split_total(payload.amount, payload.tax_rate or 0)
    return with_treatment(tax, getattr(payload, "tax_treatment", None))


def _validate_category(db: Session, org_id: str, category_id: str, require_active: bool = True) -> Category:
    """Al capturar, sólo categorías activas. Al pagar lo ya capturado basta con
    que exista: desactivarla después no debe trabar el pago."""
    query = db.query(Category).filter(
        Category.id == category_id,
        Category.organization_id == org_id,
        Category.kind == "INCOME",
    )
    if require_active:
        query = query.filter(Category.active.is_(True))
    category = query.first()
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


def create_income(db: Session, org_id: str, payload, created_by: str, commit: bool = True) -> Income:
    """`commit=False` deja el ingreso dentro de la transacción del caller (una
    liquidación o un corte lo registran junto con otras operaciones)."""
    income = build_income(db, org_id, payload, created_by)
    if commit:
        db.commit()
        db.refresh(income)
    return income


def build_income(db: Session, org_id: str, payload, created_by: str) -> Income:
    """Crea el ingreso (y lo cobra si viene PAID) en la transacción del caller.

    No hace commit: la importación crea decenas en un solo lote, todos o ninguno.
    """
    if payload.status == "PAID":
        assert_not_future(db, org_id, payload.date)
    assert_month_open(db, org_id, payload.date, "registrar un ingreso con esa fecha")
    _validate_category(db, org_id, payload.category_id)
    if payload.customer_id:
        _validate_customer(db, org_id, payload.customer_id)
    validate_dimensions(db, org_id, payload.business_unit_id, payload.fiscal_entity_id)
    validate_project(db, org_id, getattr(payload, "project_id", None))
    fiscal = {field: getattr(payload, field, None) for field in OPERATION_FIELDS}
    check_operation(db, org_id, customer_id=payload.customer_id, **fiscal)

    tax = resolve_tax(db, org_id, payload)
    income = Income(
        organization_id=org_id,
        date=payload.date,
        customer_id=payload.customer_id,
        description=payload.description.strip(),
        amount=tax.total,
        subtotal=tax.subtotal,
        tax_rate=tax.tax_rate,
        tax_amount=tax.tax_amount,
        tax_treatment=tax.tax_treatment,
        category_id=payload.category_id,
        project_id=payload.project_id,
        business_unit_id=inherit_business_unit(
            db, org_id, payload.business_unit_id, payload.financial_account_id
        ),
        fiscal_entity_id=payload.fiscal_entity_id,
        financial_account_id=payload.financial_account_id,
        notes=payload.notes,
        status="PENDING",
        created_by=created_by,
        **fiscal,
    )
    db.add(income)
    db.flush()
    event_bus.publish("income.created", {"income_id": income.id, "organization_id": org_id})

    if payload.status == "PAID":
        _apply_payment(
            db,
            org_id,
            income,
            payload.financial_account_id,
            payload.date,
            created_by,
            payment_method=getattr(payload, "payment_method", None),
            reference=getattr(payload, "reference", None),
        )
    record_change(db, org_id, income, "CREATE", created_by)
    return income


def pay_income(
    db: Session,
    org_id: str,
    income: Income,
    financial_account_id: str | None,
    paid_date: date_type | None,
    user_id: str,
    payment_method: str | None = None,
) -> Income:
    if income.status == "PAID":
        raise ValueError("Este ingreso ya está cobrado.")
    if income.status == "CANCELLED":
        raise ValueError("No puedes cobrar un ingreso cancelado.")
    paid_date = paid_date or income.date
    assert_not_future(db, org_id, paid_date)
    before = snapshot(income)
    _apply_payment(db, org_id, income, financial_account_id, paid_date, user_id, payment_method=payment_method)
    record_change(db, org_id, income, "PAY", user_id, before=before, after=snapshot(income))
    db.commit()
    db.refresh(income)
    return income


CARD_METHODS = ("TARJETA_DEBITO", "TARJETA_CREDITO")


def default_processor_id(db: Session, org_id: str) -> str | None:
    """El procesador de pagos de la empresa, si tiene uno activo (el más antiguo)."""
    return (
        db.query(FinancialAccount.id)
        .filter(
            FinancialAccount.organization_id == org_id,
            FinancialAccount.type == "PROCESSOR",
            FinancialAccount.active.is_(True),
            FinancialAccount.deleted_at.is_(None),
        )
        .order_by(FinancialAccount.created_at)
        .limit(1)
        .scalar()
    )


def _apply_payment(
    db: Session,
    org_id: str,
    income: Income,
    financial_account_id: str | None,
    paid_date: date_type,
    user_id: str,
    payment_method: str | None = None,
    reference: str | None = None,
) -> None:
    account_id = financial_account_id or income.financial_account_id
    if not account_id and payment_method in CARD_METHODS:
        # Un cobro con tarjeta no está en el banco: lo tiene el procesador
        # hasta que liquide. Si la empresa no tiene uno, que elija cuenta.
        account_id = default_processor_id(db, org_id)
    if not account_id:
        raise ValueError("Indica en qué cuenta recibiste el dinero.")
    # Un ingreso pendiente sin unidad la toma de la cuenta en la que se cobra.
    income.business_unit_id = inherit_business_unit(db, org_id, income.business_unit_id, account_id)
    _post_payment(db, org_id, income, account_id, paid_date, user_id, payment_method, reference)
    income.status = "PAID"
    income.paid_at = datetime.now(timezone.utc)
    event_bus.publish("income.paid", {"income_id": income.id, "organization_id": org_id})


def _post_payment(
    db: Session,
    org_id: str,
    income: Income,
    account_id: str,
    paid_date: date_type,
    user_id: str,
    payment_method: str | None,
    reference: str | None,
):
    """El movimiento de dinero y la póliza del cobro, con los datos actuales del
    ingreso. Lo usan el cobro y la reemisión de una corrección. Devuelve la póliza."""
    record_transaction(
        db,
        organization_id=org_id,
        financial_account_id=account_id,
        transaction_type="INCOME",
        amount=income.amount,
        date=paid_date,
        description=income.description,
        reference=reference,
        source_type="income",
        source_id=income.id,
        created_by=user_id,
        payment_method=payment_method,
    )
    category = _validate_category(db, org_id, income.category_id, require_active=False)
    entry = income_paid_entry(
        db,
        org_id,
        description=income.description,
        amount=income.amount,
        date=paid_date,
        revenue_account_code=category.account_code,
        source_id=income.id,
        created_by=user_id,
        cash_account_code=account_ledger_code(db, org_id, account_id),
        tax_amount=Decimal(income.tax_amount),
    )
    tag_entry(entry, income.business_unit_id, income.fiscal_entity_id)
    income.financial_account_id = account_id
    return entry


def cancel_income(
    db: Session,
    income: Income,
    user_id: str,
    reason: str | None,
    commit: bool = True,
    reversal_date: date_type | None = None,
    on_original_date: bool = False,
) -> Income:
    """`on_original_date` (R3-02): el reverso de lo vivo va en la fecha de cada
    póliza y movimiento original; esos meses deben estar abiertos."""
    org_id = income.organization_id
    income = lock_operation(db, Income, org_id, income.id)
    if income.status == "CANCELLED":
        raise ValueError("Este ingreso ya está cancelado.")
    before = snapshot(income)

    # Si ya movió dinero, cancelar no basta: hay que revertir la contabilidad y
    # devolver el saldo. Nada se borra; se emite la póliza espejo.
    if income.status == "PAID":
        if on_original_date:
            assert_original_months_open(db, org_id, "income", income.id)
        reverse_operation(
            db,
            org_id,
            source_type="income",
            source_id=income.id,
            description=f"Reverso: {income.description}",
            date=None if on_original_date else (reversal_date or company_today(db, org_id)),
            user_id=user_id,
        )

    income.status = "CANCELLED"
    income.cancelled_at = datetime.now(timezone.utc)
    income.cancelled_by = user_id
    income.cancellation_reason = reason
    record_change(
        db, income.organization_id, income, "CANCEL", user_id, before=before, after=snapshot(income), reason=reason
    )
    if not commit:
        return income
    db.commit()
    db.refresh(income)
    return income


def validate_project(db: Session, org_id: str, project_id: str | None) -> None:
    if project_id is None:
        return
    exists = (
        db.query(Project.id)
        .filter(
            Project.id == project_id,
            Project.organization_id == org_id,
            # Un proyecto eliminado ya no recibe operaciones.
            Project.status != "CANCELLED",
        )
        .first()
    )
    if exists is None:
        raise ValueError("Ese proyecto no existe en tu empresa.")


def validate_money_account(db: Session, org_id: str, account_id: str | None) -> None:
    if account_id is None:
        return
    exists = (
        db.query(FinancialAccount.id)
        .filter(
            FinancialAccount.id == account_id,
            FinancialAccount.organization_id == org_id,
            FinancialAccount.deleted_at.is_(None),
        )
        .first()
    )
    if exists is None:
        raise ValueError("Esa cuenta de dinero no existe en tu empresa.")


# Un ingreso pendiente no tiene movimiento ni póliza: corregirlo no toca la
# contabilidad. Una vez cobrado (R2·HU-02.d, igual que un gasto pagado), con el
# mes abierto y un motivo se corrige lo que no mueve dinero: cliente, notas,
# tratamiento de IVA y categoría (ésta con póliza de reclasificación). Fecha,
# monto, concepto y cuenta (R3-02) se corrigen revirtiendo el cobro con su
# fecha original y reemitiéndolo con los datos nuevos, en una transacción. La
# tasa de IVA sola (R3-03) se corrige con una póliza de reclasificación de IVA.
# Con un CFDI timbrado vigente, monto e IVA no cambian: se cancela el CFDI. La
# referencia del cobro vive en el movimiento, no en el ingreso. El proyecto y
# los datos para el CFDI no tocan el libro y se editan en cualquier estado.
PAID_REPOST = ("date", "amount", "financial_account_id", "description")
# Sucursal y contribuyente (punto 2 de La Fe) viajan en la póliza: cambiarlos
# en lo cobrado revierte y reemite. Con CFDI timbrado el contribuyente emisor
# no cambia.
PAID_CORRECTABLE = (
    "category_id",
    "customer_id",
    "notes",
    "tax_treatment",
    "tax_rate",
    *PAID_REPOST,
    *DIMENSION_FIELDS,
)
PENDING_EDITABLE = (
    "date",
    "description",
    "amount",
    "tax_rate",
    "category_id",
    "customer_id",
    "financial_account_id",
    "notes",
    "tax_treatment",
    *DIMENSION_FIELDS,
)


def _reclassify(db: Session, org_id: str, income: Income, old_category_id: str, user_id: str) -> None:
    """La base del ingreso pasa de la cuenta de la categoría anterior a la
    nueva, en la fecha del ingreso. Ligada al ingreso: si después se cancela,
    su reverso también deshace la reclasificación."""
    old = db.get(Category, old_category_id)
    new = db.get(Category, income.category_id)
    if old is None or new is None or old.account_code == new.account_code:
        return
    entry = income_reclassification_entry(
        db,
        org_id,
        description=f"Reclasificación: {income.description} ({old.name} → {new.name})",
        amount=Decimal(income.amount) - Decimal(income.tax_amount),
        date=income.date,
        from_account_code=old.account_code,
        to_account_code=new.account_code,
        source_id=income.id,
        created_by=user_id,
    )
    tag_entry(entry, income.business_unit_id, income.fiscal_entity_id)


def _reclassify_vat(
    db: Session, org_id: str, income: Income, old_tax: Decimal, category_id: str, user_id: str
) -> None:
    """R3-03: la tasa de IVA de un ingreso cobrado cambió sin mover dinero. La
    diferencia de IVA pasa entre la cuenta del ingreso y el IVA trasladado, en
    la fecha del cobro (donde se asentó el IVA). Ligada al ingreso."""
    delta = Decimal(income.tax_amount) - Decimal(old_tax)
    if delta == 0:
        return
    when = payment_date(db, org_id, "income", income, "INCOME")
    assert_month_open(db, org_id, when, "corregir el IVA de este ingreso")
    category = _validate_category(db, org_id, category_id, require_active=False)
    entry = income_vat_reclassification_entry(
        db,
        org_id,
        description=f"Reclasificación de IVA: {income.description} (IVA {(Decimal(income.tax_rate) * 100).normalize():f} %)",
        tax_delta=delta,
        date=when,
        revenue_account_code=category.account_code,
        source_id=income.id,
        created_by=user_id,
    )
    tag_entry(entry, income.business_unit_id, income.fiscal_entity_id)


def assert_paid_tax_correctable(db: Session, org_id: str, income: Income, changes: dict) -> None:
    """Con un CFDI timbrado vigente, el monto y el IVA del ingreso son los de la
    factura: para cambiarlos se cancela el CFDI primero (propuesta a Dirección)."""
    if income.status != "PAID":
        return
    new_rate = rate_changes(income, changes)
    if new_rate:
        assert_allowed_rate(changes["tax_rate"])
    new_amount = changes.get("amount") is not None and Decimal(changes["amount"]) != Decimal(income.amount)
    if (new_rate or new_amount) and has_stamped_cfdi(db, org_id, income.id):
        raise ValueError(
            "Este ingreso tiene un CFDI timbrado: su monto y su IVA son los de la factura. "
            "Cancela el CFDI para corregirlos."
        )


def update_income(
    db: Session, org_id: str, income: Income, changes: dict, user_id: str, reason: str | None = None
) -> Income:
    """Aplica una edición y la deja en la bitácora con sus valores anteriores."""
    apply_income_update(db, org_id, income, changes, user_id, reason)
    db.commit()
    db.refresh(income)
    return income


def _needs_repost(income: Income, changes: dict) -> bool:
    return income.status == "PAID" and bool(
        repost_fields(income, changes, PAID_REPOST) or dimension_changes(income, changes)
    )


def assert_issuer_changeable(db: Session, org_id: str, income: Income, changes: dict) -> None:
    """El contribuyente de un ingreso es el emisor de su CFDI: con uno timbrado
    vigente no cambia, porque la factura ya salió con ese RFC."""
    if "fiscal_entity_id" in dimension_changes(income, changes) and has_stamped_cfdi(db, org_id, income.id):
        raise ValueError(
            "Este ingreso tiene un CFDI timbrado: el contribuyente es el emisor de esa factura. "
            "Cancela el CFDI para cambiarlo."
        )


def _refresh_cfdi_draft(db: Session, org_id: str, income: Income, changed: list[str]) -> None:
    """Con otro contribuyente, el borrador de CFDI toma al emisor nuevo."""
    if "fiscal_entity_id" not in changed:
        return
    from app.domains.fiscal_mx.documentos import rearmar_tras_correccion
    from app.models.fiscal_document import ORIGEN_INGRESO

    db.flush()
    rearmar_tras_correccion(db, org_id, ORIGEN_INGRESO, income.id)


def apply_income_update(
    db: Session, org_id: str, income: Income, changes: dict, user_id: str, reason: str | None = None
) -> Income:
    """La edición sin commit: la usan la corrección individual y la masiva."""
    reason = (reason or "").strip() or None
    # Un cambio de IVA de un mes anterior no pasa en silencio (Abraham, 10-dic).
    review = tax_review.enforce(db, org_id, income, changes)
    fiscal_before = tax_review.tax_state(income)
    touched = [field for field in changes if field in PENDING_EDITABLE]
    assert_issuer_changeable(db, org_id, income, changes)
    if _needs_repost(income, changes):
        # Antes de tocar nada: la fila queda bloqueada hasta el commit.
        income = lock_operation(db, Income, org_id, income.id)
    if income.status == "CANCELLED" and touched:
        raise ValueError("Un ingreso cancelado sólo admite cambiar el proyecto.")
    if income.status == "PAID" and touched:
        locked = [field for field in touched if field not in PAID_CORRECTABLE]
        if locked:
            raise ValueError(
                "De un ingreso cobrado se corrigen fecha, monto, cuenta, concepto, categoría, cliente, "
                "notas, IVA, sucursal y contribuyente."
            )
        if not reason or len(reason) < 3:
            raise ValueError("Explica el motivo de la corrección: queda en el historial.")
        assert_paid_tax_correctable(db, org_id, income, changes)
    if _needs_repost(income, changes):
        _correct_paid(db, org_id, income, changes, user_id, reason, fiscal_before=fiscal_before, review=review)
        return income
    if touched or "project_id" in changes:
        # Sin póliza no hay candado del motor: el mes cerrado se respeta aquí.
        assert_month_open(db, org_id, income.date, "corregir este ingreso")
        if changes.get("date"):
            assert_month_open(db, org_id, changes["date"], "mover el ingreso a esa fecha")
    before = snapshot(income)
    old_category_id = income.category_id
    old_tax = Decimal(income.tax_amount)
    if "project_id" in changes:
        validate_project(db, org_id, changes["project_id"])
        income.project_id = changes["project_id"]
    # Pendiente: sin póliza, la sucursal y el contribuyente cambian directo.
    new_dimensions = apply_dimension_changes(db, org_id, income, changes)
    if changes.get("category_id"):
        # Reenviar la categoría que ya tiene no exige que siga activa.
        _validate_category(
            db, org_id, changes["category_id"], require_active=changes["category_id"] != income.category_id
        )
        income.category_id = changes["category_id"]
    if "customer_id" in changes:
        if changes["customer_id"]:
            _validate_customer(db, org_id, changes["customer_id"])
        income.customer_id = changes["customer_id"]
    if "financial_account_id" in changes:
        validate_money_account(db, org_id, changes["financial_account_id"])
        income.financial_account_id = changes["financial_account_id"]
    if changes.get("date"):
        income.date = changes["date"]
    if changes.get("description"):
        income.description = changes["description"].strip()
    if "notes" in changes:
        income.notes = changes["notes"]
    if any(field in changes for field in OPERATION_FIELDS) or "customer_id" in changes:
        fiscal = {field: changes.get(field, getattr(income, field)) for field in OPERATION_FIELDS}
        check_operation(db, org_id, customer_id=income.customer_id, **fiscal)
        for field, value in fiscal.items():
            setattr(income, field, value)
    if changes.get("amount") is not None or changes.get("tax_rate") is not None:
        amount = changes.get("amount") or Decimal(income.amount)
        rate = changes["tax_rate"] if changes.get("tax_rate") is not None else Decimal(income.tax_rate)
        tax = split_total(amount, rate)
        income.amount = tax.total
        income.subtotal = tax.subtotal
        income.tax_rate = tax.tax_rate
        income.tax_amount = tax.tax_amount
    if "tax_treatment" in changes or changes.get("tax_rate") is not None:
        # Sólo el tratamiento sin tasa (sin clasificar → exento, etc.) es un
        # cambio sin efecto contable; uno que cambie el IVA exige tasa nueva.
        income.tax_treatment = resolve_treatment(
            income.tax_rate, changes.get("tax_treatment"), current=income.tax_treatment
        )
    if income.status == "PAID":
        # Primero el IVA, en la cuenta de la categoría anterior; luego la
        # categoría mueve la base ya corregida a la cuenta nueva.
        _reclassify_vat(db, org_id, income, old_tax, old_category_id, user_id)
        if income.category_id != old_category_id:
            _reclassify(db, org_id, income, old_category_id, user_id)
        reason = tax_review.fiscal_reason(reason, fiscal_before, income, review)
    _refresh_cfdi_draft(db, org_id, income, new_dimensions)
    record_change(db, org_id, income, "UPDATE", user_id, before=before, after=snapshot(income), reason=reason)
    return income


def repost_fields(operation, changes: dict, candidates: tuple[str, ...]) -> list[str]:
    """Campos de lo pagado o cobrado que cambian de verdad y exigen reemitir."""
    fields = []
    for field in candidates:
        if changes.get(field) is None:
            continue
        new, old = changes[field], getattr(operation, field)
        if field == "amount":
            changed = Decimal(new) != Decimal(old)
        elif field == "description":
            changed = new.strip() != old
        else:
            changed = new != old
        if changed:
            fields.append(field)
    return fields


def _correct_paid(
    db: Session,
    org_id: str,
    income: Income,
    changes: dict,
    user_id: str,
    reason: str | None,
    *,
    fiscal_before: dict | None = None,
    review=None,
) -> None:
    """R3-02 (G3): corrige fecha, monto, cuenta o concepto de un ingreso cobrado.

    En la transacción del caller: revierte las pólizas y el movimiento vivos con
    su fecha original y reemite el cobro con los datos nuevos (la forma de pago
    y la referencia del cobro se conservan). El folio nuevo es del mes de la
    fecha nueva y el IVA se recalcula con la tasa que ya tiene el ingreso. Caso
    típico: un cobro capturado con fecha futura que se mueve a hoy.
    """
    paid = [m for m in live_source_movements(db, org_id, "income", income.id) if m.transaction_type == "INCOME"]
    original = paid[0] if paid else None
    paid_date = changes.get("date") or (original.date if original else income.date)
    account_id = changes.get("financial_account_id") or income.financial_account_id
    if changes.get("financial_account_id"):
        validate_money_account(db, org_id, account_id)
    if changes.get("category_id"):
        _validate_category(
            db, org_id, changes["category_id"], require_active=changes["category_id"] != income.category_id
        )
    if changes.get("customer_id"):
        _validate_customer(db, org_id, changes["customer_id"])
    if "project_id" in changes:
        validate_project(db, org_id, changes["project_id"])
    pending_dimensions = dimension_changes(income, changes)
    validate_dimensions(
        db,
        org_id,
        changes["business_unit_id"] if "business_unit_id" in pending_dimensions else None,
        changes["fiscal_entity_id"] if "fiscal_entity_id" in pending_dimensions else None,
    )

    live_entries = live_source_entries(db, org_id, "income", income.id)
    assert_correctable(
        db,
        org_id,
        source_type="income",
        source_id=income.id,
        new_date=paid_date,
        future_hint="Si es un cobro futuro, regístralo como pendiente.",
    )
    before = snapshot(income)
    reverse_for_edit(
        db,
        org_id,
        source_type="income",
        source_id=income.id,
        description=f"Corrección: {income.description}",
        user_id=user_id,
        reason=reason,
    )

    if changes.get("category_id"):
        income.category_id = changes["category_id"]
    for field in ("customer_id", "project_id", "notes"):
        if field in changes:
            setattr(income, field, changes[field])
    # La póliza reemitida lleva la sucursal y el contribuyente nuevos; el
    # reverso conserva los de la original, así cada sucursal cuadra.
    new_dimensions = apply_dimension_changes(db, org_id, income, changes)
    if any(field in changes for field in OPERATION_FIELDS) or "customer_id" in changes:
        fiscal = {field: changes.get(field, getattr(income, field)) for field in OPERATION_FIELDS}
        check_operation(db, org_id, customer_id=income.customer_id, **fiscal)
        for field, value in fiscal.items():
            setattr(income, field, value)
    if changes.get("description"):
        income.description = changes["description"].strip()
    if changes.get("date"):
        income.date = changes["date"]
    new_rate = Decimal(changes["tax_rate"]) if changes.get("tax_rate") is not None else Decimal(income.tax_rate)
    if changes.get("amount") is not None or new_rate != Decimal(income.tax_rate):
        tax = split_total(changes.get("amount") or Decimal(income.amount), new_rate)
        income.amount = tax.total
        income.subtotal = tax.subtotal
        income.tax_rate = tax.tax_rate
        income.tax_amount = tax.tax_amount
    if "tax_treatment" in changes or changes.get("tax_rate") is not None:
        income.tax_treatment = resolve_treatment(
            income.tax_rate, changes.get("tax_treatment"), current=income.tax_treatment
        )
    income.financial_account_id = account_id
    db.flush()

    entry = _post_payment(
        db,
        org_id,
        income,
        account_id,
        paid_date,
        user_id,
        payment_method=original.payment_method if original else None,
        reference=original.reference if original else None,
    )
    reissued_from = next((e for e in live_entries if e.kind == "INGRESO"), live_entries[0] if live_entries else None)
    record_reissue(db, org_id, entry, reissued_from, user_id, reason)
    _refresh_cfdi_draft(db, org_id, income, new_dimensions)
    if fiscal_before is not None:
        reason = tax_review.fiscal_reason(reason, fiscal_before, income, review)
    record_change(db, org_id, income, "UPDATE", user_id, before=before, after=snapshot(income), reason=reason)


# R2·HU-04.b: lo que se corrige de varios ingresos a la vez. Nada que mueva dinero.
BULK_FIELDS = ("category_id", "tax_rate", "tax_treatment", "customer_id", "project_id")
BULK_MAX = 500


def bulk_update_incomes(
    db: Session,
    org_id: str,
    ids: list[str],
    changes: dict,
    user_id: str,
    reason: str,
    dry_run: bool,
) -> dict:
    """Aplica la misma corrección a varios ingresos, cada uno con las reglas
    de la corrección individual (estado, mes cerrado, motivo, reclasificación).

    Cada ingreso va en su propio punto de guardado: el que no pasa se informa
    con su motivo y no detiene a los demás. Con `dry_run` todo se deshace al
    final y la respuesta es la vista previa exacta de lo que pasaría.
    """
    unknown = [field for field in changes if field not in (*BULK_FIELDS, "confirm_prior_month_tax")]
    if unknown:
        raise ValueError("En lote sólo se corrigen categoría, IVA, cliente y proyecto.")
    if not changes:
        raise ValueError("Elige qué corregir.")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ValueError("Explica el motivo de la corrección: queda en el historial de cada ingreso.")
    unique_ids = list(dict.fromkeys(ids))
    if not unique_ids:
        raise ValueError("Selecciona al menos un ingreso.")
    if len(unique_ids) > BULK_MAX:
        raise ValueError(f"Son {len(unique_ids)} ingresos; el máximo por lote es {BULK_MAX}.")

    found = {
        income.id: income
        for income in db.query(Income)
        .filter(Income.organization_id == org_id, Income.id.in_(unique_ids))
        .all()
    }
    items: list[dict] = []
    for income_id in unique_ids:
        income = found.get(income_id)
        if income is None:
            items.append({"id": income_id, "outcome": "rejected", "detail": "El ingreso no existe."})
            continue
        row = {
            "id": income.id,
            "date": income.date,
            "description": income.description,
            "amount": income.amount,
            "status": income.status,
        }
        savepoint = db.begin_nested()
        try:
            before = snapshot(income)
            apply_income_update(db, org_id, income, dict(changes), user_id, reason)
            changed = snapshot(income) != before
            db.flush()
        except ValueError as error:
            savepoint.rollback()
            items.append({**row, "outcome": "rejected", "detail": str(error)})
            continue
        if dry_run:
            savepoint.rollback()
        else:
            savepoint.commit()
        items.append({**row, "outcome": "updated" if changed else "unchanged", "detail": None})

    if dry_run:
        db.rollback()
    else:
        db.commit()
    counts = {outcome: sum(1 for item in items if item["outcome"] == outcome) for outcome in ("updated", "unchanged", "rejected")}
    return {"dry_run": dry_run, **counts, "items": items}


def set_revenue_exclusion(
    db: Session, org_id: str, income: Income, exclude: bool, reason: str | None, user_id: str
) -> Income:
    """L4-12: marca o desmarca un ingreso como fuera de ventas e ingresos
    operativos. Es una etiqueta de reporte: no toca pólizas, saldos ni el
    movimiento, y por eso no depende de que el mes esté abierto."""
    if income.status == "CANCELLED":
        raise ValueError("Un ingreso cancelado ya no cuenta en ventas: no hace falta excluirlo.")
    reason = (reason or "").strip() or None
    if exclude and reason is None:
        raise ValueError("Escribe el motivo para excluir este ingreso de ventas.")
    if bool(income.exclude_from_revenue) == exclude:
        return income
    before = snapshot(income)
    income.exclude_from_revenue = exclude
    income.exclude_reason = reason if exclude else None
    record_change(
        db,
        org_id,
        income,
        "UPDATE",
        user_id,
        before=before,
        after=snapshot(income),
        reason=reason or "Volver a incluir en ventas",
    )
    db.commit()
    db.refresh(income)
    return income
