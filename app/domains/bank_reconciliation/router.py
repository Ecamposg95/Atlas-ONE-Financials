import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.domains.bank_reconciliation import service
from app.domains.bank_reconciliation.schemas import (
    BalanceRequest,
    CloseRequest,
    IgnoreRequest,
    LineRead,
    MatchRequest,
    ResetRequest,
    SettlementFromLineRequest,
    SettlementPreview,
    StatementDetail,
    StatementRead,
    Suggestion,
    Summary,
    TransactionBrief,
    TransferFromLineRequest,
)
from app.domains.financial_accounts.linked_settlements import DuplicateIncomeConfirmationRequired
from app.domains.financial_accounts.settlements import SettlementConflictError
from app.models.bank_reconciliation import BankStatement, BankStatementLine
from app.models.financial_account import FinancialAccount
from app.models.organization import ROLE_ADMIN, ROLE_OWNER, WRITE_ROLES, Organization
from app.models.transaction import FinancialTransaction
from app.models.user import User
from app.security.deps import get_current_org_id, get_current_user, require_role
from app.services import approvals

router = APIRouter(prefix="/bank-statements", tags=["bank-statements"])

# Reabrir una conciliación cerrada cambia lo que ya se dio por bueno.
REOPEN_ROLES = (ROLE_OWNER, ROLE_ADMIN)
# Registrar o deshacer una liquidación de procesador: los mismos que en la
# pantalla de liquidaciones.
SETTLEMENT_ROLES = (ROLE_OWNER, ROLE_ADMIN)


def _fail(error: Exception) -> HTTPException:
    if isinstance(error, LookupError):
        return HTTPException(status_code=404, detail=str(error))
    conflicts = (service.ReconciliationConflictError, SettlementConflictError, DuplicateIncomeConfirmationRequired)
    if isinstance(error, conflicts):
        return HTTPException(status_code=409, detail=str(error))
    return HTTPException(status_code=400, detail=str(error))


def _brief(transaction: FinancialTransaction) -> TransactionBrief:
    return TransactionBrief(
        id=transaction.id,
        date=transaction.date,
        description=transaction.description,
        reference=transaction.reference,
        transaction_type=transaction.transaction_type,
        amount=service.signed(transaction),
        status=transaction.status,
    )


def _mapping(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="El mapeo de columnas no es válido.") from exc
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="El mapeo de columnas no es válido.")
    return value


def _money(raw: str | None) -> Decimal | None:
    if raw in (None, ""):
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise HTTPException(status_code=400, detail="El saldo final no es un número.") from exc
    if not value.is_finite():
        raise HTTPException(status_code=400, detail="El saldo final no es un número.")
    return value


def _statement(db: Session, org_id: str, statement_id: str) -> BankStatement:
    try:
        return service.get_statement(db, org_id, statement_id)
    except LookupError as error:
        raise _fail(error) from error


def _reads(db: Session, org_id: str, statements: list[BankStatement]) -> list[StatementRead]:
    if not statements:
        return []
    ids = [s.id for s in statements]
    names = dict(
        db.query(FinancialAccount.id, FinancialAccount.name)
        .filter(
            FinancialAccount.organization_id == org_id,
            FinancialAccount.id.in_({s.financial_account_id for s in statements}),
        )
        .all()
    )
    counts = {
        row.statement_id: row
        for row in db.query(
            BankStatementLine.statement_id,
            func.count(BankStatementLine.id).label("total"),
            func.sum(case((BankStatementLine.status == "PENDING", 1), else_=0)).label("pending"),
            func.sum(
                case(
                    ((BankStatementLine.status == "MATCHED") & (BankStatementLine.difference != 0), 1),
                    else_=0,
                )
            ).label("differences"),
        )
        .filter(BankStatementLine.statement_id.in_(ids))
        .group_by(BankStatementLine.statement_id)
        .all()
    }
    items = []
    for statement in statements:
        item = StatementRead.model_validate(statement)
        item.account_name = names.get(statement.financial_account_id)
        row = counts.get(statement.id)
        if row is not None:
            item.lines_count = int(row.total or 0)
            item.pending_count = int(row.pending or 0)
            item.differences_count = int(row.differences or 0)
        items.append(item)
    return items


