"""Proyectos: qué trabajo deja dinero y cuál se lo come.

La rentabilidad se arma sumando los ingresos y gastos marcados con el proyecto.
Deliberadamente se lee de las operaciones y no del ledger: un proyecto es una
etiqueta de negocio, no una cuenta contable, y la contabilidad no cambia porque
un trabajo se llame de una forma u otra.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.contact import Customer
from app.models.expense import Expense
from app.models.income import Income
from app.models.payable import Payable
from app.models.project import Project
from app.models.receivable import Receivable
from app.models.recurring import RecurringRule
from app.services.change_log import record_change, snapshot
from app.services.imports.resolvers import clean_aliases

# Lo que puede llevar la etiqueta del proyecto. Eliminar el proyecto se la
# quita a todas, nunca las borra. (etiqueta para el conteo, modelo, ¿bitácora?)
TAGGED_MODELS = (
    ("expenses", Expense, True),
    ("income", Income, True),
    ("payables", Payable, True),
    ("receivables", Receivable, True),
    ("recurring", RecurringRule, False),
)


def _sum(db: Session, model, organization_id: str, project_id: str | None, column) -> Decimal:
    query = db.query(func.coalesce(func.sum(column), 0)).filter(
        model.organization_id == organization_id,
        model.status != "CANCELLED",
    )
    query = (
        query.filter(model.project_id == project_id)
        if project_id
        else query.filter(model.project_id.is_(None))
    )
    return Decimal(query.scalar() or 0)


def _expense_cost(db: Session, organization_id: str, project_id: str | None) -> Decimal:
    """Como `_sum`, pero un gasto repartido (punto 3) cuenta el renglón de cada proyecto."""
    from app.services.expense_allocation import allocation

    split = allocation(organization_id)
    query = (
        db.query(func.coalesce(func.sum(split.c.subtotal), 0))
        .select_from(Expense)
        .join(split, split.c.expense_id == Expense.id)
        .filter(Expense.organization_id == organization_id, Expense.status != "CANCELLED")
    )
    query = (
        query.filter(split.c.project_id == project_id) if project_id else query.filter(split.c.project_id.is_(None))
    )
    return Decimal(query.scalar() or 0)


def profitability(db: Session, organization_id: str, project_id: str | None = None) -> dict:
    """Ingresos, gastos y margen de un proyecto. Sin proyecto: lo no asignado."""
    # Se usa el subtotal, no el total: el IVA no es ingreso ni costo de nadie.
    revenue = _sum(db, Income, organization_id, project_id, Income.subtotal)
    cost = _expense_cost(db, organization_id, project_id)
    pending = _sum(db, Receivable, organization_id, project_id, Receivable.subtotal)

    margin = revenue - cost
    margin_pct = (margin / revenue * 100) if revenue > 0 else Decimal("0")

    return {
        "revenue": revenue,
        "cost": cost,
        "margin": margin,
        "margin_pct": round(margin_pct, 1),
        "pending_revenue": pending,
    }


def list_with_profitability(db: Session, organization_id: str, status: str | None = None) -> list[dict]:
    query = db.query(Project).filter(Project.organization_id == organization_id)
    if status:
        query = query.filter(Project.status == status)
    else:
        # Un proyecto eliminado ya no se lista: sus operaciones quedaron sin proyecto.
        query = query.filter(Project.status != "CANCELLED")

    rows = []
    for project in query.order_by(Project.created_at.desc()).all():
        numbers = profitability(db, organization_id, project.id)
        rows.append(
            {
                **{c.name: getattr(project, c.name) for c in project.__table__.columns},
                **numbers,
                # Contra lo acordado: avisa antes de que el proyecto se coma el margen.
                "budget_used_pct": (
                    round(numbers["revenue"] / Decimal(project.budget) * 100, 1)
                    if project.budget
                    else None
                ),
            }
        )
    return rows


def create_project(
    db: Session,
    organization_id: str,
    *,
    name: str,
    code: str | None = None,
    customer_id: str | None = None,
    description: str | None = None,
    budget: Decimal | None = None,
    start_date=None,
    end_date=None,
    aliases: list[str] | None = None,
    exclude_from_revenue: bool = False,
    user_id: str | None = None,
) -> Project:
    project = Project(
        aliases=clean_aliases(aliases),
        exclude_from_revenue=exclude_from_revenue,
        organization_id=organization_id,
        name=name,
        code=code,
        customer_id=customer_id,
        description=description,
        budget=budget,
        start_date=start_date,
        end_date=end_date,
        created_by=user_id,
    )
    db.add(project)
    db.flush()
    record_change(db, organization_id, project, "CREATE", user_id)
    db.commit()
    db.refresh(project)
    return project


def close_project(db: Session, project: Project, user_id: str | None = None) -> Project:
    before = snapshot(project)
    project.status = "CLOSED"
    project.cancelled_at = datetime.now(timezone.utc)
    record_change(db, project.organization_id, project, "CLOSE", user_id, before=before, after=snapshot(project))
    db.commit()
    db.refresh(project)
    return project


def get_live_project(db: Session, organization_id: str, project_id: str) -> Project | None:
    """El proyecto de esta empresa, si no se eliminó."""
    return (
        db.query(Project)
        .filter(
            Project.id == project_id,
            Project.organization_id == organization_id,
            Project.status != "CANCELLED",
        )
        .first()
    )


def usage(db: Session, organization_id: str, project_id: str) -> dict:
    """Cuántas operaciones llevan la etiqueta, por tipo. Incluye las canceladas:
    también pierden la etiqueta al eliminar el proyecto."""
    counts = {
        key: db.query(func.count(model.id))
        .filter(model.organization_id == organization_id, model.project_id == project_id)
        .scalar()
        or 0
        for key, model, _ in TAGGED_MODELS
    }
    return {**counts, "total": sum(counts.values())}


def _aliases_snapshot(project: Project) -> dict:
    """Los otros nombres en la bitácora, legibles."""
    # R3-12: la marca cambia los reportes, así que queda en la bitácora.
    return {
        "aliases": ", ".join(project.aliases or []) or None,
        "exclude_from_revenue": bool(project.exclude_from_revenue),
    }


def update_project(
    db: Session,
    project: Project,
    changes: dict,
    user_id: str | None = None,
) -> Project:
    """Corrige los datos del proyecto. No toca operaciones ni contabilidad."""
    organization_id = project.organization_id
    if "name" in changes and not (changes["name"] or "").strip():
        raise ValueError("El proyecto necesita un nombre.")
    if changes.get("customer_id"):
        exists = (
            db.query(Customer.id)
            .filter(
                Customer.id == changes["customer_id"],
                Customer.organization_id == organization_id,
                Customer.deleted_at.is_(None),
            )
            .first()
        )
        if exists is None:
            raise ValueError("Ese cliente no existe en tu empresa.")
    start = changes.get("start_date", project.start_date)
    end = changes.get("end_date", project.end_date)
    if start and end and end < start:
        raise ValueError("La fecha de término no puede ser anterior a la de inicio.")
    if changes.get("status") == "ACTIVE" and project.status == "CLOSED":
        project.cancelled_at = None
    if "aliases" in changes:
        changes["aliases"] = clean_aliases(changes["aliases"])
    if "exclude_from_revenue" in changes and changes["exclude_from_revenue"] is None:
        del changes["exclude_from_revenue"]

    before = {**snapshot(project), **_aliases_snapshot(project)}
    for field, value in changes.items():
        setattr(project, field, value.strip() if isinstance(value, str) and field == "name" else value)
    after = {**snapshot(project), **_aliases_snapshot(project)}
    record_change(db, organization_id, project, "UPDATE", user_id, before=before, after=after)
    db.commit()
    db.refresh(project)
    return project


def delete_project(db: Session, project: Project, user_id: str | None = None) -> dict:
    """Elimina el proyecto: sus operaciones quedan sin proyecto, nunca se borran.

    El proyecto no se borra físicamente: queda CANCELLED para que la bitácora
    de cada operación siga nombrándolo. La contabilidad no cambia: un proyecto
    es una etiqueta, no una cuenta.
    """
    organization_id = project.organization_id
    counts = usage(db, organization_id, project.id)
    reason = f"Se eliminó el proyecto «{project.name}»."

    for _key, model, audited in TAGGED_MODELS:
        rows = (
            db.query(model)
            .filter(model.organization_id == organization_id, model.project_id == project.id)
            .all()
        )
        for row in rows:
            if audited:
                before = snapshot(row)
                row.project_id = None
                record_change(db, organization_id, row, "UPDATE", user_id, before=before, after=snapshot(row), reason=reason)
            else:
                row.project_id = None

    before = snapshot(project)
    project.status = "CANCELLED"
    project.cancelled_at = datetime.now(timezone.utc)
    after = snapshot(project)
    after["unassigned_operations"] = counts["total"]
    before["unassigned_operations"] = 0
    record_change(db, organization_id, project, "DELETE", user_id, before=before, after=after, reason=reason)
    db.commit()
    return {"id": project.id, "unassigned": counts}
