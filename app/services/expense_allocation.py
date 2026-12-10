"""Punto 3 de La Fe: el gasto «como se reparte», para reportes que leen la
tabla de gastos (no el libro).

`allocation(org_id)` es una subconsulta con una fila por renglón de los gastos
repartidos y una por gasto sin renglones: `expense_id`, `category_id`,
`business_unit_id`, `project_id`, `subtotal` (base sin IVA) y `amount`
(total con IVA). Un reporte por categoría, unidad o proyecto la une con
`Expense` por `expense_id` y suma `subtotal` en vez de `Expense.subtotal`.

Lo que se lee del libro (estado de resultados, balanza, flujo por unidad) ya
reparte solo: cada unidad tiene su póliza.

Usan el reparto: gasto por categoría (`reports.category_series`), las dos
gráficas de categorías del tablero y el costo de los proyectos.

Pendientes (siguen leyendo la categoría o unidad del encabezado del gasto,
que en un gasto repartido es la del renglón mayor y unidad vacía si hay
varias):
- `agent_team._category_totals` (totales por categoría del asistente);
- `cash_cuts` (gastos de caja por categoría en el corte);
- `contacts.groups` (gasto por proveedor filtrado por unidad);
- `transactions.listing` (filtro de movimientos por categoría).
"""

from __future__ import annotations

from sqlalchemy import exists, select, union_all

from app.models.expense import Expense, ExpenseLine


def allocation(org_id: str):
    split = select(
        ExpenseLine.expense_id.label("expense_id"),
        ExpenseLine.category_id.label("category_id"),
        ExpenseLine.business_unit_id.label("business_unit_id"),
        ExpenseLine.project_id.label("project_id"),
        ExpenseLine.subtotal.label("subtotal"),
        ExpenseLine.amount.label("amount"),
    ).where(ExpenseLine.organization_id == org_id)
    plain = select(
        Expense.id.label("expense_id"),
        Expense.category_id.label("category_id"),
        Expense.business_unit_id.label("business_unit_id"),
        Expense.project_id.label("project_id"),
        Expense.subtotal.label("subtotal"),
        Expense.amount.label("amount"),
    ).where(
        Expense.organization_id == org_id,
        ~exists().where(ExpenseLine.expense_id == Expense.id, ExpenseLine.organization_id == org_id),
    )
    return union_all(split, plain).subquery("expense_allocation")
