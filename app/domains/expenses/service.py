from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.events import event_bus
from app.models.category import Category
from app.models.contact import Vendor
from app.models.expense import Expense
from app.domains.income.service import repost_fields, resolve_tax, validate_money_account, validate_project
from app.domains.periods.service import assert_month_open
from app.domains.income.corrections import assert_allowed_rate, payment_date, rate_changes
from app.domains.expenses import lines as expense_lines
from app.services.accounting.rules import (
    expense_paid_entry,
    expense_paid_split_entry,
    expense_reclassification_entry,
    expense_vat_reclassification_entry,
)
from app.services.change_log import record_change, snapshot
from app.services.operation_dates import assert_not_future, company_today
from app.services import tax_review
from app.services.taxes import resolve_treatment, retention_from_rate, split_total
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
from app.models.financial_account import FinancialAccount
from app.services.dimensions import (
    DIMENSION_FIELDS,
    apply_dimension_changes,
    dimension_changes,
    inherit_business_unit,
    tag_entry,
    validate_dimensions,
)
from app.services.transactions import (
    account_ledger_code,
    default_payment_method,
    record_transaction,
)


def _validate_category(db: Session, org_id: str, category_id: str, require_active: bool = True) -> Category:
    """Al capturar, sólo categorías activas. Al pagar lo ya capturado basta con
    que exista: desactivarla después no debe trabar el pago."""
    query = db.query(Category).filter(
        Category.id == category_id,
        Category.organization_id == org_id,
        Category.kind == "EXPENSE",
    )
    if require_active:
        query = query.filter(Category.active.is_(True))
    category = query.first()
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


def create_expense(db: Session, org_id: str, payload, created_by: str, commit: bool = True) -> Expense:
    """`commit=False` deja el gasto dentro de la transacción del caller (una
    liquidación o un corte lo registran junto con otras operaciones)."""
    expense = build_expense(db, org_id, payload, created_by)
    if commit:
        db.commit()
        db.refresh(expense)
    return expense


def build_expense(db: Session, org_id: str, payload, created_by: str) -> Expense:
    """Crea el gasto (y lo paga si viene PAID) en la transacción del caller, sin commit."""
    if payload.status == "PAID":
        assert_not_future(db, org_id, payload.date)
    assert_month_open(db, org_id, payload.date, "registrar un gasto con esa fecha")
    _validate_category(db, org_id, payload.category_id)
    if payload.vendor_id:
        _validate_vendor(db, org_id, payload.vendor_id)
    validate_dimensions(db, org_id, payload.business_unit_id, payload.fiscal_entity_id)
    validate_project(db, org_id, getattr(payload, "project_id", None))

    tax = resolve_tax(db, org_id, payload)
    expense = Expense(
        organization_id=org_id,
        date=payload.date,
        vendor_id=payload.vendor_id,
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
        retention_isr=retention_from_rate(tax.subtotal, payload.retention_isr_rate, payload.retention_isr),
        retention_iva=retention_from_rate(tax.subtotal, payload.retention_iva_rate, payload.retention_iva),
        retention_isr_rate=payload.retention_isr_rate,
        retention_iva_rate=payload.retention_iva_rate,
        financial_account_id=payload.financial_account_id,
        payment_method=payload.payment_method,
        reference=payload.reference,
        notes=payload.notes,
        status="PENDING",
        created_by=created_by,
    )
    db.add(expense)
    db.flush()
    if getattr(payload, "lines", None):
        expense_lines.replace_lines(db, org_id, expense, payload.lines)
    event_bus.publish("expense.created", {"expense_id": expense.id, "organization_id": org_id})

    if payload.status == "PAID":
        _apply_payment(db, org_id, expense, payload.financial_account_id, payload.date, created_by)
    record_change(db, org_id, expense, "CREATE", created_by)
    return expense


def pay_expense(
    db: Session,
    org_id: str,
    expense: Expense,
    financial_account_id: str | None,
    paid_date: date_type | None,
    user_id: str,
) -> Expense:
    if expense.status == "PAID":
        raise ValueError("Este gasto ya está pagado.")
    if expense.status == "CANCELLED":
        raise ValueError("No puedes pagar un gasto cancelado.")
    paid_date = paid_date or expense.date
    assert_not_future(db, org_id, paid_date)
    before = snapshot(expense)
    _apply_payment(db, org_id, expense, financial_account_id, paid_date, user_id)
    record_change(db, org_id, expense, "PAY", user_id, before=before, after=snapshot(expense))
    db.commit()
    db.refresh(expense)
    return expense


