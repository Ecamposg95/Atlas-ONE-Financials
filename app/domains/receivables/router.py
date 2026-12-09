from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case
from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.database import get_db
from app.domains.receivables import service
from app.domains.receivables.schemas import (
    CollectionCreate,
    DebtCancel,
    ReceivableCreate,
    ReceivableRead,
    ReceivableUpdate,
)
from app.domains.income.corrections import PREVIEW_REASON, preview_correction
from app.domains.income.schemas import CorrectionPreview
from app.domains.payables.schemas import PaymentReverse, SettlementRead
from app.models.organization import WRITE_ROLES
from app.models.receivable import Receivable
from app.models.user import User
from app.schemas.common import apply_sort, paginate
from app.services.due_soon import due_soon_end, organization_due_soon_days
from app.security.deps import get_current_org_id, get_current_user, require_role
from app.services.reversals import OperationView

router = APIRouter(prefix="/receivables", tags=["receivables"])


def _get_receivable(db: Session, org_id: str, receivable_id: str) -> Receivable:
    receivable = (
        db.query(Receivable)
        .filter(Receivable.id == receivable_id, Receivable.organization_id == org_id)
        .first()
    )
    if receivable is None:
        raise HTTPException(status_code=404, detail="La cuenta por cobrar no existe.")
    return receivable


@router.get("")
def list_receivables(
    status: str | None = Query(default=None, pattern="^(OPEN|PARTIAL|PAID|CANCELLED|OVERDUE|DUE_SOON)$"),
    q: str | None = Query(default=None, max_length=200),
    business_unit_id: str | None = None,
    fiscal_entity_id: str | None = None,
    sort: str | None = Query(default=None, max_length=30),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    query = db.query(Receivable).filter(Receivable.organization_id == org_id)
    if business_unit_id:
        query = query.filter(Receivable.business_unit_id == business_unit_id)
    if fiscal_entity_id:
        query = query.filter(Receivable.fiscal_entity_id == fiscal_entity_id)
    today = organization_today(db, org_id)
    if status == "OVERDUE":
        query = query.filter(
            Receivable.status.in_(("OPEN", "PARTIAL")),
            Receivable.due_date < today,
        )
    elif status == "DUE_SOON":
        # R2·HU-09.d: de hoy a la anticipación de la empresa (o al domingo).
        query = query.filter(
            Receivable.status.in_(("OPEN", "PARTIAL")),
            Receivable.due_date >= today,
            Receivable.due_date <= due_soon_end(organization_due_soon_days(db, org_id), today),
        )
    elif status in ("OPEN", "PARTIAL"):
        query = query.filter(Receivable.status == status)
    elif status:
        query = query.filter(Receivable.status == status)
    if q:
        query = query.filter(Receivable.description.ilike(f"%{q}%"))
    query = apply_sort(
        query,
        sort,
        {"due_date": Receivable.due_date, "date": Receivable.date, "amount": Receivable.amount},
        (Receivable.due_date.asc(), Receivable.created_at.desc()),
    )
    # R2·HU-20: totales de TODO lo filtrado, no de la página.
    sum_where = None if status == "CANCELLED" else Receivable.status != "CANCELLED"
    open_balance = Receivable.amount - Receivable.amount_paid
    overdue = case(
        (and_(Receivable.status.in_(("OPEN", "PARTIAL")), Receivable.due_date < today), open_balance), else_=0
    )
    return paginate(
        query,
        limit,
        offset,
        ReceivableRead,
        sum_column=Receivable.amount,
        sum_where=sum_where,
        sums={"total_balance": open_balance, "total_overdue": overdue},
    )


@router.post("", response_model=ReceivableRead, status_code=201)
def create_receivable(
    payload: ReceivableCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    receivable = service.create_receivable(db, org_id, payload, created_by=user.id)
    return ReceivableRead.model_validate(receivable)


@router.get("/{receivable_id}", response_model=ReceivableRead)
def get_receivable(
    receivable_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return ReceivableRead.model_validate(_get_receivable(db, org_id, receivable_id))


@router.patch("/{receivable_id}", response_model=ReceivableRead)
def update_receivable(
    receivable_id: str,
    payload: ReceivableUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """Datos para el CFDI y, desde G6a, la corrección de la cuenta: fecha,
    monto e IVA con reverso del devengo en su fecha original (piden motivo);
    cliente, concepto, vencimiento y notas sólo cambian el dato."""
    receivable = _get_receivable(db, org_id, receivable_id)
    changes = payload.model_dump(exclude_unset=True)
    reason = changes.pop("reason", None)
    if not any(field in changes for field in service.REPOST_FIELDS + service.PLAIN_FIELDS):
        # Sólo CFDI: el camino de siempre, editable en cualquier estado.
        return ReceivableRead.model_validate(service.update_receivable_fiscal(db, org_id, receivable, changes, user.id))
    try:
        receivable = service.update_receivable(db, org_id, receivable_id, changes, user.id, reason)
    except LookupError as error:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(error)) from error
    return ReceivableRead.model_validate(receivable)


@router.post("/{receivable_id}/correction-preview", response_model=CorrectionPreview)
def preview_receivable_correction(
    receivable_id: str,
    payload: ReceivableUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """G6a: las pólizas que registraría la corrección. Aplica y deshace: nada se guarda."""
    receivable = _get_receivable(db, org_id, receivable_id)
    changes = payload.model_dump(exclude_unset=True)
    reason = (changes.pop("reason", None) or "").strip() or PREVIEW_REASON
    view = OperationView(receivable)
    result = preview_correction(
        db,
        org_id,
        view,
        lambda: service.apply_receivable_update(db, org_id, receivable_id, changes, user.id, reason),
    )
    return CorrectionPreview(**result)


@router.post("/{receivable_id}/collect", response_model=ReceivableRead)
def collect_receivable(
    receivable_id: str,
    payload: CollectionCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    receivable = _get_receivable(db, org_id, receivable_id)
    receivable = service.collect_receivable(
        db, org_id, receivable, payload.amount, payload.financial_account_id, payload.date, user.id
    )
    return ReceivableRead.model_validate(receivable)


@router.post("/{receivable_id}/cancel", response_model=ReceivableRead)
def cancel_receivable(
    receivable_id: str,
    payload: DebtCancel,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    receivable = _get_receivable(db, org_id, receivable_id)
    receivable = service.cancel_receivable(db, org_id, receivable, user.id, payload.reason)
    return ReceivableRead.model_validate(receivable)


@router.get("/{receivable_id}/collections", response_model=list[SettlementRead])
def list_collections(
    receivable_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    receivable = _get_receivable(db, org_id, receivable_id)
    return [SettlementRead.model_validate(item) for item in service.list_collections(db, org_id, receivable)]


@router.post("/{receivable_id}/collections/{collection_id}/reverse", response_model=ReceivableRead)
def reverse_collection(
    receivable_id: str,
    collection_id: str,
    payload: PaymentReverse,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """R2·HU-02.a: revierte un solo cobro; la cuenta sigue viva con su saldo de vuelta."""
    _get_receivable(db, org_id, receivable_id)
    try:
        receivable = service.reverse_collection(db, org_id, receivable_id, collection_id, user.id, payload.reason)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return ReceivableRead.model_validate(receivable)
