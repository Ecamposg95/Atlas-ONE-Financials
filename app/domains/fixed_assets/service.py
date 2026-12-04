"""Activos fijos: alta, depreciación mensual y baja.

La depreciación es en línea recta —(costo − valor de rescate) ÷ meses de vida—
porque es la que un dueño puede explicar y la que el SAT acepta por defecto. El
cálculo se hace por mes cumplido, nunca por fracción de día.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.models.accounting import JournalEntry
from app.models.contact import Vendor
from app.models.fixed_asset import FixedAsset
from app.services.accounting.engine import _quantize, assert_period_open
from app.services.accounting.rules import depreciation_entry, fixed_asset_purchase_entry
from app.services.change_log import record_change, snapshot
from app.services.operation_dates import assert_not_future
from app.services.reversals import live_source_entries, reverse_for_edit
from app.services.transactions import account_ledger_code, get_locked_account, record_transaction

# Datos que sólo describen el activo: se corrigen siempre.
DESCRIPTIVE_FIELDS = ("name", "category", "vendor_id", "notes")
# Datos que definen su contabilidad: sólo antes de depreciar, con motivo.
FINANCIAL_FIELDS = (
    "acquisition_date",
    "cost",
    "tax_amount",
    "salvage_value",
    "useful_life_months",
    "financial_account_id",
)
# De éstos depende la póliza de compra: si cambian, se revierte y se reasienta.
PURCHASE_FIELDS = ("acquisition_date", "cost", "tax_amount", "financial_account_id")


def monthly_depreciation(asset: FixedAsset) -> Decimal:
    """Cuota mensual en línea recta. Cero si el activo no se deprecia."""
    depreciable = Decimal(asset.cost) - Decimal(asset.salvage_value)
    if depreciable <= 0 or asset.useful_life_months <= 0:
        return Decimal("0")
    return _quantize(depreciable / Decimal(asset.useful_life_months))


def book_value(asset: FixedAsset) -> Decimal:
    return Decimal(asset.cost) - Decimal(asset.accumulated_depreciation)


def remaining_to_depreciate(asset: FixedAsset) -> Decimal:
    """Lo que aún falta llevar a gasto, sin pasarse del valor de rescate."""
    depreciable = Decimal(asset.cost) - Decimal(asset.salvage_value)
    return max(depreciable - Decimal(asset.accumulated_depreciation), Decimal("0"))


def months_elapsed(start: date_type, until: date_type) -> int:
    """Meses cumplidos entre dos fechas. El mes de compra no se deprecia."""
    months = (until.year - start.year) * 12 + (until.month - start.month)
    return max(months, 0)


def create_asset(
    db: Session,
    organization_id: str,
    *,
    name: str,
    category: str,
    acquisition_date: date_type,
    cost: Decimal,
    useful_life_months: int,
    salvage_value: Decimal = Decimal("0"),
    tax_amount: Decimal = Decimal("0"),
    financial_account_id: str | None = None,
    vendor_id: str | None = None,
    notes: str | None = None,
    user_id: str | None = None,
) -> FixedAsset:
    cost = _quantize(Decimal(cost))
    salvage_value = _quantize(Decimal(salvage_value))
    tax_amount = _quantize(Decimal(tax_amount))

    if salvage_value >= cost:
        raise ValueError("El valor de rescate debe ser menor al costo.")

    asset = FixedAsset(
        organization_id=organization_id,
        name=name,
        category=category,
        acquisition_date=acquisition_date,
        cost=cost,
        tax_amount=tax_amount,
        salvage_value=salvage_value,
        useful_life_months=useful_life_months,
        financial_account_id=financial_account_id,
        vendor_id=vendor_id,
        notes=notes,
        created_by=user_id,
    )
    db.add(asset)
    db.flush()
    _post_purchase(db, organization_id, asset, user_id)
    record_change(db, organization_id, asset, "CREATE", user_id)

    db.commit()
    db.refresh(asset)
    return asset


def _post_purchase(db: Session, organization_id: str, asset: FixedAsset, user_id: str | None) -> None:
    """Si se pagó, el dinero sale de una cuenta y la póliza lo refleja."""
    if not asset.financial_account_id:
        return
    cost = Decimal(asset.cost)
    tax_amount = Decimal(asset.tax_amount or 0)
    record_transaction(
        db,
        organization_id=organization_id,
        financial_account_id=asset.financial_account_id,
        transaction_type="EXPENSE",
        amount=cost + tax_amount,
        date=asset.acquisition_date,
        description=f"Compra de activo: {asset.name}",
        source_type="fixed_asset",
        source_id=asset.id,
        created_by=user_id,
    )
    fixed_asset_purchase_entry(
        db,
        organization_id,
        description=f"Compra de activo: {asset.name}",
        cost=cost,
        date=asset.acquisition_date,
        source_id=asset.id,
        created_by=user_id,
        cash_account_code=account_ledger_code(db, organization_id, asset.financial_account_id),
        tax_amount=tax_amount,
    )


def has_depreciation(db: Session, organization_id: str, asset: FixedAsset) -> bool:
    if Decimal(asset.accumulated_depreciation or 0) > 0:
        return True
    return (
        db.query(JournalEntry.id)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.source_type == "depreciation",
            JournalEntry.source_id.like(f"{asset.id}:%"),
        )
        .first()
        is not None
    )


def financial_lock_reason(db: Session, organization_id: str, asset: FixedAsset) -> str | None:
    """Por qué ya no se pueden corregir costo, fecha o vida útil. None si sí se puede."""
    if asset.status != "ACTIVE":
        return (
            "Este activo ya está dado de baja: sólo se pueden corregir su nombre, "
            "categoría, proveedor y notas."
        )
    if has_depreciation(db, organization_id, asset):
        return (
            "Ya tiene depreciación registrada: su costo, fecha, vida útil y cuenta ya no se "
            "pueden cambiar. Da de baja el activo y vuelve a registrarlo."
        )
    return None


def _normalize(field: str, value):
    if field in ("cost", "tax_amount", "salvage_value") and value is not None:
        return _quantize(Decimal(value))
    if field == "name" and isinstance(value, str):
        return value.strip()
    return value


def _differs(current, new) -> bool:
    if isinstance(new, Decimal) and current is not None:
        return Decimal(current) != new
    return current != new


def update_asset(
    db: Session,
    organization_id: str,
    asset: FixedAsset,
    changes: dict,
    reason: str | None = None,
    user_id: str | None = None,
) -> FixedAsset:
    """Corrige un activo (R2·HU-17.a).

    Lo descriptivo se corrige siempre. Lo financiero sólo mientras no haya
    depreciación, el mes de la compra siga abierto y haya un motivo: entonces
    la póliza de compra y su movimiento se revierten (con la fecha original)
    y se vuelven a asentar con los datos nuevos. Nunca se editan líneas.
    """
    changes = {
        field: _normalize(field, value)
        for field, value in changes.items()
        if field in DESCRIPTIVE_FIELDS + FINANCIAL_FIELDS
    }
    # Sólo cuenta lo que de verdad cambia: mandar el mismo costo no es corregirlo.
    changes = {field: value for field, value in changes.items() if _differs(getattr(asset, field), value)}
    if "name" in changes and not changes["name"]:
        raise ValueError("El activo necesita un nombre.")
    if "category" in changes and not changes["category"]:
        raise ValueError("Elige una categoría.")
    if changes.get("vendor_id"):
        exists = (
            db.query(Vendor.id)
            .filter(
                Vendor.id == changes["vendor_id"],
                Vendor.organization_id == organization_id,
                Vendor.deleted_at.is_(None),
            )
            .first()
        )
        if exists is None:
            raise ValueError("Ese proveedor no existe en tu empresa.")

    financial = [field for field in changes if field in FINANCIAL_FIELDS]
    if financial:
        blocked = financial_lock_reason(db, organization_id, asset)
        if blocked:
            raise ValueError(blocked)
        if not (reason or "").strip():
            raise ValueError("Explica el motivo del cambio: queda en la bitácora.")
        for field in ("acquisition_date", "cost", "useful_life_months"):
            if field in changes and changes[field] is None:
                raise ValueError("El costo, la fecha de compra y la vida útil son obligatorios.")
        for field in ("salvage_value", "tax_amount"):
            if field in changes and changes[field] is None:
                changes[field] = Decimal("0.00")
        cost = changes.get("cost", Decimal(asset.cost))
        salvage = changes.get("salvage_value", Decimal(asset.salvage_value))
        if salvage >= cost:
            raise ValueError("El valor de rescate debe ser menor al costo.")
        if changes.get("financial_account_id"):
            # Lanza ValueError si la cuenta no es de esta empresa o está inactiva.
            get_locked_account(db, organization_id, changes["financial_account_id"])

    before = snapshot(asset)
    repost = any(field in changes for field in PURCHASE_FIELDS)
    if repost:
        # El mes de la compra original y el de la nueva fecha deben estar abiertos:
        # el reverso va con la fecha original y la póliza nueva con la nueva.
        for entry in live_source_entries(db, organization_id, "fixed_asset", asset.id):
            assert_period_open(db, organization_id, entry.date)
        new_account = changes.get("financial_account_id", asset.financial_account_id)
        new_date = changes.get("acquisition_date", asset.acquisition_date)
        if new_account:
            assert_period_open(db, organization_id, new_date)
            assert_not_future(db, organization_id, new_date, "Registra la compra el día que ocurra.")
        reverse_for_edit(
            db,
            organization_id,
            source_type="fixed_asset",
            source_id=asset.id,
            description=f"Corrección de activo: {asset.name}",
            user_id=user_id,
        )

    for field, value in changes.items():
        setattr(asset, field, value)
    if repost:
        db.flush()
        _post_purchase(db, organization_id, asset, user_id)

    record_change(db, organization_id, asset, "UPDATE", user_id, before=before, after=snapshot(asset), reason=reason)
    db.commit()
    db.refresh(asset)
    return asset


def _period_end(year: int, month: int) -> date_type:
    return date_type(year, month, monthrange(year, month)[1])


def run_depreciation(
    db: Session,
    organization_id: str,
    year: int,
    month: int,
    user_id: str | None = None,
    *,
    commit: bool = True,
) -> dict:
    """Asienta la depreciación de un mes para todos los activos vigentes.

    Es idempotente: si el mes ya se corrió, no vuelve a asentar. Un mes contable
    no puede depreciarse dos veces sin que el patrimonio quede mal.

    `user_id=None` es una corrida del sistema (el job mensual). Con
    `commit=False` sólo hace flush: quien llama decide la transacción (el job
    pone al día varios meses de una empresa en una sola).
    """
    period_end = _period_end(year, month)
    period_key = f"{year:04d}-{month:02d}"

    # La depreciación se asienta al cierre del mes. Correrla antes pondría una
    # póliza con fecha futura, que no aparece en ningún reporte hasta que llegue
    # ese día: el activo se vería intacto y el gasto, perdido.
    if period_end >= organization_today(db, organization_id):
        raise ValueError(
            f"El mes {period_key} todavía no termina. La depreciación se asienta al cierre."
        )

    assets = (
        db.query(FixedAsset)
        .filter(
            FixedAsset.organization_id == organization_id,
            FixedAsset.status == "ACTIVE",
        )
        .all()
    )

    already = {
        source_id
        for (source_id,) in db.query(JournalEntry.source_id).filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.source_type == "depreciation",
            JournalEntry.source_id.like(f"%:{period_key}"),
        )
    }

    posted: list[dict] = []
    skipped: list[dict] = []
    total = Decimal("0")

    for asset in assets:
        source_id = f"{asset.id}:{period_key}"
        if source_id in already:
            skipped.append({"asset_id": asset.id, "name": asset.name, "reason": "ya asentado"})
            continue
        if months_elapsed(asset.acquisition_date, period_end) < 1:
            skipped.append({"asset_id": asset.id, "name": asset.name, "reason": "aún no cumple un mes"})
            continue

        pending = remaining_to_depreciate(asset)
        if pending <= 0:
            skipped.append({"asset_id": asset.id, "name": asset.name, "reason": "totalmente depreciado"})
            continue

        # El último mes ajusta al remanente exacto: nunca se deprecia de más.
        amount = min(monthly_depreciation(asset), pending)
        if amount <= 0:
            continue

        depreciation_entry(
            db,
            organization_id,
            description=f"Depreciación {period_key} · {asset.name}",
            amount=amount,
            date=period_end,
            source_id=source_id,
            created_by=user_id,
        )
        asset.accumulated_depreciation = _quantize(
            Decimal(asset.accumulated_depreciation) + amount
        )
        total += amount
        posted.append({"asset_id": asset.id, "name": asset.name, "amount": amount})

    if commit:
        db.commit()
    else:
        db.flush()
    return {"period": period_key, "posted": posted, "skipped": skipped, "total": total}


def dispose_asset(
    db: Session,
    organization_id: str,
    asset: FixedAsset,
    disposed_at: date_type,
    user_id: str | None = None,
) -> FixedAsset:
    """Da de baja el activo. No borra su historia: lo marca y deja de depreciar."""
    before = snapshot(asset)
    asset.status = "DISPOSED"
    asset.disposed_at = disposed_at
    asset.cancelled_at = datetime.now(timezone.utc)
    record_change(db, organization_id, asset, "CANCEL", user_id, before=before, after=snapshot(asset))
    db.commit()
    db.refresh(asset)
    return asset


def summary(db: Session, organization_id: str) -> dict:
    assets = (
        db.query(FixedAsset)
        .filter(
            FixedAsset.organization_id == organization_id,
            FixedAsset.status == "ACTIVE",
        )
        .all()
    )
    cost = sum((Decimal(a.cost) for a in assets), Decimal("0"))
    depreciated = sum((Decimal(a.accumulated_depreciation) for a in assets), Decimal("0"))
    return {
        "count": len(assets),
        "total_cost": cost,
        "accumulated_depreciation": depreciated,
        "book_value": cost - depreciated,
        "monthly_depreciation": sum((monthly_depreciation(a) for a in assets), Decimal("0")),
    }