def _apply_payment(
    db: Session,
    org_id: str,
    expense: Expense,
    financial_account_id: str | None,
    paid_date: date_type,
    user_id: str,
) -> None:
    account_id = financial_account_id or expense.financial_account_id
    if not account_id:
        raise ValueError("Indica desde qué cuenta pagaste.")
    # Un gasto pendiente sin unidad la toma de la cuenta con la que se paga.
    # Repartido, la unidad es la de cada renglón.
    if not expense_lines.has_lines(expense):
        expense.business_unit_id = inherit_business_unit(db, org_id, expense.business_unit_id, account_id)
    _post_payment(db, org_id, expense, account_id, paid_date, user_id)
    expense.status = "PAID"
    expense.paid_at = datetime.now(timezone.utc)
    event_bus.publish("expense.paid", {"expense_id": expense.id, "organization_id": org_id})


def _post_payment(
    db: Session,
    org_id: str,
    expense: Expense,
    account_id: str,
    paid_date: date_type,
    user_id: str,
):
    """El movimiento de dinero y la póliza del pago, con los datos actuales del
    gasto. Lo usan el pago y la reemisión de una corrección. Devuelve la póliza."""
    # Del banco sale el total MENOS lo retenido: esa parte no llega al proveedor,
    # se queda como deuda con el SAT hasta que se entera.
    withheld = Decimal(expense.retention_isr) + Decimal(expense.retention_iva)
    record_transaction(
        db,
        organization_id=org_id,
        financial_account_id=account_id,
        transaction_type="EXPENSE",
        amount=Decimal(expense.amount) - withheld,
        date=paid_date,
        description=expense.description,
        reference=expense.reference,
        source_type="expense",
        source_id=expense.id,
        created_by=user_id,
    )
    if expense_lines.has_lines(expense):
        entry = _post_split_payment(db, org_id, expense, account_id, paid_date, user_id)
    else:
        entry = _post_single_payment(db, org_id, expense, account_id, paid_date, user_id)
    expense.financial_account_id = account_id
    # Cómo se pagó vive también en el gasto, no sólo en el movimiento: sin esto
    # el aviso de deducibilidad no tiene con qué decidir.
    if not expense.payment_method:
        account = db.get(FinancialAccount, account_id)
        if account is not None:
            expense.payment_method = default_payment_method(account.type)
    return entry


def _post_split_payment(db: Session, org_id: str, expense: Expense, account_id: str, paid_date, user_id: str):
    """Punto 3: una póliza por unidad, cada una con su parte del pago. Devuelve
    la primera (la de la unidad del primer renglón)."""
    cash_code = account_ledger_code(db, org_id, account_id)
    first = None
    for share in expense_lines.unit_shares(db, org_id, expense):
        entry = expense_paid_split_entry(
            db,
            org_id,
            description=expense.description,
            date=paid_date,
            bases=share.bases,
            source_id=expense.id,
            created_by=user_id,
            cash_account_code=cash_code,
            tax_amount=share.tax_amount,
            retention_isr=share.retention_isr,
            retention_iva=share.retention_iva,
        )
        tag_entry(entry, share.business_unit_id, expense.fiscal_entity_id)
        first = first or entry
    return first


def _post_single_payment(db: Session, org_id: str, expense: Expense, account_id: str, paid_date, user_id: str):
    category = _validate_category(db, org_id, expense.category_id, require_active=False)
    entry = expense_paid_entry(
        db,
        org_id,
        description=expense.description,
        amount=expense.amount,
        date=paid_date,
        expense_account_code=category.account_code,
        source_id=expense.id,
        created_by=user_id,
        cash_account_code=account_ledger_code(db, org_id, account_id),
        tax_amount=Decimal(expense.tax_amount),
        retention_isr=Decimal(expense.retention_isr),
        retention_iva=Decimal(expense.retention_iva),
    )
    tag_entry(entry, expense.business_unit_id, expense.fiscal_entity_id)
    return entry


