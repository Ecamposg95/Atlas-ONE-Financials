"""Piezas comunes de la corrección de lo pagado o cobrado (R3-02 y R3-03).

Las usan gastos e ingresos: la vista previa de pólizas, la fecha de la
reclasificación de IVA, el candado de CFDI timbrado y la autorización por
monto al corregir el importe de un gasto pagado.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.financial_account import FinancialAccount
from app.models.fiscal_document import FD_CANCELADO, FD_CON_UUID, ORIGEN_INGRESO, FiscalDocument
from app.models.organization import Organization
from app.models.transaction import FinancialTransaction
from app.services import approvals
from app.services.accounting.rules import REVERSAL_PREFIX
from app.services.reversals import live_source_movements
from app.services.taxes import ALLOWED_RATES

PREVIEW_REASON = "Vista previa"


def assert_allowed_rate(rate: Decimal) -> Decimal:
    rate = Decimal(rate)
    if rate not in ALLOWED_RATES:
        raise ValueError("La tasa de IVA debe ser 16 %, 8 % o 0 %.")
    return rate


def rate_changes(operation, changes: dict) -> bool:
    rate = changes.get("tax_rate")
    return rate is not None and Decimal(rate) != Decimal(operation.tax_rate)


def payment_date(db: Session, org_id: str, source_type: str, operation, money_type: str):
    """Fecha del pago o cobro vivo: ahí se asentó el IVA y ahí se reclasifica."""
    paid = [m for m in live_source_movements(db, org_id, source_type, operation.id) if m.transaction_type == money_type]
    return paid[0].date if paid else operation.date


def has_stamped_cfdi(db: Session, org_id: str, income_id: str) -> bool:
    """¿El ingreso tiene un CFDI con UUID vigente ante el SAT?"""
    return (
        db.query(FiscalDocument.id)
        .filter(
            FiscalDocument.organization_id == org_id,
            FiscalDocument.origen_tipo == ORIGEN_INGRESO,
            FiscalDocument.origen_id == income_id,
            FiscalDocument.estado.in_([state for state in FD_CON_UUID if state != FD_CANCELADO]),
        )
        .first()
        is not None
    )


def correction_needs_authorization(db: Session, membership, old_amount, new_amount) -> bool:
    organization = db.get(Organization, membership.organization_id)
    amount = max(Decimal(old_amount), Decimal(new_amount))
    return approvals.reaches_threshold(organization, amount) and not approvals.can_authorize(membership)


def gate_amount_correction(db: Session, *, membership, user, old_amount, new_amount, summary: str) -> None:
    """Corregir el monto de un gasto pagado pasa por la misma autorización que
    pagarlo: límite del auxiliar, umbral y facultad. Se evalúa el mayor de los
    dos montos (bajar un gasto grande también lo decide quien autoriza).

    La bandeja no ejecuta correcciones: si hace falta autorización, se rechaza
    con un mensaje que dice a quién pedírsela. Quien tiene facultad corrige
    directo y queda la huella de que fue él.
    """
    organization = db.get(Organization, membership.organization_id)
    amount = max(Decimal(old_amount), Decimal(new_amount))
    approvals.enforce_capture_limit(organization, membership, amount)
    if not approvals.reaches_threshold(organization, amount):
        return
    if approvals.can_authorize(membership):
        approvals.audit_self_authorized(db, organization.id, user.id, kind="EXPENSE_CORRECTION", amount=amount, summary=summary)
        return
    names = approvals.authorizer_names(db, organization.id)
    who = ", ".join(names) if names else "quien autoriza en tu empresa"
    raise approvals.CaptureLimitExceeded(
        f"Corregir este monto necesita autorización: llega al umbral de "
        f"{approvals.money(organization.approval_threshold)}. Pide a {who} que haga la corrección."
    )


def _role(entry: JournalEntry) -> str:
    if entry.reference and entry.reference.startswith(REVERSAL_PREFIX):
        return "REVERSAL"
    if entry.correction_of_id or entry.kind in ("EGRESO", "INGRESO"):
        return "REISSUE"
    return "RECLASSIFICATION"


def preview_correction(db: Session, org_id: str, operation, apply: Callable[[], None]) -> dict:
    """Aplica la corrección, junta las pólizas y movimientos que nacerían y
    deshace todo. Los folios mostrados son los que tocarían si nadie más
    registra antes; se asignan de verdad al guardar."""
    from app.services import tax_review

    created: list = []
    taxes_before = tax_review.tax_state(operation)

    def _collect(session, _flush_context, _instances):
        created.extend(session.new)

    event.listen(db, "before_flush", _collect)
    try:
        apply()
        db.flush()
        entries = [obj for obj in created if isinstance(obj, JournalEntry)]
        lines = [obj for obj in created if isinstance(obj, JournalEntryLine)]
        movements = [obj for obj in created if isinstance(obj, FinancialTransaction)]
        accounts = {
            account.id: account
            for account in db.query(Account).filter(
                Account.organization_id == org_id, Account.id.in_({line.account_id for line in lines})
            )
        }
        money_accounts = dict(
            db.query(FinancialAccount.id, FinancialAccount.name).filter(
                FinancialAccount.organization_id == org_id,
                FinancialAccount.id.in_({movement.financial_account_id for movement in movements}),
            )
        )
        by_entry: dict[str, list[dict]] = {}
        for line in lines:
            account = accounts.get(line.account_id)
            by_entry.setdefault(line.journal_entry_id, []).append(
                {
                    "account_code": account.code if account else None,
                    "account_name": account.name if account else None,
                    "debit": Decimal(line.debit or 0),
                    "credit": Decimal(line.credit or 0),
                }
            )
        result = {
            "operation": {
                "date": operation.date,
                "description": operation.description,
                "amount": Decimal(operation.amount),
                "subtotal": Decimal(operation.subtotal),
                "tax_rate": Decimal(operation.tax_rate),
                "tax_amount": Decimal(operation.tax_amount),
                "tax_treatment": operation.tax_treatment,
                "financial_account_id": operation.financial_account_id,
            },
            "entries": [
                {
                    "folio": entry.folio,
                    "kind": entry.kind,
                    "date": entry.date,
                    "description": entry.description,
                    "role": _role(entry),
                    "lines": by_entry.get(entry.id, []),
                }
                for entry in sorted(entries, key=lambda item: (_role(item) != "REVERSAL", item.folio or ""))
            ],
            "taxes": tax_review.compare(taxes_before, tax_review.tax_state(operation)),
            "movements": [
                {
                    "financial_account_id": movement.financial_account_id,
                    "account_name": money_accounts.get(movement.financial_account_id),
                    "transaction_type": movement.transaction_type,
                    "amount": Decimal(movement.amount),
                    "date": movement.date,
                }
                for movement in movements
            ],
        }
    finally:
        event.remove(db, "before_flush", _collect)
        db.rollback()
    return result
