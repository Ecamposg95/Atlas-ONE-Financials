"""Punto 4 de La Fe: la factura (CFDI) recibida dentro del gasto.

- `proposal`: lee un XML y propone el gasto (proveedor por RFC, fecha, monto,
  IVA, retenciones, UUID y renglones si trae varios conceptos). No guarda nada.
- `attach`: guarda el XML como adjunto del gasto, sus datos (UUID, RFC, serie,
  folio, fecha, total) y, si el gasto no tiene proveedor, lo liga al del RFC
  (o lo da de alta). Sin commit.

El mismo UUID no puede estar en dos gastos vivos de la empresa.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.contact import Vendor
from app.models.expense import Expense
from app.models.fiscal_entity import FiscalEntity
from app.models.organization import Organization
from app.services import attachments as storage
from app.services.cfdi.recibido import CfdiReadError, CfdiReceived, parse

CENT = Decimal("0.01")


class DuplicateCfdiError(ValueError):
    """El UUID ya está en otro gasto vivo; el mensaje es para el usuario."""

    def __init__(self, message: str, expense_id: str):
        super().__init__(message)
        self.expense_id = expense_id


def find_duplicate(db: Session, org_id: str, uuid: str | None, exclude_id: str | None = None) -> Expense | None:
    if not uuid:
        return None
    query = db.query(Expense).filter(
        Expense.organization_id == org_id,
        func.upper(Expense.cfdi_uuid) == uuid.upper(),
        Expense.status != "CANCELLED",
    )
    if exclude_id:
        query = query.filter(Expense.id != exclude_id)
    return query.first()


def assert_uuid_free(db: Session, org_id: str, uuid: str | None, exclude_id: str | None = None) -> None:
    existing = find_duplicate(db, org_id, uuid, exclude_id)
    if existing is not None:
        raise DuplicateCfdiError(
            f"Esa factura (UUID {uuid}) ya está en el gasto «{existing.description}» del "
            f"{existing.date:%d/%m/%Y} por ${Decimal(existing.amount):,.2f}.",
            existing.id,
        )


def _receiver_warning(db: Session, org_id: str, cfdi: CfdiReceived) -> str | None:
    organization = db.get(Organization, org_id)
    own = {(organization.tax_id or "").strip().upper()} if organization else set()
    own |= {
        (rfc or "").strip().upper()
        for (rfc,) in db.query(FiscalEntity.tax_id).filter(FiscalEntity.organization_id == org_id).all()
    }
    own.discard("")
    if not own:
        return "La empresa no tiene RFC capturado: no se pudo revisar a quién va la factura."
    if cfdi.receiver_rfc not in own:
        return (
            f"La factura está a nombre de {cfdi.receiver_rfc}"
            f"{f' ({cfdi.receiver_name})' if cfdi.receiver_name else ''}, que no es el RFC de la empresa "
            "ni de sus contribuyentes. Revisa que sea un gasto deducible para ustedes."
        )
    return None


def _vendor_by_rfc(db: Session, org_id: str, rfc: str) -> Vendor | None:
    if not rfc:
        return None
    return (
        db.query(Vendor)
        .filter(
            Vendor.organization_id == org_id,
            Vendor.deleted_at.is_(None),
            func.upper(Vendor.tax_id) == rfc.upper(),
        )
        .first()
    )


def _single_rate(cfdi: CfdiReceived) -> Decimal:
    rates = cfdi.vat_rates
    if len(rates) == 1:
        return rates.pop()
    if not rates:
        return Decimal("0")
    # Varias tasas: la tasa efectiva no es una de las del SAT. Se propone la
    # mayor y se avisa: el gasto lleva una sola tasa.
    return max(rates)


def proposal(db: Session, org_id: str, data: bytes) -> dict:
    """Lo que el formulario de gasto llena con el XML. Lanza CfdiReadError o
    DuplicateCfdiError."""
    cfdi = parse(data)
    warnings: list[str] = []
    if cfdi.uuid is None:
        warnings.append("El XML no trae timbre fiscal (UUID): puede ser una factura sin timbrar.")
    assert_uuid_free(db, org_id, cfdi.uuid)
    if cfdi.voucher_type and cfdi.voucher_type != "I":
        warnings.append(
            f"El comprobante es de tipo {cfdi.voucher_type} (no es de ingreso): revisa si de verdad es un gasto."
        )
    if cfdi.currency not in ("MXN", "XXX"):
        warnings.append(f"La factura está en {cfdi.currency}: el monto se propone tal cual, conviértelo a pesos.")
    receiver = _receiver_warning(db, org_id, cfdi)
    if receiver:
        warnings.append(receiver)
    rate = _single_rate(cfdi)
    if len(cfdi.vat_rates) > 1 or (cfdi.vat_rates and any(c.vat_exempt for c in cfdi.concepts)):
        warnings.append(
            "La factura mezcla tasas de IVA (o conceptos exentos). El gasto lleva una sola tasa: "
            "revisa el IVA antes de guardar."
        )
    vendor = _vendor_by_rfc(db, org_id, cfdi.issuer_rfc)
    # El gasto es lo que se le debe al proveedor antes de retenciones: subtotal
    # − descuento + IVA trasladado. El Total del CFDI ya trae las retenciones restadas.
    amount = (cfdi.subtotal - cfdi.discount + cfdi.vat_transferred).quantize(CENT)
    lines = []
    if len(cfdi.concepts) > 1:
        totals = [concept.total.quantize(CENT) for concept in cfdi.concepts]
        # Los conceptos redondean por separado: el último absorbe la diferencia
        # para que los renglones sumen el gasto al centavo.
        totals[-1] += amount - sum(totals, Decimal("0"))
        lines = [
            {"description": concept.description or None, "amount": str(total)}
            for concept, total in zip(cfdi.concepts, totals, strict=True)
        ]
    description = cfdi.concepts[0].description if len(cfdi.concepts) == 1 else None
    return {
        "uuid": cfdi.uuid,
        "version": cfdi.version,
        "issuer_rfc": cfdi.issuer_rfc,
        "issuer_name": cfdi.issuer_name,
        "receiver_rfc": cfdi.receiver_rfc,
        "series": cfdi.series,
        "folio": cfdi.folio,
        "date": cfdi.date.date().isoformat(),
        "currency": cfdi.currency,
        "subtotal": str(cfdi.subtotal),
        "discount": str(cfdi.discount),
        "total": str(cfdi.total),
        "amount": str(amount),
        "tax_rate": str(rate),
        "tax_amount": str(cfdi.vat_transferred),
        "retention_isr": str(cfdi.retention_isr),
        "retention_iva": str(cfdi.retention_iva),
        "description": description or (
            f"Factura {cfdi.series or ''}{cfdi.folio or ''} de {cfdi.issuer_name or cfdi.issuer_rfc}".strip()
        )[:500],
        "vendor_id": vendor.id if vendor else None,
        "vendor_name": vendor.name if vendor else (cfdi.issuer_name or cfdi.issuer_rfc),
        "vendor_is_new": vendor is None,
        "lines": lines,
        "concepts": [
            {
                "description": concept.description,
                "amount": str(concept.amount),
                "discount": str(concept.discount),
                "vat": str(concept.vat),
                "vat_rate": str(concept.vat_rate) if concept.vat_rate is not None else None,
                "exempt": concept.vat_exempt,
            }
            for concept in cfdi.concepts
        ],
        "warnings": warnings,
    }


def attach(
    db: Session,
    org_id: str,
    expense: Expense,
    filename: str,
    declared_type: str | None,
    data: bytes,
    user_id: str,
) -> tuple[Expense, list[str]]:
    """Guarda el XML en el gasto y sus datos. Sin commit. Devuelve avisos."""
    if expense.status == "CANCELLED":
        raise ValueError("Un gasto cancelado no admite factura.")
    cfdi = parse(data)
    if cfdi.uuid is None:
        raise CfdiReadError("El XML no trae timbre fiscal (UUID): sólo se ligan facturas timbradas.")
    if expense.cfdi_uuid and expense.cfdi_uuid.upper() != cfdi.uuid:
        raise ValueError(
            f"Este gasto ya tiene la factura {expense.cfdi_uuid}. Quítala antes de ligar otra."
        )
    assert_uuid_free(db, org_id, cfdi.uuid, exclude_id=expense.id)
    warnings: list[str] = []
    receiver = _receiver_warning(db, org_id, cfdi)
    if receiver:
        warnings.append(receiver)
    expected = (cfdi.subtotal - cfdi.discount + cfdi.vat_transferred).quantize(CENT)
    if expected != Decimal(expense.amount).quantize(CENT):
        warnings.append(
            f"La factura es por ${expected:,.2f} y el gasto por ${Decimal(expense.amount):,.2f}: revisa el monto."
        )

    from app.services.change_log import record_change, snapshot

    before = snapshot(expense)
    storage.save(db, org_id, "expense", expense.id, filename or f"{cfdi.uuid}.xml", declared_type, data, user_id)
    expense.cfdi_uuid = cfdi.uuid
    expense.cfdi_issuer_rfc = cfdi.issuer_rfc[:13] or None
    expense.cfdi_series = (cfdi.series or "")[:25] or None
    expense.cfdi_folio = (cfdi.folio or "")[:40] or None
    expense.cfdi_date = cfdi.date.replace(tzinfo=None)
    expense.cfdi_total = cfdi.total
    if expense.vendor_id is None and cfdi.issuer_rfc:
        vendor = _vendor_by_rfc(db, org_id, cfdi.issuer_rfc)
        if vendor is None:
            vendor = Vendor(
                organization_id=org_id,
                name=(cfdi.issuer_name or cfdi.issuer_rfc)[:255],
                legal_name=cfdi.issuer_name,
                tax_id=cfdi.issuer_rfc,
            )
            db.add(vendor)
            db.flush()
            warnings.append(f"Se dio de alta al proveedor {vendor.name} ({cfdi.issuer_rfc}).")
        expense.vendor_id = vendor.id
    db.flush()
    record_change(db, org_id, expense, "UPDATE", user_id, before=before, after=snapshot(expense))
    return expense, warnings


__all__ = ["CfdiReadError", "DuplicateCfdiError", "assert_uuid_free", "attach", "find_duplicate", "proposal"]