def cancel_expense(
    db: Session,
    expense: Expense,
    user_id: str,
    reason: str | None,
    commit: bool = True,
    reversal_date: date_type | None = None,
    on_original_date: bool = False,
) -> Expense:
    """`reversal_date`: el reverso se fecha hoy salvo que el caller necesite
    otra (el ajuste de un corte se deshace en el día del corte).

    `on_original_date` (R3-02): cada póliza y movimiento vivo se revierte en su
    propia fecha, en el mes de la operación; ese mes debe estar abierto. Tras
    una corrección, sólo se revierte lo vivo (el pago reemitido)."""
    org_id = expense.organization_id
    expense = lock_operation(db, Expense, org_id, expense.id)
    if expense.status == "CANCELLED":
        raise ValueError("Este gasto ya está cancelado.")
    before = snapshot(expense)
    if expense.status == "PAID":
        if on_original_date:
            assert_original_months_open(db, org_id, "expense", expense.id)
        reverse_operation(
            db,
            org_id,
            source_type="expense",
            source_id=expense.id,
            description=f"Reverso: {expense.description}",
            date=None if on_original_date else (reversal_date or company_today(db, org_id)),
            user_id=user_id,
        )
    expense.status = "CANCELLED"
    expense.cancelled_at = datetime.now(timezone.utc)
    expense.cancelled_by = user_id
    expense.cancellation_reason = reason
    record_change(
        db, expense.organization_id, expense, "CANCEL", user_id, before=before, after=snapshot(expense), reason=reason
    )
    if not commit:
        return expense
    db.commit()
    db.refresh(expense)
    return expense


# Mientras no se paga, un gasto no tiene movimiento ni póliza: corregirlo no
# toca la contabilidad. Una vez pagado (R2·HU-02, decisión 1), con el mes
# abierto y un motivo se corrige lo que no mueve dinero: proveedor, referencia,
# notas y categoría (ésta con póliza de reclasificación). Fecha, monto, cuenta
# y concepto (R3-02) se corrigen revirtiendo el pago con su fecha original y
# reemitiéndolo con los datos nuevos, todo en una transacción. La tasa de IVA
# (R3-03) sola se corrige con una póliza de reclasificación de IVA; junto con
# fecha, monto, cuenta o concepto, entra en la reemisión. Sucursal y
# contribuyente (punto 2 de La Fe) viajan en la póliza: cambiarlos también
# revierte y reemite.
PAID_REPOST = ("date", "amount", "financial_account_id", "description")
PAID_CORRECTABLE = (
    "category_id",
    "vendor_id",
    "reference",
    "notes",
    "tax_treatment",
    "tax_rate",
    *PAID_REPOST,
    *DIMENSION_FIELDS,
)
RETENTION_FIELDS = ("retention_isr", "retention_iva", "retention_isr_rate", "retention_iva_rate")
# Abraham (10-dic): las retenciones de lo pagado se corrigen junto con su base,
# explícitas o recalculadas a la vista del usuario; nunca en silencio. Viajan
# en el pago (lo retenido no sale del banco), así que se reemite.
PAID_CORRECTABLE = (*PAID_CORRECTABLE, *RETENTION_FIELDS, "lines")
PENDING_EDITABLE = (
    "lines",
    "date",
    "description",
    "amount",
    "tax_rate",
    "category_id",
    "vendor_id",
    "financial_account_id",
    "payment_method",
    "reference",
    "notes",
    "tax_treatment",
    *RETENTION_FIELDS,
    *DIMENSION_FIELDS,
)


def _reclassify(db: Session, org_id: str, expense: Expense, old_category_id: str, user_id: str) -> None:
    """La base del gasto pasa de la cuenta de la categoría anterior a la nueva,
    en la fecha del gasto. Ligada al gasto: si después se cancela, su reverso
    también deshace la reclasificación."""
    old = db.get(Category, old_category_id)
    new = db.get(Category, expense.category_id)
    if old is None or new is None or old.account_code == new.account_code:
        return
    entry = expense_reclassification_entry(
        db,
        org_id,
        description=f"Reclasificación: {expense.description} ({old.name} → {new.name})",
        amount=Decimal(expense.amount) - Decimal(expense.tax_amount),
        date=expense.date,
        from_account_code=old.account_code,
        to_account_code=new.account_code,
        source_id=expense.id,
        created_by=user_id,
    )
    tag_entry(entry, expense.business_unit_id, expense.fiscal_entity_id)


