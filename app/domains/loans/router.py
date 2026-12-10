from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.database import get_db
from app.domains.loans import service
from app.domains.loans.schemas import (
    InsuranceAccrualCreate,
    InsuranceAccrualRead,
    LoanCreate,
    LoanPaymentCreate,
    LoanPaymentRead,
    LoanRead,
    LoanUpdate,
    ReasonBody,
)
from app.models.loan import Loan, LoanInsuranceAccrual, LoanPayment
from app.models.organization import ACCOUNTING_ROLES, WRITE_ROLES
from app.models.user import User
from app.security.deps import get_current_org_id, get_current_user, require_role

router = APIRouter(prefix="/loans", tags=["loans"])


def _read(loan: Loan, db: Session) -> dict:
    return {
        **{c.name: getattr(loan, c.name) for c in loan.__table__.columns},
        "monthly_payment": service.monthly_payment(
            loan.principal, loan.annual_rate, loan.term_months
        ),
        "paid_principal": Decimal(loan.principal) - Decimal(loan.outstanding),
        "financial_lock": service.financial_lock_reason(db, loan.organization_id, loan),
        "prepaid_insurance": service.prepaid_balance(db, loan.organization_id, loan),
    }


def _get_loan(db: Session, org_id: str, loan_id: str) -> Loan:
    loan = db.query(Loan).filter(Loan.id == loan_id, Loan.organization_id == org_id).first()
    if loan is None:
        raise HTTPException(status_code=404, detail="El préstamo no existe.")
    return loan


