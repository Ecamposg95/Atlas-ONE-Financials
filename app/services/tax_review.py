"""Impuestos al corregir lo pagado o cobrado (Abraham, 10-dic).

Dos reglas, para que una corrección no cambie en silencio lo fiscal:

1. **Retenciones con revisión.** Si un gasto pagado tiene retenciones y la
   corrección cambia su base (monto o tasa de IVA), el servidor no las
   recalcula por su cuenta: el payload trae las retenciones nuevas o el
   usuario marca `recalculate_retentions` después de ver la comparación.
2. **Mes anterior, con confirmación.** Si la corrección cambia el IVA o las
   retenciones de una operación fechada en un mes anterior al de hoy (que
   pudo declararse), se pide `confirm_prior_month_tax`.

El registro original nunca se sustituye: lo pagado se corrige con reverso y
reemisión, y el historial guarda el antes y el después.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.services.taxes import retention_from_rate, split_total

TWO = Decimal("0.01")
MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
RETENTION_KINDS = ("isr", "iva")
RETENTION_FIELDS = ("retention_isr", "retention_iva", "retention_isr_rate", "retention_iva_rate")
# Banderas de la corrección: no son campos de la operación.
REVIEW_FLAGS = ("recalculate_retentions", "confirm_prior_month_tax")


def month_label(day: date_type) -> str:
    return f"{MONTHS[day.month - 1]} de {day.year}"


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(TWO)


def _rate(value) -> Decimal | None:
    return None if value is None else Decimal(value)


def has_retentions(operation) -> bool:
    return any(_money(getattr(operation, f"retention_{kind}", 0)) > 0 for kind in RETENTION_KINDS)


def tax_state(operation) -> dict:
    """Lo fiscal de una operación: base, IVA y, si las lleva, retenciones."""
    state = {
        "base": _money(operation.subtotal),
        "tax_rate": Decimal(operation.tax_rate or 0),
        "tax_amount": _money(operation.tax_amount),
    }
    if hasattr(operation, "retention_isr"):
        for kind in RETENTION_KINDS:
            state[f"retention_{kind}"] = {
                "base": _money(operation.subtotal),
                "rate": _rate(getattr(operation, f"retention_{kind}_rate")),
                "amount": _money(getattr(operation, f"retention_{kind}")),
            }
    return state


def compare(before: dict, after: dict) -> dict | None:
    """Antes → después de lo fiscal, o None si nada fiscal cambia."""
    changed = before != after
    if not changed:
        return None
    result = {
        "base": {"before": before["base"], "after": after["base"]},
        "tax_rate": {"before": before["tax_rate"], "after": after["tax_rate"]},
        "tax_amount": {"before": before["tax_amount"], "after": after["tax_amount"]},
        "retentions": [],
    }
    labels = {"isr": "ISR", "iva": "IVA"}
    for kind in RETENTION_KINDS:
        key = f"retention_{kind}"
        if key not in before:
            continue
        old, new = before[key], after[key]
        if old["amount"] == 0 and new["amount"] == 0:
            continue
        result["retentions"].append({"kind": labels[kind], "before": old, "after": new})
    return result


def summary(comparison: dict | None) -> str:
    """Una línea para el historial: qué cambió de lo fiscal."""
    if not comparison:
        return ""
    parts = []
    tax = comparison["tax_amount"]
    if tax["before"] != tax["after"] or comparison["tax_rate"]["before"] != comparison["tax_rate"]["after"]:
        parts.append(f"IVA ${tax['before']:,.2f} → ${tax['after']:,.2f}")
    for item in comparison["retentions"]:
        if item["before"]["amount"] != item["after"]["amount"]:
            parts.append(
                f"retención {item['kind']} ${item['before']['amount']:,.2f} → ${item['after']['amount']:,.2f}"
            )
    base = comparison["base"]
    if base["before"] != base["after"]:
        parts.append(f"base ${base['before']:,.2f} → ${base['after']:,.2f}")
    return "Impuestos: " + "; ".join(parts) if parts else ""


def fiscal_reason(reason: str | None, before: dict, operation, review: "Requirements | None") -> str | None:
    """El motivo del historial con lo fiscal que cambió y, si aplica, la confirmación del mes."""
    note = summary(compare(before, tax_state(operation)))
    if not note:
        return reason
    if review is not None and review.prior_month:
        note += f". Confirmado que afecta {month_label(review.prior_month)}"
    return f"{reason} · {note}" if reason else note


@dataclass
class Requirements:
    """Lo que la corrección necesita confirmar antes de guardarse."""

    retention_review: bool = False
    prior_month: date_type | None = None
    proposal: dict | None = None


class TaxReviewRequired(ValueError):
    """La corrección cambia impuestos y falta una confirmación: 409 con la propuesta."""

    def __init__(self, message: str, *, requirements: Requirements):
        super().__init__(message)
        self.requirements = requirements

    def body(self) -> dict:
        req = self.requirements
        return {
            "detail": str(self),
            "tax_review": {
                "retention_review_required": req.retention_review,
                "prior_month": month_label(req.prior_month) if req.prior_month else None,
                "proposal": _jsonable(req.proposal),
            },
        }


def _jsonable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def _base_changes(operation, changes: dict) -> bool:
    if changes.get("amount") is not None and _money(changes["amount"]) != _money(operation.amount):
        return True
    return changes.get("tax_rate") is not None and Decimal(changes["tax_rate"]) != Decimal(operation.tax_rate or 0)


def proposed_retentions(operation, changes: dict) -> dict:
    """Las retenciones recalculadas sobre la base nueva: con tasa se recalculan;
    capturadas como importe fijo se conservan (lo decide quien corrige)."""
    amount = changes.get("amount") if changes.get("amount") is not None else operation.amount
    rate = changes["tax_rate"] if changes.get("tax_rate") is not None else operation.tax_rate
    subtotal = split_total(Decimal(amount), Decimal(rate or 0)).subtotal
    proposal = {}
    for kind in RETENTION_KINDS:
        rate_value = getattr(operation, f"retention_{kind}_rate")
        proposal[f"retention_{kind}"] = (
            retention_from_rate(subtotal, rate_value, None)
            if rate_value is not None
            else _money(getattr(operation, f"retention_{kind}"))
        )
        proposal[f"retention_{kind}_rate"] = rate_value
    proposal["base"] = _money(subtotal)
    return proposal


def _fiscal_change(operation, changes: dict) -> bool:
    """¿La corrección cambia el IVA o las retenciones que ya se registraron?"""
    if _base_changes(operation, changes):
        return Decimal(operation.tax_rate or 0) > 0 or (
            changes.get("tax_rate") is not None and Decimal(changes["tax_rate"]) > 0
        ) or has_retentions(operation)
    # Clasificar el tratamiento sin cambiar la tasa (sin clasificar → exento,
    # etc.) no mueve importes: no pide confirmación.
    for field in RETENTION_FIELDS:
        if field in changes and hasattr(operation, field):
            old = getattr(operation, field)
            new = changes[field]
            if (old is None) != (new is None) or (old is not None and Decimal(old) != Decimal(new)):
                return True
    # Mover de mes lo que lleva IVA o retenciones cambia lo declarado de los dos meses.
    if changes.get("date") and changes["date"] != operation.date:
        moved = (changes["date"].year, changes["date"].month) != (operation.date.year, operation.date.month)
        if moved and (_money(operation.tax_amount) > 0 or has_retentions(operation)):
            return True
    return False


def requirements(db: Session, org_id: str, operation, changes: dict) -> Requirements:
    """Qué hay que confirmar para guardar esta corrección (sólo de lo pagado o cobrado)."""
    from app.domains.periods.service import is_closed

    req = Requirements()
    if operation.status != "PAID":
        return req
    if hasattr(operation, "retention_isr") and has_retentions(operation) and _base_changes(operation, changes):
        explicit = any(field in changes for field in RETENTION_FIELDS)
        if not explicit:
            req.retention_review = True
            req.proposal = proposed_retentions(operation, changes)
    if _fiscal_change(operation, changes):
        today = organization_today(db, org_id)
        current = (today.year, today.month)
        days = [operation.date]
        if changes.get("date"):
            days.append(changes["date"])
        prior = [day for day in days if (day.year, day.month) < current]
        # Un mes cerrado ya lo rechaza su candado, con su propio mensaje.
        if any(is_closed(db, org_id, day.year, day.month) for day in prior):
            prior = []
        if prior:
            req.prior_month = min(prior)
    return req


def enforce(db: Session, org_id: str, operation, changes: dict) -> Requirements:
    """Saca las banderas de `changes` y exige las confirmaciones que falten.

    Con `recalculate_retentions`, las retenciones propuestas pasan a `changes`
    como explícitas. Devuelve lo que se confirmó, para el historial."""
    recalculate = bool(changes.pop("recalculate_retentions", False))
    confirmed_month = bool(changes.pop("confirm_prior_month_tax", False))
    req = requirements(db, org_id, operation, changes)
    if req.retention_review:
        if not recalculate:
            raise TaxReviewRequired(
                "Este gasto tiene retenciones y la corrección cambia su base. Revisa la base, la tasa y "
                "la retención anterior y la nueva, y confirma las retenciones antes de guardar.",
                requirements=req,
            )
        for field in RETENTION_FIELDS:
            changes[field] = req.proposal[field]
        # Con tasa, el importe lo calcula la tasa; mandar los dos es redundante pero coherente.
    if req.prior_month and not confirmed_month:
        raise TaxReviewRequired(
            f"Este cambio afecta el IVA/retenciones de {month_label(req.prior_month)}. Si ese mes ya se "
            "declaró, confirma con tu contadora si requiere complementaria.",
            requirements=req,
        )
    return req


def for_preview(db: Session, org_id: str, operation, changes: dict) -> tuple[dict, dict | None]:
    """La vista previa muestra la corrección como quedaría al confirmar: con las
    retenciones propuestas y la confirmación del mes dadas. Devuelve esos
    `changes` y lo que el usuario tendrá que confirmar al guardar."""
    clean = {key: value for key, value in changes.items() if key not in REVIEW_FLAGS}
    req = requirements(db, org_id, operation, clean)
    forced = {**clean, "recalculate_retentions": True, "confirm_prior_month_tax": True}
    if not (req.retention_review or req.prior_month):
        return forced, None
    messages = []
    if req.retention_review:
        messages.append(
            "La base cambia y este gasto tiene retenciones: revisa la retención anterior y la nueva y "
            "confírmalas."
        )
    if req.prior_month:
        messages.append(
            f"Este cambio afecta el IVA/retenciones de {month_label(req.prior_month)}. Si ese mes ya se "
            "declaró, confirma con tu contadora si requiere complementaria."
        )
    return forced, {
        "retention_review_required": req.retention_review,
        "prior_month": month_label(req.prior_month) if req.prior_month else None,
        "message": " ".join(messages),
    }