def _reclassify_vat(
    db: Session, org_id: str, expense: Expense, old_tax: Decimal, category_id: str, user_id: str
) -> None:
    """R3-03: la tasa de IVA de un gasto pagado cambió sin mover dinero. La
    diferencia de IVA pasa entre la cuenta del gasto y el IVA acreditable, en
    la fecha del pago (donde se asentó el IVA). Ligada al gasto."""
    delta = Decimal(expense.tax_amount) - Decimal(old_tax)
    if delta == 0:
        return
    when = payment_date(db, org_id, "expense", expense, "EXPENSE")
    assert_month_open(db, org_id, when, "corregir el IVA de este gasto")
    category = _validate_category(db, org_id, category_id, require_active=False)
    entry = expense_vat_reclassification_entry(
        db,
        org_id,
        description=f"Reclasificación de IVA: {expense.description} (IVA {_pct(expense.tax_rate)})",
        tax_delta=delta,
        date=when,
        expense_account_code=category.account_code,
        source_id=expense.id,
        created_by=user_id,
    )
    tag_entry(entry, expense.business_unit_id, expense.fiscal_entity_id)


def _pct(rate) -> str:
    return f"{(Decimal(rate) * 100).normalize():f} %"


def assert_paid_rate_correctable(expense: Expense, changes: dict) -> None:
    """R3-03: la tasa nueva de lo pagado tiene que ser una de las permitidas. Con
    retenciones, la revisión de `tax_review` decide antes (sin recálculo silencioso)."""
    if expense.status != "PAID" or not rate_changes(expense, changes):
        return
    assert_allowed_rate(changes["tax_rate"])


def _retention_changes(expense: Expense, changes: dict) -> bool:
    for field in RETENTION_FIELDS:
        if field not in changes:
            continue
        old, new = getattr(expense, field), changes[field]
        if (old is None) != (new is None) or (old is not None and Decimal(old) != Decimal(new)):
            return True
    return False


def update_expense(
    db: Session, org_id: str, expense: Expense, changes: dict, user_id: str, reason: str | None = None
) -> Expense:
    """Aplica una edición y la deja en la bitácora con sus valores anteriores."""
    apply_expense_update(db, org_id, expense, changes, user_id, reason)
    db.commit()
    db.refresh(expense)
    return expense


def _line_inputs(lines) -> list:
    """Los renglones de `changes` llegan como dicts (model_dump) o modelos."""
    from app.domains.expenses.schemas import ExpenseLineIn

    return [line if isinstance(line, ExpenseLineIn) else ExpenseLineIn(**line) for line in (lines or [])]


def _assert_split_consistent(expense: Expense, changes: dict) -> None:
    """Un gasto repartido se corrige por sus renglones: cambiar el monto, la
    categoría, la unidad o el proyecto del encabezado sin mandarlos dejaría el
    reparto descuadrado."""
    if "lines" in changes or not expense_lines.has_lines(expense):
        return
    if changes.get("amount") is not None and Decimal(changes["amount"]) != Decimal(expense.amount):
        raise ValueError("Este gasto está repartido en renglones: reparte el monto nuevo entre ellos.")
    for field, label in (("category_id", "la categoría"), ("business_unit_id", "la unidad"), ("project_id", "el proyecto")):
        if field in changes and changes[field] != getattr(expense, field):
            raise ValueError(f"Este gasto está repartido en renglones: cambia {label} en cada renglón.")


def _needs_repost(expense: Expense, changes: dict) -> bool:
    # Las retenciones viven en la póliza de pago: cambiarlas (o la tasa de un
    # gasto que las tiene) reemite el pago.
    return expense.status == "PAID" and bool(
        "lines" in changes
        # Repartido, la tasa vive en cada renglón de la póliza: se reemite.
        or (expense_lines.has_lines(expense) and rate_changes(expense, changes))
        or repost_fields(expense, changes, PAID_REPOST)
        or dimension_changes(expense, changes)
        or _retention_changes(expense, changes)
        or (tax_review.has_retentions(expense) and rate_changes(expense, changes))
    )


