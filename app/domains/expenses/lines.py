"""Punto 3 de La Fe: repartir un gasto entre categorías, unidades o proyectos.

Un gasto sin renglones funciona como siempre. Con renglones:

- la suma de los renglones es el total del gasto al centavo;
- la base y el IVA de cada renglón son su parte de la base y el IVA del gasto
  (comparten tasa y tratamiento); el último renglón absorbe el redondeo;
- el pago se asienta con una póliza por unidad (las dimensiones viven en la
  póliza, así que cada unidad ve exactamente su parte en la balanza y el
  estado de resultados), con una línea de gasto por cuenta de categoría;
- el encabezado del gasto conserva una categoría (la del renglón mayor) y la
  unidad y el proyecto sólo si todos los renglones coinciden.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.models.category import Category
from app.models.expense import Expense, ExpenseLine
from app.services.dimensions import validate_dimensions

CENT = Decimal("0.01")


def _cents(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def has_lines(expense: Expense) -> bool:
    return bool(expense.lines)


def _shares(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Reparte `total` en proporción a `weights`; el último toma el residuo."""
    weight_sum = sum(weights, Decimal("0"))
    if weight_sum == 0:
        return [Decimal("0.00")] * len(weights)
    shares = [_cents(total * weight / weight_sum) for weight in weights[:-1]]
    shares.append(_cents(total) - sum(shares, Decimal("0")))
    return shares


def validate_lines(db: Session, org_id: str, total: Decimal, lines: list) -> None:
    if len(lines) < 2:
        raise ValueError("Para repartir un gasto hacen falta al menos dos renglones.")
    added = sum((_cents(line.amount) for line in lines), Decimal("0"))
    if added != _cents(total):
        difference = _cents(total) - added
        raise ValueError(
            f"Los renglones suman ${added:,.2f} y el gasto es de ${_cents(total):,.2f}: "
            f"{'faltan' if difference > 0 else 'sobran'} ${abs(difference):,.2f} por repartir."
        )
    from app.domains.income.service import validate_project

    for line in lines:
        category = (
            db.query(Category)
            .filter(Category.id == line.category_id, Category.organization_id == org_id, Category.kind == "EXPENSE")
            .first()
        )
        if category is None:
            raise ValueError("La categoría de un renglón no es válida.")
        validate_dimensions(db, org_id, line.business_unit_id, None)
        validate_project(db, org_id, line.project_id)


def replace_lines(db: Session, org_id: str, expense: Expense, lines: list | None) -> None:
    """Deja el gasto con estos renglones (o sin reparto con `[]`/None) y
    actualiza el encabezado. Valida antes de tocar nada. Sin commit."""
    lines = list(lines or [])
    if lines:
        validate_lines(db, org_id, Decimal(expense.amount), lines)
    db.query(ExpenseLine).filter(
        ExpenseLine.organization_id == org_id, ExpenseLine.expense_id == expense.id
    ).delete(synchronize_session=False)
    if lines:
        amounts = [_cents(line.amount) for line in lines]
        subtotals = _shares(Decimal(expense.subtotal), amounts)
        for order, (line, amount, subtotal) in enumerate(zip(lines, amounts, subtotals, strict=True)):
            db.add(
                ExpenseLine(
                    organization_id=org_id,
                    expense_id=expense.id,
                    description=(line.description or "").strip() or None,
                    amount=amount,
                    subtotal=subtotal,
                    tax_amount=amount - subtotal,
                    category_id=line.category_id,
                    business_unit_id=line.business_unit_id,
                    project_id=line.project_id,
                    sort_order=order,
                )
            )
        # El encabezado: la categoría del renglón mayor; unidad y proyecto sólo
        # si todos coinciden (si no, el gasto «está repartido»).
        largest = max(range(len(lines)), key=lambda index: (amounts[index], -index))
        expense.category_id = lines[largest].category_id
        units = {line.business_unit_id for line in lines}
        projects = {line.project_id for line in lines}
        expense.business_unit_id = units.pop() if len(units) == 1 else None
        expense.project_id = projects.pop() if len(projects) == 1 else None
    db.flush()
    db.expire(expense, ["lines"])


def resync_shares(db: Session, expense: Expense) -> None:
    """Tras cambiar la tasa del gasto (sin cambiar renglones), reparte de nuevo
    base e IVA entre los renglones existentes."""
    lines = list(expense.lines)
    if not lines:
        return
    subtotals = _shares(Decimal(expense.subtotal), [Decimal(line.amount) for line in lines])
    for line, subtotal in zip(lines, subtotals, strict=True):
        line.subtotal = subtotal
        line.tax_amount = Decimal(line.amount) - subtotal
    db.flush()


@dataclass
class UnitShare:
    """La parte del pago que se asienta en una póliza: la de una unidad."""

    business_unit_id: str | None
    bases: list[tuple[str, Decimal]]  # (cuenta de la categoría, base)
    tax_amount: Decimal
    retention_isr: Decimal
    retention_iva: Decimal

    @property
    def total(self) -> Decimal:
        return sum((base for _, base in self.bases), Decimal("0")) + self.tax_amount


def unit_shares(db: Session, org_id: str, expense: Expense) -> list[UnitShare]:
    """Agrupa los renglones por unidad (en el orden en que aparecen) y reparte
    las retenciones del gasto en proporción a la base de cada unidad."""
    lines = list(expense.lines)
    accounts = {
        category.id: category.account_code
        for category in db.query(Category).filter(
            Category.organization_id == org_id, Category.id.in_({line.category_id for line in lines})
        )
    }
    groups: dict[str | None, list[ExpenseLine]] = {}
    for line in lines:
        groups.setdefault(line.business_unit_id, []).append(line)
    shares = []
    for unit_id, unit_lines in groups.items():
        by_account: dict[str, Decimal] = {}
        for line in unit_lines:
            code = accounts[line.category_id]
            by_account[code] = by_account.get(code, Decimal("0")) + Decimal(line.subtotal)
        shares.append(
            UnitShare(
                business_unit_id=unit_id,
                bases=list(by_account.items()),
                tax_amount=sum((Decimal(line.tax_amount) for line in unit_lines), Decimal("0")),
                retention_isr=Decimal("0"),
                retention_iva=Decimal("0"),
            )
        )
    weights = [sum((base for _, base in share.bases), Decimal("0")) for share in shares]
    for kind in ("retention_isr", "retention_iva"):
        for share, part in zip(shares, _shares(Decimal(getattr(expense, kind)), weights), strict=True):
            setattr(share, kind, part)
    return shares
