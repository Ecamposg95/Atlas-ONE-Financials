from datetime import date as date_type
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.domains.financial_accounts import equity_regularization, linked_settlements, settlements
from app.domains.financial_accounts.schemas import (
    FinancialAccountCreate,
    FinancialAccountRead,
    FinancialAccountUpdate,
    LinkedSettlementPreview,
    LinkedSettlementPreviewRequest,
    LinkedSettlementRequest,
    SettlementCandidates,
    SettlementCreate,
    SettlementFeeTaxUpdate,
    SettlementRead,
)
from app.domains.financial_accounts.service import create_financial_account, validate_settlement_account
from app.domains.opening import processor_close
from app.domains.opening import service as opening_service
from app.domains.opening.schemas import (
    AccountOpeningAdjustment,
    OpeningFromBalanceApply,
    OpeningFromBalancePreview,
    ProcessorCutoffCloseApply,
    ProcessorCutoffCloseRead,
    ProcessorCutoffCloseReverse,
    ProcessorCutoffPreview,
)
from app.models.financial_account import AVAILABLE_ACCOUNT_TYPES, FinancialAccount
from app.models.organization import ACCOUNTING_ROLES, ROLE_ADMIN, ROLE_OWNER, WRITE_ROLES
from app.models.user import User
from app.security.deps import get_current_org_id, get_current_user, require_role
from app.services.change_log import record_change, snapshot
from app.services.dimensions import validate_dimensions

router = APIRouter(prefix="/accounts", tags=["accounts"])

# Liquidar y cancelar liquidaciones mueve dinero entre instrumentos y toca
# resultados: lo hacen quienes administran la empresa.
SETTLEMENT_ROLES = (ROLE_OWNER, ROLE_ADMIN)


def _get_account(db: Session, org_id: str, account_id: str) -> FinancialAccount:
    account = (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.id == account_id,
            FinancialAccount.organization_id == org_id,
            FinancialAccount.deleted_at.is_(None),
        )
        .first()
    )
    if account is None:
        raise HTTPException(status_code=404, detail="La cuenta de dinero no existe.")
    return account


@router.get("", response_model=list[FinancialAccountRead])
def list_accounts(
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    accounts = (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.organization_id == org_id,
            FinancialAccount.deleted_at.is_(None),
        )
        .order_by(FinancialAccount.created_at)
        .all()
    )
    return [FinancialAccountRead.model_validate(account) for account in accounts]


CONTROL_DENIED = "Sólo dueño, administrador o contador marcan una cuenta como de control."


def _assert_can_mark_control(membership) -> None:
    """Sacar una cuenta del Disponible cambia la cifra que ve la empresa (L3-4)."""
    if membership.role not in ACCOUNTING_ROLES:
        raise HTTPException(status_code=403, detail=CONTROL_DENIED)


def _assert_can_archive(db: Session, org_id: str, account: FinancialAccount) -> None:
    """Archivar sólo oculta la cuenta: sus movimientos y reportes se conservan.
    Con saldo no se archiva, porque ese dinero (o deuda) desaparecería de la
    vista sin dejar de existir en el libro (punto 1 de La Fe, ola 4)."""
    balance = Decimal(account.current_balance or 0)
    if balance != 0:
        raise HTTPException(
            status_code=409,
            detail=(
                f"«{account.name}» tiene saldo de ${balance:,.2f}. Para archivarla déjala en $0.00 "
                "con un traspaso a otra cuenta o con un ajuste, y vuelve a intentarlo."
            ),
        )
    processor = (
        db.query(FinancialAccount)
        .filter(
            FinancialAccount.organization_id == org_id,
            FinancialAccount.settlement_account_id == account.id,
            FinancialAccount.active.is_(True),
            FinancialAccount.deleted_at.is_(None),
        )
        .first()
    )
    if processor is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"«{processor.name}» liquida en «{account.name}». Cambia su banco de liquidación "
                "antes de archivar esta cuenta."
            ),
        )