def apply_expense_update(
    db: Session, org_id: str, expense: Expense, changes: dict, user_id: str, reason: str | None = None
) -> Expense:
    """La edición sin commit: la usan la corrección individual y la masiva."""
    reason = (reason or "").strip() or None
    _assert_split_consistent(expense, changes)
    if "lines" in changes:
        changes = {**changes, "lines": _line_inputs(changes["lines"])}
    # Sin recálculo silencioso de retenciones ni cambios fiscales callados de
    # un mes anterior: faltando una confirmación, 409 con la propuesta.
    review = tax_review.enforce(db, org_id, expense, changes)
    fiscal_before = tax_review.tax_state(expense)
    touched = [field for field in changes if field in PENDING_EDITABLE]
    if _needs_repost(expense, changes):
        # Antes de tocar nada: la fila queda bloqueada hasta el commit.
        expense = lock_operation(db, Expense, org_id, expense.id)
    if expense.status == "CANCELLED" and touched:
        raise ValueError("Un gasto cancelado sólo admite cambiar el proyecto.")
    if expense.status == "PAID" and touched:
        locked = [field for field in touched if field not in PAID_CORRECTABLE]
        if locked:
            raise ValueError(
                "De un gasto pagado se corrigen fecha, monto, cuenta, concepto, categoría, proveedor, "
                "referencia, notas, IVA, retenciones, sucursal y contribuyente."
            )
        if not reason or len(reason) < 3:
            raise ValueError("Explica el motivo de la corrección: queda en el historial.")
        assert_paid_rate_correctable(expense, changes)
    if _needs_repost(expense, changes):
        _correct_paid(db, org_id, expense, changes, user_id, reason, fiscal_before=fiscal_before, review=review)
        return expense
    if touched or "project_id" in changes:
        # Sin póliza no hay candado del motor: el mes cerrado se respeta aquí.
        assert_month_open(db, org_id, expense.date, "corregir este gasto")
        if changes.get("date"):
            assert_month_open(db, org_id, changes["date"], "mover el gasto a esa fecha")
    before = snapshot(expense)
    old_category_id = expense.category_id
    old_tax = Decimal(expense.tax_amount)
    if "project_id" in changes:
        validate_project(db, org_id, changes["project_id"])
        expense.project_id = changes["project_id"]
    # Pendiente: sin póliza, la sucursal y el contribuyente cambian directo.
    apply_dimension_changes(db, org_id, expense, changes)
    if changes.get("category_id"):
        # Reenviar la categoría que ya tiene no exige que siga activa.
        _validate_category(
            db, org_id, changes["category_id"], require_active=changes["category_id"] != expense.category_id
        )
        expense.category_id = changes["category_id"]
    if "vendor_id" in changes:
        if changes["vendor_id"]:
            _validate_vendor(db, org_id, changes["vendor_id"])
        expense.vendor_id = changes["vendor_id"]
    if "financial_account_id" in changes:
        validate_money_account(db, org_id, changes["financial_account_id"])
        expense.financial_account_id = changes["financial_account_id"]
    if changes.get("date"):
        expense.date = changes["date"]
    if changes.get("description"):
        expense.description = changes["description"].strip()
    for field in ("payment_method", "reference", "notes"):
        if field in changes:
            setattr(expense, field, changes[field])
    if changes.get("amount") is not None or changes.get("tax_rate") is not None:
        amount = changes.get("amount") or Decimal(expense.amount)
        rate = changes["tax_rate"] if changes.get("tax_rate") is not None else Decimal(expense.tax_rate)
        tax = split_total(amount, rate)
        expense.amount = tax.total
        expense.subtotal = tax.subtotal
        expense.tax_rate = tax.tax_rate
        expense.tax_amount = tax.tax_amount
    if "lines" in changes:
        expense_lines.replace_lines(db, org_id, expense, changes["lines"])
    elif changes.get("tax_rate") is not None:
        expense_lines.resync_shares(db, expense)
    if "tax_treatment" in changes or changes.get("tax_rate") is not None:
        # Sólo el tratamiento sin tasa (sin clasificar → exento, etc.) es un
        # cambio sin efecto contable; uno que cambie el IVA exige tasa nueva.
        expense.tax_treatment = resolve_treatment(
            expense.tax_rate, changes.get("tax_treatment"), current=expense.tax_treatment
        )
    if expense.status == "PENDING" and (
        any(field in changes for field in RETENTION_FIELDS)
        or changes.get("amount") is not None
        or changes.get("tax_rate") is not None
    ):
        for kind in ("isr", "iva"):
            rate_field, amount_field = f"retention_{kind}_rate", f"retention_{kind}"
            rate = changes[rate_field] if rate_field in changes else getattr(expense, rate_field)
            amount = changes.get(amount_field) if amount_field in changes else (None if rate is not None else getattr(expense, amount_field))
            setattr(expense, rate_field, rate)
            setattr(expense, amount_field, retention_from_rate(expense.subtotal, rate, amount))
        if Decimal(expense.retention_isr) + Decimal(expense.retention_iva) >= Decimal(expense.amount):
            raise ValueError("Las retenciones no pueden ser iguales o mayores que el total.")
    if expense.status == "PAID":
        # Primero el IVA, en la cuenta de la categoría anterior; luego la
        # categoría mueve la base ya corregida a la cuenta nueva.
        _reclassify_vat(db, org_id, expense, old_tax, old_category_id, user_id)
        if expense.category_id != old_category_id:
            _reclassify(db, org_id, expense, old_category_id, user_id)
        reason = tax_review.fiscal_reason(reason, fiscal_before, expense, review)
    record_change(db, org_id, expense, "UPDATE", user_id, before=before, after=snapshot(expense), reason=reason)
    return expense


