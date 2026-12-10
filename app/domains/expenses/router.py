
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.domains.expenses import service
from app.domains.expenses.listing import expense_export_rows, expense_filters, filter_expenses
from app.domains.income.corrections import (
    PREVIEW_REASON,
    correction_needs_authorization,
    gate_amount_correction,
    preview_correction,
)
from app.domains.income.schemas import CorrectionPreview
from app.domains.expenses.schemas import (
    ExpenseBulkUpdate,
    ExpenseCancel,
    ExpenseCreate,
    ExpensePay,
    ExpenseRead,
    ExpenseUpdate,
)
from app.models.contact import Vendor
from app.models.expense import Expense
from app.models.organization import WRITE_ROLES
from app.models.user import User
from app.schemas.common import apply_sort, paginate
from app.security.deps import get_current_org_id, get_current_user, require_role
from app.services import approvals
from app.services.operation_dates import assert_not_future
from app.services import tax_review
from app.services.listing import (
    OperationFilters,
    check_export_size,
    export_response,
    money_total_row,
)

router = APIRouter(prefix="/expenses", tags=["expenses"])


def _vendor_name(db: Session, org_id: str, vendor_id: str | None) -> str | None:
    if not vendor_id:
        return None
    row = db.query(Vendor.name).filter(Vendor.id == vendor_id, Vendor.organization_id == org_id).first()
    return row[0] if row else None


def _expense_summary(
    db: Session, org_id: str, *, amount, vendor_id: str | None, description: str, paying: bool
) -> str:
    verb = "Pago de gasto de" if paying else "Gasto de"
    vendor = _vendor_name(db, org_id, vendor_id)
    recipient = f" a {vendor}" if vendor else ""
    return f"{verb} {approvals.money(amount)}{recipient} · {description.strip()}"


def _get_expense(db: Session, org_id: str, expense_id: str) -> Expense:
    expense = (
        db.query(Expense)
        .filter(Expense.id == expense_id, Expense.organization_id == org_id)
        .first()
    )
    if expense is None:
        raise HTTPException(status_code=404, detail="El gasto no existe.")
    return expense


def _sorted(query, sort: str | None):
    return apply_sort(
        query,
        sort,
        {"date": Expense.date, "amount": Expense.amount},
        (Expense.date.desc(), Expense.created_at.desc()),
    )