@router.get("")
def list_loans(
    status: str | None = Query(default=None, pattern="^(ACTIVE|PAID|CANCELLED)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    query = db.query(Loan).filter(Loan.organization_id == org_id)
    if status:
        query = query.filter(Loan.status == status)
    total = query.count()
    rows = query.order_by(Loan.start_date.desc()).limit(limit).offset(offset).all()
    return {
        "items": [_read(loan, db) for loan in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/summary")
def summary(
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return service.summary(db, org_id)


@router.get("/upcoming")
def upcoming(
    days: int = Query(default=45, ge=1, le=366),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Cuotas de préstamos por vencer (y vencidas sin pagar). Sólo lectura:
    Por pagar las muestra, pero no son cuentas por pagar (la deuda vive en 2300)."""
    items = service.upcoming_installments(db, org_id, today=organization_today(db, org_id), days=days)
    return {"items": items, "total": len(items), "limit": len(items), "offset": 0}


@router.post("", response_model=LoanRead, status_code=201)
def create_loan(
    payload: LoanCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(WRITE_ROLES)),
):
    try:
        loan = service.create_loan(
            db,
            org_id,
            lender=payload.lender,
            description=payload.description,
            principal=payload.principal,
            annual_rate=payload.annual_rate,
            term_months=payload.term_months,
            start_date=payload.start_date,
            financial_account_id=payload.financial_account_id,
            payment_day=payload.payment_day,
            notes=payload.notes,
            user_id=user.id,
            contract_folio=payload.contract_folio,
            interest_vat_mode=payload.interest_vat_mode,
            interest_vat_rate=payload.interest_vat_rate,
            insurance_mode=payload.insurance_mode,
            insurance_amount=payload.insurance_amount,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _read(loan, db)


@router.patch("/{loan_id}", response_model=LoanRead)
def update_loan(
    loan_id: str,
    payload: LoanUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(WRITE_ROLES)),
):
    loan = _get_loan(db, org_id, loan_id)
    changes = payload.model_dump(exclude_unset=True)
    reason = changes.pop("reason", None)
    try:
        loan = service.update_loan(db, org_id, loan, changes, reason=reason, user_id=user.id)
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _read(loan, db)


@router.get("/{loan_id}/schedule")
def schedule(
    loan_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    loan = _get_loan(db, org_id, loan_id)
    return {
        "loan_id": loan.id,
        "monthly_payment": service.monthly_payment(
            loan.principal, loan.annual_rate, loan.term_months
        ),
        "interest_vat_mode": loan.interest_vat_mode,
        "insurance_mode": loan.insurance_mode,
        "rows": service.loan_schedule(loan),
    }


@router.get("/{loan_id}/payments")
def payments(
    loan_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    _get_loan(db, org_id, loan_id)
    rows = (
        db.query(LoanPayment)
        .filter(LoanPayment.organization_id == org_id, LoanPayment.loan_id == loan_id)
        .order_by(LoanPayment.date.desc())
        .all()
    )
    items = [LoanPaymentRead.model_validate(row) for row in rows]
    return {"items": items, "total": len(items), "limit": len(items), "offset": 0}


@router.post("/{loan_id}/pay", response_model=LoanPaymentRead, status_code=201)
def pay(
    loan_id: str,
    payload: LoanPaymentCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(WRITE_ROLES)),
):
    loan = _get_loan(db, org_id, loan_id)
    try:
        return service.register_payment(
            db,
            org_id,
            loan,
            amount=payload.amount,
            financial_account_id=payload.financial_account_id,
            date=payload.date or organization_today(db, org_id),
            user_id=user.id,
            interest=payload.interest,
            interest_vat=payload.interest_vat,
            insurance=payload.insurance,
            installment_number=payload.installment_number,
        )
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/{loan_id}/suggest-payment")
def suggest_payment(
    loan_id: str,
    amount: Decimal | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Desglose sugerido del siguiente pago (capital, interés, IVA, seguro)."""
    loan = _get_loan(db, org_id, loan_id)
    return service.suggest_payment(db, org_id, loan, amount)


@router.post("/{loan_id}/payments/{payment_id}/reverse", response_model=LoanPaymentRead)
def reverse_payment(
    loan_id: str,
    payment_id: str,
    payload: ReasonBody,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(ACCOUNTING_ROLES)),
):
    """Revierte un pago con póliza espejo en su fecha (mes abierto)."""
    loan = _get_loan(db, org_id, loan_id)
    payment = (
        db.query(LoanPayment)
        .filter(LoanPayment.id == payment_id, LoanPayment.loan_id == loan.id, LoanPayment.organization_id == org_id)
        .first()
    )
    if payment is None:
        raise HTTPException(status_code=404, detail="El pago no existe.")
    try:
        return service.reverse_payment(db, org_id, loan, payment, reason=payload.reason, user_id=user.id)
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/{loan_id}/cancel", response_model=LoanRead)
def cancel_loan(
    loan_id: str,
    payload: ReasonBody,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(ACCOUNTING_ROLES)),
):
    """Cancela un préstamo sin pagos vigentes con la póliza espejo de su alta."""
    loan = _get_loan(db, org_id, loan_id)
    try:
        loan = service.cancel_loan(db, org_id, loan, reason=payload.reason, user_id=user.id)
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error
    return _read(loan, db)


@router.get("/{loan_id}/insurance-accruals")
def insurance_accruals(
    loan_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    _get_loan(db, org_id, loan_id)
    rows = (
        db.query(LoanInsuranceAccrual)
        .filter(LoanInsuranceAccrual.organization_id == org_id, LoanInsuranceAccrual.loan_id == loan_id)
        .order_by(LoanInsuranceAccrual.year.desc(), LoanInsuranceAccrual.month.desc())
        .all()
    )
    items = [InsuranceAccrualRead.model_validate(row) for row in rows]
    return {"items": items, "total": len(items), "limit": len(items), "offset": 0}


@router.post("/{loan_id}/insurance-accruals", response_model=InsuranceAccrualRead)
def accrue_insurance(
    loan_id: str,
    payload: InsuranceAccrualCreate,
    response: Response,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(ACCOUNTING_ROLES)),
):
    """«Devengar seguro del mes» (1350 → 5920). Idempotente por mes: si ya se
    devengó, devuelve el existente con 200; si se crea, 201."""
    loan = _get_loan(db, org_id, loan_id)
    try:
        accrual, created = service.accrue_insurance(
            db, org_id, loan, year=payload.year, month=payload.month, amount=payload.amount, user_id=user.id
        )
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error
    response.status_code = 201 if created else 200
    return accrual