@router.post("", response_model=FinancialAccountRead, status_code=201)
def create_account(
    payload: FinancialAccountCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    if payload.counts_as_available is False and payload.type in AVAILABLE_ACCOUNT_TYPES:
        _assert_can_mark_control(_membership)
    account = create_financial_account(
        db,
        organization_id=org_id,
        name=payload.name,
        account_type=payload.type,
        opening_balance=payload.opening_balance,
        institution=payload.institution,
        last_four=payload.last_four,
        credit_limit=payload.credit_limit,
        created_by=user.id,
        business_unit_id=payload.business_unit_id,
        fee_rate=payload.fee_rate,
        settlement_days=payload.settlement_days,
        settlement_account_id=payload.settlement_account_id,
        counts_as_available=payload.counts_as_available,
        fee_tax_rate=payload.fee_tax_rate,
    )
    record_change(db, org_id, account, "CREATE", user.id)
    db.commit()
    db.refresh(account)
    return FinancialAccountRead.model_validate(account)


@router.get("/{account_id}", response_model=FinancialAccountRead)
def get_account(
    account_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return FinancialAccountRead.model_validate(_get_account(db, org_id, account_id))


@router.patch("/{account_id}", response_model=FinancialAccountRead)
def update_account(
    account_id: str,
    payload: FinancialAccountUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    account = _get_account(db, org_id, account_id)
    before = snapshot(account)
    changes = payload.model_dump(exclude_unset=True)
    validate_dimensions(db, org_id, changes.get("business_unit_id"), None)
    if changes.get("settlement_account_id"):
        validate_settlement_account(db, org_id, changes["settlement_account_id"])
    if account.type != "PROCESSOR":
        # Tasa, días y banco destino sólo tienen sentido en un procesador.
        for field in ("fee_rate", "settlement_days", "settlement_account_id", "fee_tax_rate"):
            changes.pop(field, None)
    if "fee_tax_rate" in changes and changes["fee_tax_rate"] is None:
        changes.pop("fee_tax_rate")
    if changes.get("counts_as_available") is None or account.type not in AVAILABLE_ACCOUNT_TYPES:
        # Sólo efectivo, bancos y otros pueden ser cuenta de control (L3-4).
        changes.pop("counts_as_available", None)
    if "counts_as_available" in changes and changes["counts_as_available"] != account.counts_as_available:
        _assert_can_mark_control(_membership)
    if changes.get("active") is None:
        changes.pop("active", None)
    elif changes["active"] is False and account.active:
        _assert_can_archive(db, org_id, account)
    for field, value in changes.items():
        setattr(account, field, value)
    record_change(db, org_id, account, "UPDATE", user.id, before=before, after=snapshot(account))
    db.commit()
    db.refresh(account)
    return FinancialAccountRead.model_validate(account)


@router.post("/{account_id}/opening-adjustment", response_model=FinancialAccountRead)
def adjust_opening(
    account_id: str,
    payload: AccountOpeningAdjustment,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Corrige el saldo de apertura al corte: movimiento de ajuste + póliza contra 3901."""
    account = _get_account(db, org_id, account_id)
    try:
        opening_service.adjust_account_opening(
            db,
            org_id,
            account.id,
            target=payload.target_opening_balance,
            reason=payload.reason,
            status=payload.status,
            note=payload.note,
            user_id=user.id,
        )
    except ValueError:
        db.rollback()
        raise
    db.commit()
    db.refresh(account)
    return FinancialAccountRead.model_validate(account)


@router.get("/{account_id}/opening-adjustment/from-balance", response_model=OpeningFromBalancePreview)
def preview_opening_from_balance(
    account_id: str,
    balance: Decimal = Query(ge=0, max_digits=14, decimal_places=2, allow_inf_nan=False),
    as_of: date_type = Query(),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Vista previa de «Cuadrar con el saldo de hoy»: la apertura al corte que deja la cuenta en `balance`."""
    account = _get_account(db, org_id, account_id)
    preview = opening_service.opening_from_balance(
        db, org_id, account.id, balance=balance, as_of=as_of, account=account
    )
    return OpeningFromBalancePreview(**preview)


@router.post("/{account_id}/opening-adjustment/from-balance", response_model=FinancialAccountRead)
def adjust_opening_from_balance(
    account_id: str,
    payload: OpeningFromBalanceApply,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Cuadra con el saldo real: ajusta la apertura al corte a `saldo − movimientos del periodo`."""
    account = _get_account(db, org_id, account_id)
    try:
        opening_service.adjust_opening_from_balance(
            db,
            org_id,
            account.id,
            balance=payload.balance,
            as_of=payload.as_of,
            reason=payload.reason,
            status=payload.status,
            note=payload.note,
            user_id=user.id,
        )
    except ValueError:
        db.rollback()
        raise
    db.commit()
    db.refresh(account)
    return FinancialAccountRead.model_validate(account)


# --- Liquidaciones de procesadores (NetPay → banco) ---


def _processor_or_404(db: Session, org_id: str, account_id: str) -> FinancialAccount:
    try:
        return settlements.get_processor(db, org_id, account_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))


@router.get("/{account_id}/settlements")
def list_settlements(
    account_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    processor = _processor_or_404(db, org_id, account_id)
    query = settlements.settlements_query(db, org_id, processor.id)
    return {
        "items": [_settlement_read(db, row) for row in query.limit(limit).offset(offset).all()],
        "total": query.count(),
        "limit": limit,
        "offset": offset,
    }


def _settlement_read(db: Session, settlement) -> SettlementRead:
    """La liquidación con el IVA de su comisión (NP3b)."""
    return SettlementRead.model_validate(settlement).model_copy(update=settlements.fee_details(db, settlement))


@router.post("/{account_id}/settlements", response_model=SettlementRead, status_code=201)
def create_settlement(
    account_id: str,
    payload: SettlementCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(SETTLEMENT_ROLES)),
):
    processor = _processor_or_404(db, org_id, account_id)
    try:
        settlement = settlements.create_settlement(
            db,
            org_id,
            processor,
            date=payload.date,
            gross_amount=payload.gross_amount,
            fee_amount=payload.fee_amount,
            bank_account_id=payload.bank_account_id,
            reference=payload.reference,
            notes=payload.notes,
            user_id=user.id,
            fee_tax_rate=payload.fee_tax_rate,
        )
    except settlements.SettlementConflictError as error:
        raise HTTPException(status_code=409, detail=str(error))
    db.commit()
    db.refresh(settlement)
    return _settlement_read(db, settlement)


@router.get("/{account_id}/settlement-candidates", response_model=SettlementCandidates)
def settlement_candidates(
    account_id: str,
    start: date_type = Query(),
    end: date_type = Query(),
    bank_account_id: str | None = Query(default=None, max_length=36),
    amount: Decimal | None = Query(default=None, gt=0, max_digits=14, decimal_places=2, allow_inf_nan=False),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """NP4 · Cruce de sólo lectura: las entradas del banco del rango y qué es
    cada una (ya ligada, traspaso desde el procesador, venta que podría ser el
    depósito duplicado u otra)."""
    processor = _processor_or_404(db, org_id, account_id)
    try:
        return linked_settlements.candidates(
            db, org_id, processor, bank_account_id=bank_account_id, start=start, end=end, amount=amount
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))


@router.post("/{account_id}/settlements/linked/preview", response_model=LinkedSettlementPreview)
def preview_linked_settlement(
    account_id: str,
    payload: LinkedSettlementPreviewRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(SETTLEMENT_ROLES)),
):
    """NP4: lo que haría liquidar contra un movimiento que ya está en el banco. No guarda nada."""
    processor = _processor_or_404(db, org_id, account_id)
    try:
        return linked_settlements.plan(
            db,
            org_id,
            processor,
            transaction_id=payload.transaction_id,
            fee_amount=payload.fee_amount,
            fee_tax_rate=payload.fee_tax_rate,
            bank_account_id=payload.bank_account_id,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except settlements.SettlementConflictError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.post("/{account_id}/settlements/linked", response_model=SettlementRead, status_code=201)
def create_linked_settlement(
    account_id: str,
    payload: LinkedSettlementRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(SETTLEMENT_ROLES)),
):
    """NP4: la liquidación del depósito que ya está en el banco, sin crear otro."""
    processor = _processor_or_404(db, org_id, account_id)
    try:
        settlement = linked_settlements.create_linked_settlement(
            db,
            org_id,
            processor,
            transaction_id=payload.transaction_id,
            fee_amount=payload.fee_amount,
            user_id=user.id,
            fee_tax_rate=payload.fee_tax_rate,
            bank_account_id=payload.bank_account_id,
            reference=payload.reference,
            notes=payload.notes,
            reason=payload.reason,
            confirm_duplicate_income=payload.confirm_duplicate_income,
        )
    except LookupError as error:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(error))
    except (settlements.SettlementConflictError, linked_settlements.DuplicateIncomeConfirmationRequired) as error:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(error))
    except ValueError:
        db.rollback()
        raise
    db.commit()
    db.refresh(settlement)
    return _settlement_read(db, settlement)


@router.delete("/{account_id}/settlements/{settlement_id}", response_model=SettlementRead)
def cancel_settlement(
    account_id: str,
    settlement_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(SETTLEMENT_ROLES)),
):
    processor = _processor_or_404(db, org_id, account_id)
    try:
        settlement = settlements.get_settlement(db, org_id, processor.id, settlement_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    settlement = settlements.cancel_settlement(db, org_id, settlement, user.id)
    db.commit()
    db.refresh(settlement)
    return _settlement_read(db, settlement)


@router.patch("/{account_id}/settlements/{settlement_id}/fee-tax", response_model=SettlementRead)
def correct_settlement_fee_tax(
    account_id: str,
    settlement_id: str,
    payload: SettlementFeeTaxUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """NP3b: corrige el IVA de la comisión según su comprobante, sin mover dinero."""
    processor = _processor_or_404(db, org_id, account_id)
    try:
        settlement = settlements.get_settlement(db, org_id, processor.id, settlement_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    settlements.correct_fee_tax(db, org_id, settlement, payload.fee_tax_rate, payload.reason, user.id)
    db.commit()
    db.refresh(settlement)
    return _settlement_read(db, settlement)


# --- Cierre del procesador al corte (L3-3) ---


def _cutoff_preview(db: Session, org_id: str, account_id: str) -> ProcessorCutoffPreview:
    try:
        data = processor_close.preview(db, org_id, account_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return ProcessorCutoffPreview(
        processor_account_id=data.processor.id,
        processor_name=data.processor.name,
        cutoff_date=data.cutoff,
        amount=data.amount,
        opening_balance=data.opening_balance,
        before_cutoff=data.before_cutoff,
        after_cutoff=data.after_cutoff,
        current_balance=data.current_balance,
        can_close=data.active_close is None and data.amount > 0,
        active_close=ProcessorCutoffCloseRead.model_validate(data.active_close) if data.active_close else None,
    )


@router.get("/{account_id}/cutoff-close", response_model=ProcessorCutoffPreview)
def preview_cutoff_close(
    account_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Cuánto trae el procesador al iniciar el día del corte y si ya está cerrado. No escribe."""
    return _cutoff_preview(db, org_id, account_id)


@router.post("/{account_id}/cutoff-close", response_model=ProcessorCutoffPreview, status_code=201)
def apply_cutoff_close(
    account_id: str,
    payload: ProcessorCutoffCloseApply,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Deja el procesador en $0 al corte: póliza Dr 3901 / Cr 1110 fechada en el corte."""
    try:
        processor_close.close_at_cutoff(db, org_id, account_id, reason=payload.reason, user_id=user.id)
    except LookupError as error:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError:
        db.rollback()
        raise
    db.commit()
    return _cutoff_preview(db, org_id, account_id)


@router.post("/{account_id}/cutoff-close/{close_id}/reverse", response_model=ProcessorCutoffPreview)
def reverse_cutoff_close(
    account_id: str,
    close_id: str,
    payload: ProcessorCutoffCloseReverse,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Deshace el cierre con su póliza espejo y el movimiento inverso, en la fecha del corte."""
    try:
        close = processor_close.get_close(db, org_id, account_id, close_id)
        processor_close.reverse_close(db, org_id, close, reason=payload.reason, user_id=user.id)
    except LookupError as error:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError:
        db.rollback()
        raise
    db.commit()
    return _cutoff_preview(db, org_id, account_id)


# --- Regularizar contra patrimonio (L4-5) ---


class EquityRegularizationInput(BaseModel):
    equity_account_id: str = Field(min_length=1)
    date: date_type
    # Por omisión, todo el saldo (deja la cuenta en $0.00).
    amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2, allow_inf_nan=False)


class EquityRegularizationCreate(EquityRegularizationInput):
    reason: str = Field(min_length=1, max_length=400)


class EquityRegularizationLine(BaseModel):
    code: str
    name: str
    debit: Decimal
    credit: Decimal


class EquityRegularizationPreviewRead(BaseModel):
    account_id: str
    account_name: str
    equity_account_id: str
    equity_account_code: str
    equity_account_name: str
    date: date_type
    balance_before: Decimal
    delta: Decimal
    balance_after: Decimal
    lines: list[EquityRegularizationLine]
    explanation: str


class EquityRegularizationRead(BaseModel):
    id: str
    date: date_type
    delta: Decimal
    equity_code: str | None
    description: str
    folio: str
    journal_entry_id: str
    reversed: bool
    reversal_folio: str | None


class EquityRegularizationReverse(BaseModel):
    reason: str = Field(min_length=1, max_length=400)
    date: date_type | None = None


@router.post("/{account_id}/equity-regularization/preview", response_model=EquityRegularizationPreviewRead)
def preview_equity_regularization(
    account_id: str,
    payload: EquityRegularizationInput,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """La póliza contra patrimonio que se asentaría. No escribe nada."""
    try:
        data = equity_regularization.preview(
            db, org_id, account_id, equity_account_id=payload.equity_account_id, day=payload.date, amount=payload.amount
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return EquityRegularizationPreviewRead(
        account_id=data.account.id,
        account_name=data.account.name,
        equity_account_id=data.equity_account.id,
        equity_account_code=data.equity_account.code,
        equity_account_name=data.equity_account.name,
        date=data.date,
        balance_before=data.balance_before,
        delta=data.delta,
        balance_after=data.balance_after,
        lines=[EquityRegularizationLine(**vars(line)) for line in data.lines],
        explanation=data.explanation,
    )


@router.get("/{account_id}/equity-regularizations", response_model=list[EquityRegularizationRead])
def list_equity_regularizations(
    account_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    try:
        items = equity_regularization.list_for_account(db, org_id, account_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return [EquityRegularizationRead(**item) for item in items]


@router.post("/{account_id}/equity-regularizations", response_model=EquityRegularizationRead, status_code=201)
def create_equity_regularization(
    account_id: str,
    payload: EquityRegularizationCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Regulariza la cuenta contra la cuenta de patrimonio indicada: ni venta, ni gasto, ni depósito."""
    try:
        entry = equity_regularization.regularize(
            db,
            org_id,
            account_id,
            equity_account_id=payload.equity_account_id,
            day=payload.date,
            reason=payload.reason,
            amount=payload.amount,
            user_id=user.id,
        )
    except LookupError as error:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError:
        db.rollback()
        raise
    db.commit()
    item = next(i for i in equity_regularization.list_for_account(db, org_id, account_id) if i["journal_entry_id"] == entry.id)
    return EquityRegularizationRead(**item)


@router.post(
    "/{account_id}/equity-regularizations/{regularization_id}/reverse", response_model=EquityRegularizationRead
)
def reverse_equity_regularization(
    account_id: str,
    regularization_id: str,
    payload: EquityRegularizationReverse,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(ACCOUNTING_ROLES)),
):
    """Deshace la regularización con su póliza espejo y el movimiento inverso."""
    _get_account(db, org_id, account_id)
    try:
        equity_regularization.reverse(
            db, org_id, account_id, regularization_id, reason=payload.reason, day=payload.date, user_id=user.id
        )
    except LookupError as error:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError:
        db.rollback()
        raise
    db.commit()
    item = next(i for i in equity_regularization.list_for_account(db, org_id, account_id) if i["id"] == regularization_id)
    return EquityRegularizationRead(**item)