@router.get("")
def list_expenses(
    filters: OperationFilters = Depends(expense_filters),
    sort: str | None = Query(default=None, max_length=30),
    non_deductible: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    query = _sorted(filter_expenses(db, org_id, filters, non_deductible=non_deductible), sort)
    # R2·HU-20: la suma de lo filtrado no cuenta lo cancelado, salvo que se pidan sólo cancelados.
    sum_where = None if filters.status == "CANCELLED" else Expense.status != "CANCELLED"
    return paginate(query, limit, offset, ExpenseRead, sum_column=Expense.amount, sum_where=sum_where)


@router.get("/export")
def export_expenses(
    filters: OperationFilters = Depends(expense_filters),
    sort: str | None = Query(default=None, max_length=30),
    non_deductible: bool = Query(default=False),
    file_format: str = Query(default="xlsx", alias="format", pattern="^(xlsx|csv)$"),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Los gastos de la lista, con los mismos filtros, en Excel o CSV."""
    query = _sorted(filter_expenses(db, org_id, filters, non_deductible=non_deductible), sort)
    check_export_size(query)
    rows = expense_export_rows(db, org_id, query)
    return export_response(
        rows=rows,
        total_row=money_total_row(rows),
        file_format=file_format,
        prefix="gastos",
        sheet_title="Gastos",
        start=filters.start,
        end=filters.end,
    )


@router.post("", response_model=ExpenseRead, status_code=201)
def create_expense(
    payload: ExpenseCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    membership=Depends(require_role(WRITE_ROLES)),
):
    # Un gasto que nace pendiente no mueve dinero: se evalúa cuando se paga.
    if payload.status == "PAID":
        # Antes de la bandeja: una autorización con fecha futura sólo fallaría al aprobarse.
        assert_not_future(db, org_id, payload.date)
        waiting = approvals.gate(
            db,
            membership=membership,
            user=user,
            amount=payload.amount,
            kind="EXPENSE",
            payload=payload.model_dump(mode="json"),
            summary=_expense_summary(
                db,
                org_id,
                amount=payload.amount,
                vendor_id=payload.vendor_id,
                description=payload.description,
                paying=False,
            ),
        )
        if waiting is not None:
            return JSONResponse(status_code=202, content=approvals.pending_body(db, waiting))
    expense = service.create_expense(db, org_id, payload, created_by=user.id)
    return ExpenseRead.model_validate(expense)


@router.get("/{expense_id}", response_model=ExpenseRead)
def get_expense(
    expense_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return ExpenseRead.model_validate(_get_expense(db, org_id, expense_id))


@router.post("/{expense_id}/pay", response_model=ExpenseRead)
def pay_expense(
    expense_id: str,
    payload: ExpensePay,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    membership=Depends(require_role(WRITE_ROLES)),
):
    expense = _get_expense(db, org_id, expense_id)
    assert_not_future(db, org_id, payload.date or expense.date)
    waiting = approvals.gate(
        db,
        membership=membership,
        user=user,
        amount=expense.amount,
        kind="EXPENSE_PAYMENT",
        payload={"expense_id": expense.id, **payload.model_dump(mode="json")},
        summary=_expense_summary(
            db,
            org_id,
            amount=expense.amount,
            vendor_id=expense.vendor_id,
            description=expense.description,
            paying=True,
        ),
    )
    if waiting is not None:
        return JSONResponse(status_code=202, content=approvals.pending_body(db, waiting))
    expense = service.pay_expense(db, org_id, expense, payload.financial_account_id, payload.date, user.id)
    return ExpenseRead.model_validate(expense)


@router.post("/{expense_id}/cancel", response_model=ExpenseRead)
def cancel_expense(
    expense_id: str,
    payload: ExpenseCancel,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    expense = _get_expense(db, org_id, expense_id)
    expense = service.cancel_expense(
        db, expense, user.id, payload.reason, on_original_date=payload.reversal_date == "original"
    )
    return ExpenseRead.model_validate(expense)


@router.post("/bulk-update")
def bulk_update_expenses(
    payload: ExpenseBulkUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """R2·HU-04. `dry_run=true` (por omisión) sólo muestra qué pasaría."""
    return service.bulk_update_expenses(
        db,
        org_id,
        payload.ids,
        payload.changes.model_dump(exclude_unset=True),
        user.id,
        payload.reason,
        payload.dry_run,
    )


def _new_amount(expense: Expense, changes: dict):
    """El monto nuevo de un gasto pagado, o None si la corrección no lo cambia."""
    amount = changes.get("amount")
    if expense.status != "PAID" or amount is None or amount == expense.amount:
        return None
    return amount


@router.post("/{expense_id}/correction-preview", response_model=CorrectionPreview)
def preview_expense_correction(
    expense_id: str,
    payload: ExpenseUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    membership=Depends(require_role(WRITE_ROLES)),
):
    """R3-02 (G5): las pólizas y movimientos que registraría la corrección de
    un gasto pagado. Aplica la corrección y la deshace: nada se guarda."""
    expense = _get_expense(db, org_id, expense_id)
    changes = payload.model_dump(exclude_unset=True)
    reason = (changes.pop("reason", None) or "").strip() or PREVIEW_REASON
    new_amount = _new_amount(expense, changes)
    needs_authorization = new_amount is not None and correction_needs_authorization(
        db, membership, expense.amount, new_amount
    )
    # Se muestra como quedaría al confirmar; `tax_review` dice qué confirmar.
    preview_changes, review = tax_review.for_preview(db, org_id, expense, changes)
    result = preview_correction(
        db,
        org_id,
        expense,
        lambda: service.apply_expense_update(db, org_id, expense, preview_changes, user.id, reason),
    )
    return CorrectionPreview(**result, needs_authorization=needs_authorization, tax_review=review)


@router.patch("/{expense_id}", response_model=ExpenseRead)
def patch_expense(
    expense_id: str,
    payload: ExpenseUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    membership=Depends(require_role(WRITE_ROLES)),
):
    expense = _get_expense(db, org_id, expense_id)
    changes = payload.model_dump(exclude_unset=True)
    reason = changes.pop("reason", None)
    new_amount = _new_amount(expense, changes)
    if new_amount is not None:
        # Corregir el monto de lo pagado pasa por la misma autorización que pagarlo.
        gate_amount_correction(
            db,
            membership=membership,
            user=user,
            old_amount=expense.amount,
            new_amount=new_amount,
            summary=f"Corrección de monto de gasto: {approvals.money(expense.amount)} → "
            f"{approvals.money(new_amount)} · {expense.description}",
        )
    expense = service.update_expense(db, org_id, expense, changes, user.id, reason=reason)
    return ExpenseRead.model_validate(expense)


# --- Punto 4 de La Fe: la factura (CFDI) recibida dentro del gasto ---


def _read_upload(file: UploadFile) -> bytes:
    from app.services import attachments as storage

    data = file.file.read(storage.MAX_FILE_BYTES + 1)
    if len(data) > storage.MAX_FILE_BYTES:
        raise HTTPException(status_code=400, detail="El XML pesa más de 10 MB.")
    return data


def _duplicate(error) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(error), "expense_id": error.expense_id})


@router.post("/cfdi-proposal")
def cfdi_proposal(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """Lee el XML de una factura recibida y propone el gasto. No guarda nada."""
    from app.domains.expenses import cfdi

    try:
        return cfdi.proposal(db, org_id, _read_upload(file))
    except cfdi.DuplicateCfdiError as error:
        return _duplicate(error)


class ExpenseCfdiRead(BaseModel):
    expense: ExpenseRead
    warnings: list[str]


@router.post("/{expense_id}/cfdi", response_model=ExpenseCfdiRead)
def attach_cfdi(
    expense_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """Liga la factura al gasto: guarda el XML como adjunto y sus datos (UUID,
    RFC, serie, folio). Si el gasto no tiene proveedor, toma el del RFC."""
    from app.domains.expenses import cfdi
    from app.services import attachments as storage

    expense = _get_expense(db, org_id, expense_id)
    try:
        expense, warnings = cfdi.attach(
            db, org_id, expense, file.filename or "factura.xml", file.content_type, _read_upload(file), user.id
        )
    except cfdi.DuplicateCfdiError as error:
        db.rollback()
        return _duplicate(error)
    except storage.AttachmentError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error
    db.commit()
    db.refresh(expense)
    return ExpenseCfdiRead(expense=ExpenseRead.model_validate(expense), warnings=warnings)


@router.delete("/{expense_id}/cfdi", response_model=ExpenseRead)
def detach_cfdi(
    expense_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """Quita los datos de la factura del gasto (el XML queda en sus adjuntos)."""
    from app.services.change_log import record_change, snapshot

    expense = _get_expense(db, org_id, expense_id)
    before = snapshot(expense)
    for field in ("cfdi_uuid", "cfdi_issuer_rfc", "cfdi_series", "cfdi_folio", "cfdi_date", "cfdi_total"):
        setattr(expense, field, None)
    record_change(db, org_id, expense, "UPDATE", user.id, before=before, after=snapshot(expense))
    db.commit()
    db.refresh(expense)
    return ExpenseRead.model_validate(expense)