def _correct_paid(
    db: Session,
    org_id: str,
    expense: Expense,
    changes: dict,
    user_id: str,
    reason: str | None,
    *,
    fiscal_before: dict | None = None,
    review=None,
) -> None:
    """R3-02 (G2): corrige fecha, monto, cuenta o concepto de un gasto pagado.

    En la transacción del caller: revierte las pólizas y el movimiento vivos con
    su fecha original y reemite el pago con los datos nuevos. El folio nuevo es
    del mes de la fecha nueva. IVA y retenciones se recalculan con las tasas que
    ya tiene el gasto. Nada se borra ni se edita: el libro conserva ambos.
    """
    paid = [m for m in live_source_movements(db, org_id, "expense", expense.id) if m.transaction_type == "EXPENSE"]
    paid_date = changes.get("date") or (paid[0].date if paid else expense.date)
    account_id = changes.get("financial_account_id") or expense.financial_account_id
    if changes.get("financial_account_id"):
        validate_money_account(db, org_id, account_id)
    if changes.get("category_id"):
        _validate_category(
            db, org_id, changes["category_id"], require_active=changes["category_id"] != expense.category_id
        )
    if changes.get("vendor_id"):
        _validate_vendor(db, org_id, changes["vendor_id"])
    if "project_id" in changes:
        validate_project(db, org_id, changes["project_id"])
    new_dimensions = dimension_changes(expense, changes)
    validate_dimensions(
        db,
        org_id,
        changes["business_unit_id"] if "business_unit_id" in new_dimensions else None,
        changes["fiscal_entity_id"] if "fiscal_entity_id" in new_dimensions else None,
    )

    live_entries = live_source_entries(db, org_id, "expense", expense.id)
    assert_correctable(
        db,
        org_id,
        source_type="expense",
        source_id=expense.id,
        new_date=paid_date,
        future_hint="Si es un pago futuro, regístralo como pendiente.",
    )
    before = snapshot(expense)
    reverse_for_edit(
        db,
        org_id,
        source_type="expense",
        source_id=expense.id,
        description=f"Corrección: {expense.description}",
        user_id=user_id,
        reason=reason,
    )

    if changes.get("category_id"):
        expense.category_id = changes["category_id"]
    for field in ("vendor_id", "project_id", "reference", "notes"):
        if field in changes:
            setattr(expense, field, changes[field])
    # La póliza reemitida lleva la sucursal y el contribuyente nuevos; el
    # reverso conserva los de la original, así cada sucursal cuadra.
    apply_dimension_changes(db, org_id, expense, changes)
    if changes.get("description"):
        expense.description = changes["description"].strip()
    if changes.get("date"):
        expense.date = changes["date"]
    new_rate = Decimal(changes["tax_rate"]) if changes.get("tax_rate") is not None else Decimal(expense.tax_rate)
    if changes.get("amount") is not None or new_rate != Decimal(expense.tax_rate):
        tax = split_total(changes.get("amount") or Decimal(expense.amount), new_rate)
        expense.amount = tax.total
        expense.subtotal = tax.subtotal
        expense.tax_rate = tax.tax_rate
        expense.tax_amount = tax.tax_amount
    # Retenciones: las que trae la corrección (explícitas o las propuestas que
    # el usuario aceptó con `recalculate_retentions`). `tax_review` ya exigió
    # que vinieran si la base cambió; sin cambio de base se conservan.
    if any(field in changes for field in RETENTION_FIELDS):
        for kind in ("isr", "iva"):
            rate_field, amount_field = f"retention_{kind}_rate", f"retention_{kind}"
            rate = changes[rate_field] if rate_field in changes else getattr(expense, rate_field)
            amount = changes.get(amount_field) if amount_field in changes else (
                None if rate is not None else getattr(expense, amount_field)
            )
            setattr(expense, rate_field, rate)
            setattr(expense, amount_field, retention_from_rate(expense.subtotal, rate, amount))
    if Decimal(expense.retention_isr) + Decimal(expense.retention_iva) >= Decimal(expense.amount):
        raise ValueError("Las retenciones no pueden ser iguales o mayores que el total.")
    if "tax_treatment" in changes or changes.get("tax_rate") is not None:
        expense.tax_treatment = resolve_treatment(
            expense.tax_rate, changes.get("tax_treatment"), current=expense.tax_treatment
        )
    expense.financial_account_id = account_id
    if "lines" in changes:
        expense_lines.replace_lines(db, org_id, expense, changes["lines"])
    else:
        expense_lines.resync_shares(db, expense)
    db.flush()

    entry = _post_payment(db, org_id, expense, account_id, paid_date, user_id)
    original = next((e for e in live_entries if e.kind == "EGRESO"), live_entries[0] if live_entries else None)
    record_reissue(db, org_id, entry, original, user_id, reason)
    if fiscal_before is not None:
        reason = tax_review.fiscal_reason(reason, fiscal_before, expense, review)
    record_change(db, org_id, expense, "UPDATE", user_id, before=before, after=snapshot(expense), reason=reason)


