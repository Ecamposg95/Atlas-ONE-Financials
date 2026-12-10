"""Lista filtrada de gastos y su descarga: un solo query para ambas."""

from __future__ import annotations

from decimal import Decimal

from fastapi import Depends, Query
from sqlalchemy import exists, or_
from sqlalchemy.orm import Session

from app.domains.contacts.groups import check_vendor_ids, vendors_in_group

from app.models.category import Category
from app.models.contact import Vendor
from app.models.expense import Expense, ExpenseLine
from app.models.financial_account import FinancialAccount
from app.models.user import User
from app.services.listing import OperationFilters, name_map, operation_filters, parse_amount, payment_label
from app.services.categories import category_family_ids
from app.services.taxes import treatment_label

STATUS_LABELS = {"PENDING": "Pendiente", "PAID": "Pagado", "CANCELLED": "Cancelado"}


def expense_filters(
    filters: OperationFilters = Depends(operation_filters),
    vendor_id: list[str] = Query(
        default=[], description="R2·HU-08.a: uno o varios proveedores (?vendor_id=a&vendor_id=b)."
    ),
    vendor_group: str | None = Query(default=None, max_length=80, description="R2·HU-08.b: grupo del proveedor."),
) -> OperationFilters:
    """Los filtros de la lista de gastos: los comunes más proveedores y grupo.
    Los usan igual la lista y la descarga."""
    filters.vendor_ids = check_vendor_ids(vendor_id)
    filters.vendor_group = vendor_group.strip() if vendor_group and vendor_group.strip() else None
    return filters


def _has_line(org_id: str, condition):
    return exists().where(
        ExpenseLine.expense_id == Expense.id, ExpenseLine.organization_id == org_id, condition
    )


def filter_expenses(db: Session, org_id: str, filters: OperationFilters, *, non_deductible: bool = False):
    """El único query de la lista de gastos: lo usan la página y la descarga.

    Sin filtro de estado incluye lo cancelado, igual que la pantalla en "Todos".
    """
    query = db.query(Expense).filter(Expense.organization_id == org_id)
    if filters.status:
        query = query.filter(Expense.status == filters.status)
    if filters.start:
        query = query.filter(Expense.date >= filters.start)
    if filters.end:
        query = query.filter(Expense.date <= filters.end)
    if filters.q:
        # Concepto, notas, referencia, proveedor o monto: así recuerda la
        # gente una operación.
        text = filters.q.strip()
        pattern = f"%{text}%"
        conditions = [
            Expense.description.ilike(pattern),
            Expense.notes.ilike(pattern),
            Expense.reference.ilike(pattern),
            # Punto 4: el UUID, el folio o el RFC de la factura.
            Expense.cfdi_uuid.ilike(pattern),
            Expense.cfdi_folio.ilike(pattern),
            Expense.cfdi_issuer_rfc.ilike(pattern),
            exists().where(
                Vendor.id == Expense.vendor_id,
                Vendor.organization_id == org_id,
                Vendor.name.ilike(pattern),
            ),
        ]
        amount = parse_amount(text)
        if amount is not None:
            conditions.append(Expense.amount == amount)
        query = query.filter(or_(*conditions))
    if filters.category_id:
        # El padre incluye a sus subcategorías (L3-5).
        # Un gasto repartido aparece si alguno de sus renglones es de ella.
        family = category_family_ids(db, org_id, filters.category_id)
        query = query.filter(or_(Expense.category_id.in_(family), _has_line(org_id, ExpenseLine.category_id.in_(family))))
    if filters.project_id:
        query = query.filter(
            or_(Expense.project_id == filters.project_id, _has_line(org_id, ExpenseLine.project_id == filters.project_id))
        )
    if filters.business_unit_id:
        query = query.filter(
            or_(
                Expense.business_unit_id == filters.business_unit_id,
                _has_line(org_id, ExpenseLine.business_unit_id == filters.business_unit_id),
            )
        )
    if filters.fiscal_entity_id:
        query = query.filter(Expense.fiscal_entity_id == filters.fiscal_entity_id)
    if filters.financial_account_id:
        query = query.filter(Expense.financial_account_id == filters.financial_account_id)
    if filters.tax_treatment:
        query = query.filter(Expense.tax_treatment == filters.tax_treatment)
    if filters.payment_method:
        query = query.filter(Expense.payment_method == filters.payment_method)
    if filters.created_by:
        query = query.filter(Expense.created_by == filters.created_by)
    # `contact` (uno, el de siempre) y `vendor_id` (varios) se suman: es "de
    # cualquiera de estos proveedores".
    vendor_ids = list(dict.fromkeys([*([filters.contact] if filters.contact else []), *filters.vendor_ids]))
    if vendor_ids:
        query = query.filter(Expense.vendor_id.in_(vendor_ids))
    if filters.vendor_group:
        query = query.filter(Expense.vendor_id.in_(vendors_in_group(org_id, filters.vendor_group)))
    if filters.min_amount is not None:
        query = query.filter(Expense.amount >= filters.min_amount)
    if filters.max_amount is not None:
        query = query.filter(Expense.amount <= filters.max_amount)
    if non_deductible:
        # LISR 27-III: efectivo por más de $2,000. El mismo criterio que calcula
        # el aviso en el schema, expresado como filtro.
        query = query.filter(Expense.payment_method == "EFECTIVO", Expense.amount > 2000)
    return query


def expense_export_rows(db: Session, org_id: str, query) -> list[list]:
    """Renglones en el orden de `EXPORT_HEADERS`. Los nombres salen de una
    consulta por catálogo, no de una por renglón."""
    expenses = query.all()
    categories = name_map(db, Category, org_id, (e.category_id for e in expenses))
    accounts = name_map(db, FinancialAccount, org_id, (e.financial_account_id for e in expenses))
    vendors = name_map(db, Vendor, org_id, (e.vendor_id for e in expenses))
    users = name_map(db, User, None, (e.created_by for e in expenses))
    return [
        [
            expense.date,
            expense.description,
            categories.get(expense.category_id),
            accounts.get(expense.financial_account_id),
            expense.business_unit_name,
            expense.fiscal_entity_name,
            vendors.get(expense.vendor_id),
            payment_label(expense.payment_method),
            STATUS_LABELS.get(expense.status, expense.status),
            treatment_label(expense.tax_treatment),
            Decimal(expense.subtotal or 0),
            Decimal(expense.tax_amount or 0),
            Decimal(expense.retention_isr or 0),
            Decimal(expense.retention_iva or 0),
            Decimal(expense.amount),
            users.get(expense.created_by),
            expense.reference,
        ]
        for expense in expenses
    ]