def _detail(db: Session, org_id: str, statement: BankStatement) -> StatementDetail:
    lines = service.lines_of(db, statement)
    matches = service.matches_of(db, statement)
    live = statement.status == "OPEN"
    in_transit = service.in_transit_of(db, statement) if live else []
    suggestions: dict = {}
    if live:
        pool = service.unmatched_transactions(
            db,
            statement,
            statement.period_start - timedelta(days=service.SUGGESTION_WINDOW_DAYS),
            statement.period_end + timedelta(days=service.SUGGESTION_WINDOW_DAYS),
        )
        suggestions = service.suggestions_for(lines, pool)
    return StatementDetail(
        statement=_reads(db, org_id, [statement])[0],
        summary=Summary(**service.summarize(db, statement, lines, matches, in_transit)),
        lines=[
            LineRead(
                id=line.id,
                row_number=line.row_number,
                date=line.date,
                description=line.description,
                reference=line.reference,
                amount=line.amount,
                status=line.status,
                difference=line.difference,
                note=line.note,
                resolution=line.resolution,
                source_type=line.source_type,
                source_id=line.source_id,
                matches=[_brief(t) for t in matches.get(line.id, [])],
                suggestions=[
                    Suggestion(kind=s["kind"], transactions=[_brief(t) for t in s["transactions"]])
                    for s in suggestions.get(line.id, [])
                ],
            )
            for line in lines
        ],
        in_transit=[_brief(t) for t in in_transit],
    )


def _rows(raw: str | None) -> set[int]:
    if not raw:
        return set()
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="La lista de renglones a incluir no es válida.") from exc
    if not isinstance(value, list) or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise HTTPException(status_code=400, detail="La lista de renglones a incluir no es válida.")
    return set(value)