# R2·HU-04: lo que se corrige de varios gastos a la vez. Nada que mueva dinero.
BULK_FIELDS = ("category_id", "tax_rate", "tax_treatment", "vendor_id", "project_id")
BULK_MAX = 500


def bulk_update_expenses(
    db: Session,
    org_id: str,
    ids: list[str],
    changes: dict,
    user_id: str,
    reason: str,
    dry_run: bool,
) -> dict:
    """Aplica la misma corrección a varios gastos, cada uno con las reglas de
    la corrección individual (estado, mes cerrado, motivo, reclasificación).

    Cada gasto va en su propio punto de guardado: el que no pasa se informa
    con su motivo y no detiene a los demás. Con `dry_run` todo se deshace al
    final y la respuesta es la vista previa exacta de lo que pasaría.
    """
    unknown = [field for field in changes if field not in (*BULK_FIELDS, "confirm_prior_month_tax")]
    if unknown:
        raise ValueError("En lote sólo se corrigen categoría, IVA, proveedor y proyecto.")
    if not changes:
        raise ValueError("Elige qué corregir.")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ValueError("Explica el motivo de la corrección: queda en el historial de cada gasto.")
    unique_ids = list(dict.fromkeys(ids))
    if not unique_ids:
        raise ValueError("Selecciona al menos un gasto.")
    if len(unique_ids) > BULK_MAX:
        raise ValueError(f"Son {len(unique_ids)} gastos; el máximo por lote es {BULK_MAX}.")

    found = {
        expense.id: expense
        for expense in db.query(Expense)
        .filter(Expense.organization_id == org_id, Expense.id.in_(unique_ids))
        .all()
    }
    items: list[dict] = []
    for expense_id in unique_ids:
        expense = found.get(expense_id)
        if expense is None:
            items.append({"id": expense_id, "outcome": "rejected", "detail": "El gasto no existe."})
            continue
        row = {
            "id": expense.id,
            "date": expense.date,
            "description": expense.description,
            "amount": expense.amount,
            "status": expense.status,
        }
        savepoint = db.begin_nested()
        try:
            before = snapshot(expense)
            apply_expense_update(db, org_id, expense, dict(changes), user_id, reason)
            changed = snapshot(expense) != before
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
