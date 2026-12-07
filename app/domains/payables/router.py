from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import and_, case
from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.database import get_db
from app.domains.contacts.groups import check_vendor_ids, vendors_in_group
from app.domains.payables import service
from app.domains.payables.schemas import (
    DebtCancel,
    PayableCreate,
    PayableRead,
    PayableUpdate,
    PaymentCreate,
    PaymentReverse,
    SettlementRead,
)
from app.models.contact import Vendor
from app.models.organization import WRITE_ROLES
from app.models.payable import Payable
from app.models.user import User
from app.schemas.common import apply_sort, paginate
from app.services.due_soon import due_soon_end, organization_due_soon_days
from app.security.deps import get_current_org_id, get_current_user, require_role
from app.services import approvals
from app.services.operation_dates import WHEN_IT_HAPPENS_HINT, assert_not_future

router = APIRouter(prefix="/payables", tags=["payables"])


def _get_payable(db: Session, org_id: str, payable_id: str) -> Payable:
    payable = (
        db.query(Payable)
        .filter(Payable.id == payable_id, Payable.organization_id == org_id)
        .first()
    )
    if payable is None:
        raise HTTPException(status_code=404, detail="La cuenta por pagar no existe.")
    return payable


@router.get("")
def list_payables(
    # UNPAID: con saldo (abiertas y parciales), vencidas o no.
    status: str | None = Query(default=None, pattern="^(OPEN|PARTIAL|PAID|CANCELLED|OVERDUE|UNPAID|DUE_SOON)$"),
    q: str | None = Query(default=None, max_length=200),
    # R2·HU-08.a: uno o varios (?vendor_id=a&vendor_id=b); uno solo sigue valiendo.
    vendor_id: list[str] = Query(default=[]),
    vendor_group: str | None = Query(default=None, max_length=80),
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    sort: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    query = db.query(Payable).filter(Payable.organization_id == org_id)
    if business_unit_id:
        query = query.filter(Payable.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        query = query.filter(Payable.fiscal_entity_id == fiscal_entity_id)
    vendor_ids = check_vendor_ids(vendor_id)
    if vendor_ids:
        query = query.filter(Payable.vendor_id.in_(vendor_ids))
    if vendor_group and vendor_group.strip():
        query = query.filter(Payable.vendor_id.in_(vendors_in_group(org_id, vendor_group)))
    today = organization_today(db, org_id)
    if status == "UNPAID":
        query = query.filter(Payable.status.in_(("OPEN", "PARTIAL")))
    elif status == "OVERDUE":
        query = query.filter(
            Payable.status.in_(("OPEN", "PARTIAL")),
            Payable.due_date < today,
        )
    elif status == "DUE_SOON":
        # R2·HU-09.d: de hoy a la anticipación de la empresa (o al domingo).
        query = query.filter(
            Payable.status.in_(("OPEN", "PARTIAL")),
            Payable.due_date >= today,
            Payable.due_date <= due_soon_end(organization_due_soon_days(db, org_id), today),
        )
    elif status:
        query = query.filter(Payable.status == status)
    if q:
        query = query.filter(Payable.description.ilike(f"%{q}%"))
    query = apply_sort(
        query,
        sort,
        {"due_date": Payable.due_date, "date": Payable.date, "amount": Payable.amount},
        (Payable.due_date.asc(), Payable.created_at.desc()),
    )
    # R2·HU-20: totales de TODO lo filtrado, no de la página.
    sum_where = None if status == "CANCELLED" else Payable.status != "CANCELLED"
    open_balance = Payable.amount - Payable.amount_paid
    overdue = case(
        (and_(Payable.status.in_(("OPEN", "PARTIAL")), Payable.due_date < today), open_balance), else_=0
    )
    return paginate(
        query,
        limit,
        offset,
        PayableRead,
        sum_column=Payable.amount,
        sum_where=sum_where,
        sums={"total_balance": open_balance, "total_overdue": overdue},
    )


@router.post("", response_model=PayableRead, status_code=201)
def create_payable(
    payload: PayableCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    payable = service.create_payable(db, org_id, payload, created_by=user.id)
    return PayableRead.model_validate(payable)


@router.get("/{payable_id}", response_model=PayableRead)
def get_payable(
    payable_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return PayableRead.model_validate(_get_payable(db, org_id, payable_id))


@router.post("/{payable_id}/pay", response_model=PayableRead)
def pay_payable(
    payable_id: str,
    payload: PaymentCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    membership=Depends(require_role(WRITE_ROLES)),
):
    payable = _get_payable(db, org_id, payable_id)
    # Antes de la bandeja: una autorización que no cabe en el saldo sólo
    # fallaría al aprobarse.
    service.ensure_payment_fits(db, org_id, payable, payload.amount)
    assert_not_future(db, org_id, payload.date, WHEN_IT_HAPPENS_HINT)
    waiting = approvals.gate(
        db,
        membership=membership,
        user=user,
        amount=payload.amount,
        kind="PAYABLE_PAYMENT",
        payload={"payable_id": payable.id, **payload.model_dump(mode="json")},
        summary=_payment_summary(db, org_id, payable, payload.amount),
    )
    if waiting is not None:
        return JSONResponse(status_code=202, content=approvals.pending_body(db, waiting))
    payable = service.pay_payable(
        db, org_id, payable, payload.amount, payload.financial_account_id, payload.date, user.id
    )
    return PayableRead.model_validate(payable)


def _payment_summary(db: Session, org_id: str, payable: Payable, amount) -> str:
    row = (
        db.query(Vendor.name)
        .filter(Vendor.id == payable.vendor_id, Vendor.organization_id == org_id)
        .first()
    )
    recipient = f" a {row[0]}" if row else ""
    return f"Pago de {approvals.money(amount)}{recipient} · {payable.description}"


@router.post("/{payable_id}/cancel", response_model=PayableRead)
def cancel_payable(
    payable_id: str,
    payload: DebtCancel,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    payable = _get_payable(db, org_id, payable_id)
    payable = service.cancel_payable(
        db, org_id, payable, user.id, payload.reason, on_original_date=payload.reversal_date == "original"
    )
    return PayableRead.model_validate(payable)


@router.patch("/{payable_id}", response_model=PayableRead)
def update_payable(
    payable_id: str,
    payload: PayableUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """R3-04: monto y fecha reemiten el registro con reverso; lo demás sólo cambia el dato."""
    _get_payable(db, org_id, payable_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"reason"})
    payable = service.update_payable(db, org_id, payable_id, changes, user.id, payload.reason)
    return PayableRead.model_validate(payable)


@router.get("/{payable_id}/payments", response_model=list[SettlementRead])
def list_payments(
    payable_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    payable = _get_payable(db, org_id, payable_id)
    return [SettlementRead.model_validate(item) for item in service.list_payments(db, org_id, payable)]


@router.post("/{payable_id}/payments/{payment_id}/reverse", response_model=PayableRead)
def reverse_payment(
    payable_id: str,
    payment_id: str,
    payload: PaymentReverse,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """R2·HU-02.a: revierte un solo pago; la cuenta sigue viva con su saldo de vuelta."""
    _get_payable(db, org_id, payable_id)
    try:
        payable = service.reverse_payment(db, org_id, payable_id, payment_id, user.id, payload.reason)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return PayableRead.model_validate(payable)