@router.post("/preview")
def preview(
    file: UploadFile = File(...),
    sheet: str | None = Form(default=None),
    mapping: str | None = Form(default=None),
    financial_account_id: str | None = Form(default=None),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """Lee el archivo y muestra cómo se interpretaría. No guarda nada. Con la
    cuenta, marca los renglones que ya entraron con otro estado de cuenta."""
    content = file.file.read(service.MAX_FILE_BYTES + 1)
    try:
        return service.preview(
            content,
            file.filename or "archivo",
            sheet or None,
            _mapping(mapping),
            db,
            org_id,
            financial_account_id or None,
        )
    except (LookupError, ValueError) as error:
        raise _fail(error) from error


@router.post("", response_model=StatementDetail, status_code=201)
def create(
    file: UploadFile = File(...),
    financial_account_id: str = Form(...),
    sheet: str | None = Form(default=None),
    mapping: str | None = Form(default=None),
    closing_balance: str | None = Form(default=None),
    include_rows: str | None = Form(default=None),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    """Importa el estado de cuenta. Los renglones que ya entraron con otro
    estado de la misma cuenta se omiten, salvo los de `include_rows` (JSON con
    los números de renglón que la persona confirmó como nuevos)."""
    content = file.file.read(service.MAX_FILE_BYTES + 1)
    forced = _rows(include_rows)
    try:
        statement, skipped = service.create_statement(
            db,
            org_id,
            financial_account_id,
            file.filename or "archivo",
            content,
            sheet or None,
            _mapping(mapping),
            _money(closing_balance),
            user.id,
            forced,
        )
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="Ese archivo ya se importó en esta cuenta.") from error
    except (LookupError, ValueError) as error:
        db.rollback()
        raise _fail(error) from error
    detail = _detail(db, org_id, statement)
    detail.duplicates_skipped = skipped
    return detail


@router.get("")
def list_statements(
    account_id: str | None = None,
    status: str | None = Query(default=None, pattern="^(OPEN|CLOSED|CANCELLED)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    query = db.query(BankStatement).filter(BankStatement.organization_id == org_id)
    if account_id:
        query = query.filter(BankStatement.financial_account_id == account_id)
    if status:
        query = query.filter(BankStatement.status == status)
    else:
        query = query.filter(BankStatement.status != "CANCELLED")
    total = query.count()
    rows = (
        query.order_by(BankStatement.period_end.desc(), BankStatement.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {"items": _reads(db, org_id, rows), "total": total, "limit": limit, "offset": offset}


@router.get("/alerts")
def alerts(db: Session = Depends(get_db), org_id: str = Depends(get_current_org_id)):
    return service.open_alerts(db, org_id)


@router.get("/{statement_id}", response_model=StatementDetail)
def get(statement_id: str, db: Session = Depends(get_db), org_id: str = Depends(get_current_org_id)):
    return _detail(db, org_id, _statement(db, org_id, statement_id))


@router.get("/{statement_id}/lines/{line_id}/candidates", response_model=list[TransactionBrief])
def candidates(
    statement_id: str,
    line_id: str,
    search: str | None = Query(default=None, max_length=100),
    kind: str | None = Query(default=None, pattern="^transfers$"),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    statement = _statement(db, org_id, statement_id)
    try:
        return [_brief(t) for t in service.candidates(db, statement, line_id, search, kind)]
    except LookupError as error:
        raise _fail(error) from error


def _act(db: Session, org_id: str, statement: BankStatement, action) -> StatementDetail:
    try:
        action()
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Alguno de los movimientos ya está conciliado con otro renglón."
        ) from error
    except (LookupError, ValueError) as error:
        db.rollback()
        raise _fail(error) from error
    db.refresh(statement)
    return _detail(db, org_id, statement)


@router.post("/{statement_id}/lines/{line_id}/match", response_model=StatementDetail)
def match(
    statement_id: str,
    line_id: str,
    payload: MatchRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    statement = _statement(db, org_id, statement_id)
    return _act(
        db, org_id, statement, lambda: service.match_line(db, statement, line_id, payload.transaction_ids, user.id)
    )


@router.post("/{statement_id}/lines/{line_id}/ignore", response_model=StatementDetail)
def ignore(
    statement_id: str,
    line_id: str,
    payload: IgnoreRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    statement = _statement(db, org_id, statement_id)
    return _act(db, org_id, statement, lambda: service.ignore_line(db, statement, line_id, payload.note, user.id))


@router.post("/{statement_id}/lines/{line_id}/reset", response_model=StatementDetail)
def reset(
    statement_id: str,
    line_id: str,
    payload: ResetRequest | None = None,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    membership=Depends(require_role(WRITE_ROLES)),
):
    """Vuelve el renglón a pendiente. Si creó un traspaso o una liquidación, la
    revierte con pólizas espejo (en su fecha original por omisión)."""
    statement = _statement(db, org_id, statement_id)
    line = db.query(BankStatementLine).filter(
        BankStatementLine.id == line_id,
        BankStatementLine.statement_id == statement.id,
        BankStatementLine.organization_id == org_id,
    ).first()
    if line is not None and line.resolution == "SETTLEMENT" and membership.role not in SETTLEMENT_ROLES:
        raise HTTPException(status_code=403, detail="Sólo el dueño o un administrador deshace una liquidación.")
    original = (payload or ResetRequest()).reversal_date == "original"
    return _act(
        db, org_id, statement, lambda: service.reset_line(db, statement, line_id, user.id, on_original_date=original)
    )


def _check_capture(db: Session, org_id: str, membership, user: User, amount: Decimal, summary: str) -> None:
    """Un traspaso creado desde la conciliación respeta el límite del auxiliar y
    el umbral de autorización. No pasa por la bandeja: si necesita autorización,
    que lo cree quien la tiene."""
    organization = db.get(Organization, org_id)
    try:
        approvals.enforce_capture_limit(organization, membership, amount)
    except approvals.CaptureLimitExceeded as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    if approvals.reaches_threshold(organization, amount):
        if not approvals.can_authorize(membership):
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Un traspaso de {approvals.money(amount)} necesita autorización: "
                    "pide a quien autoriza que lo cree desde la conciliación."
                ),
            )
        approvals.audit_self_authorized(db, org_id, user.id, kind="TRANSFER", amount=amount, summary=summary)


@router.post("/{statement_id}/lines/{line_id}/transfer", response_model=StatementDetail)
def transfer_from_line(
    statement_id: str,
    line_id: str,
    payload: TransferFromLineRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    membership=Depends(require_role(WRITE_ROLES)),
):
    """Crea el traspaso que el banco muestra y lo liga al renglón, todo o nada."""
    statement = _statement(db, org_id, statement_id)

    def run():
        line = service._line(db, statement, line_id)
        amount = abs(Decimal(line.amount))
        _check_capture(db, org_id, membership, user, amount, f"Traspaso desde conciliación: {line.description}")
        service.transfer_from_line(
            db, statement, line_id, payload.counterpart_account_id, payload.description, user.id
        )

    return _act(db, org_id, statement, run)


@router.get("/{statement_id}/lines/{line_id}/settlement-preview", response_model=SettlementPreview)
def settlement_preview(
    statement_id: str,
    line_id: str,
    processor_account_id: str = Query(min_length=1, max_length=36),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    statement = _statement(db, org_id, statement_id)
    try:
        return service.settlement_preview(db, statement, line_id, processor_account_id)
    except (LookupError, ValueError) as error:
        raise _fail(error) from error


@router.post("/{statement_id}/lines/{line_id}/settlement", response_model=StatementDetail)
def settlement_from_line(
    statement_id: str,
    line_id: str,
    payload: SettlementFromLineRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(SETTLEMENT_ROLES)),
):
    """Registra la liquidación del procesador (neto del banco + comisión
    confirmada) y la liga al renglón, todo o nada."""
    statement = _statement(db, org_id, statement_id)
    return _act(
        db,
        org_id,
        statement,
        lambda: service.settlement_from_line(
            db,
            statement,
            line_id,
            payload.processor_account_id,
            payload.fee_amount,
            payload.reference,
            payload.notes,
            user.id,
            fee_tax_rate=payload.fee_tax_rate,
            existing_transaction_id=payload.existing_transaction_id,
            reason=payload.reason,
            confirm_duplicate_income=payload.confirm_duplicate_income,
        ),
    )


@router.post("/{statement_id}/auto-match")
def auto_match(
    statement_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    statement = _statement(db, org_id, statement_id)
    confirmed = {"count": 0}

    def run():
        confirmed["count"] = service.auto_match(db, statement, user.id)

    detail = _act(db, org_id, statement, run)
    return {"confirmed": confirmed["count"], "detail": detail}


@router.patch("/{statement_id}", response_model=StatementDetail)
def set_balance(
    statement_id: str,
    payload: BalanceRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    statement = _statement(db, org_id, statement_id)

    def run():
        service._open(statement)
        statement.closing_balance = payload.closing_balance

    return _act(db, org_id, statement, run)


@router.post("/{statement_id}/close", response_model=StatementDetail)
def close(
    statement_id: str,
    payload: CloseRequest,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    statement = _statement(db, org_id, statement_id)
    return _act(
        db, org_id, statement, lambda: service.close_statement(db, statement, payload.closing_balance, user.id)
    )


@router.post("/{statement_id}/reopen", response_model=StatementDetail)
def reopen(
    statement_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    _membership=Depends(require_role(REOPEN_ROLES)),
):
    statement = _statement(db, org_id, statement_id)
    return _act(db, org_id, statement, lambda: service.reopen_statement(db, statement))


@router.post("/{statement_id}/cancel", response_model=StatementRead)
def cancel(
    statement_id: str,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _membership=Depends(require_role(WRITE_ROLES)),
):
    statement = _statement(db, org_id, statement_id)
    try:
        service.cancel_statement(db, statement, user.id)
        db.commit()
    except ValueError as error:
        db.rollback()
        raise _fail(error) from error
    db.refresh(statement)
    return _reads(db, org_id, [statement])[0]
