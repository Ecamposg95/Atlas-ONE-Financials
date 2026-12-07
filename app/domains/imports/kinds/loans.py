"""Kind de préstamos (R3-07): un Excel/CSV con los créditos de la empresa.

Cada fila es un préstamo que se da de alta con `build_loan` (sin commit):
`confirm_batch` hace el commit una sola vez (todas o ninguna).

Fecha de corte:
- Recibido **antes** del corte: el dinero ya está en el saldo de apertura de la
  cuenta, así que no se registra otra entrada. Lo que se debía al corte
  (columna «Saldo», o el monto si no viene) entra fechado en el corte contra la
  cuenta puente de apertura (3901). Nunca pasa por resultados.
- Recibido **desde** el corte: es un préstamo nuevo; el dinero entra a la cuenta
  indicada (obligatoria) y nace la deuda, como al capturarlo a mano.

Duplicados: mismo acreedor, monto y fecha de inicio contra lo vigente.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_type
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.domains.imports.common import (
    PeriodCheck,
    account_index,
    created_external_ids,
    money_account,
    opening_date,
    two,
)
from app.domains.imports.kinds import ImportKind, KindField, register
from app.domains.loans.service import build_loan
from app.models.financial_account import ASSET_ACCOUNT_TYPES
from app.models.import_batch import ImportBatch, ImportRow
from app.models.loan import Loan
from app.services.dimensions import normalize_alias
from app.services.imports.values import clean_text, parse_date, parse_money

MAX_TERM_MONTHS = 600
MAX_ANNUAL_RATE = Decimal("2")

F = KindField
FIELDS = (
    F("acreedor", "Acreedor", "Banco o persona que prestó."),
    F("fecha", "Fecha de inicio", "Día en que entró el dinero. Si es anterior al corte, entra con la apertura."),
    F("monto", "Monto del préstamo", "Lo que se recibió originalmente."),
    F("plazo", "Plazo (meses)"),
    F("tasa", "Tasa anual", "24, 24 % o 0.24. Si no viene, 0."),
    F("saldo", "Saldo al corte", "Lo que se debía en la fecha de corte. Sólo para préstamos anteriores al corte."),
    F("dia_pago", "Día de pago", "Del 1 al 28. Si no viene, el día de inicio."),
    F("cuenta", "Cuenta de dinero", "Donde entró el dinero y de donde se paga. Si no la mapeas, elige una por defecto."),
    F("concepto", "Concepto", "Si no viene: «Préstamo de <acreedor>»."),
    F("referencia", "Contrato", "Folio o número del contrato; queda en las notas."),
    F("notas", "Notas"),
)
REQUIRED = ("acreedor", "fecha", "monto", "plazo")
DEFAULTS = (F("financial_account_id", "Cuenta de dinero por defecto"),)
MONEY_TYPES = tuple(ASSET_ACCOUNT_TYPES)


def loan_key(lender: str, principal: Decimal, start: date_type) -> str:
    return f"loan|{normalize_alias(lender)}|{two(principal)}|{start.isoformat()}"[:120]


def parse_annual_rate(value) -> Decimal:
    """«24», «24 %», «0.24» → 0.24. Vacío → 0."""
    text = clean_text(value).replace("%", "").replace(",", ".").strip()
    if not text:
        return Decimal("0")
    try:
        rate = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"Tasa no válida: {clean_text(value)}. Usa 24, 24 % o 0.24.") from None
    if rate >= 1:
        rate = rate / 100
    if rate < 0 or rate > MAX_ANNUAL_RATE:
        raise ValueError(f"Tasa no válida: {clean_text(value)}.")
    return rate


def parse_whole(value, label: str, low: int, high: int) -> int:
    text = clean_text(value)
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation:
        raise ValueError(f"{label} no válido: {text or 'vacío'}.") from None
    if number != number.to_integral_value() or not low <= number <= high:
        raise ValueError(f"{label} tiene que ser un número entero del {low} al {high}.")
    return int(number)


@dataclass
class LoansContext:
    db: Session
    org_id: str
    mapping: dict
    defaults: dict
    cutoff: date_type | None
    periods: PeriodCheck
    accounts: dict
    created: set[str]
    live: set[str]
    seen: set[str] = field(default_factory=set)


class LoansKind(ImportKind):
    code = "LOANS"
    label = "Préstamos"
    description = (
        "Un Excel o CSV de créditos: acreedor, monto, fecha, plazo y tasa. "
        "Los anteriores al corte entran con lo que se debía al corte, contra la apertura."
    )
    fields = FIELDS
    required = REQUIRED
    defaults = DEFAULTS

    def resolve_defaults(self, db: Session, org_id: str, defaults: dict) -> dict:
        resolved = super().resolve_defaults(db, org_id, defaults)
        if resolved.get("financial_account_id"):
            if money_account(db, org_id, resolved["financial_account_id"], types=MONEY_TYPES) is None:
                raise ValueError("La cuenta de dinero por defecto no existe.")
        return resolved

    def prepare(self, db: Session, org_id: str, mapping: dict, defaults: dict) -> LoansContext:
        live = {
            loan_key(lender, Decimal(principal), start)
            for lender, principal, start in db.query(Loan.lender, Loan.principal, Loan.start_date)
            .filter(Loan.organization_id == org_id, Loan.status != "CANCELLED")
            .all()
        }
        return LoansContext(
            db=db,
            org_id=org_id,
            mapping=mapping,
            defaults=defaults,
            cutoff=opening_date(db, org_id),
            periods=PeriodCheck(db, org_id),
            accounts=account_index(db, org_id, MONEY_TYPES),
            created=created_external_ids(db, org_id, self.code),
            live=live,
        )

    def classify(self, ctx: LoansContext, raw: dict, payload: dict) -> tuple[str, str | None]:
        mapping = ctx.mapping

        def cell(name: str):
            column = mapping.get(name)
            return raw.get(column) if column else None

        lender = clean_text(cell("acreedor"))[:200]
        if not lender:
            return "ERROR", "Falta el acreedor."
        payload["lender"] = lender
        try:
            start = parse_date(cell("fecha"))
            principal = abs(parse_money(cell("monto")))
            term = parse_whole(cell("plazo"), "El plazo", 1, MAX_TERM_MONTHS)
            rate = parse_annual_rate(cell("tasa"))
            day = (
                parse_whole(cell("dia_pago"), "El día de pago", 1, 28)
                if clean_text(cell("dia_pago"))
                else min(start.day, 28)
            )
            balance = abs(parse_money(cell("saldo"))) if clean_text(cell("saldo")) else None
        except ValueError as exc:
            return "ERROR", str(exc)
        if principal <= 0:
            return "ERROR", "El monto del préstamo debe ser mayor a cero."
        payload.update(
            date=start.isoformat(),
            amount=str(two(principal)),
            term_months=term,
            annual_rate=str(rate),
            payment_day=day,
            description=(clean_text(cell("concepto")) or f"Préstamo de {lender}")[:500],
        )

        external_id = loan_key(lender, principal, start)
        payload["external_id"] = external_id
        if external_id in ctx.seen:
            return "DUPLICATE", "Repetido en el archivo."
        if external_id in ctx.created:
            return "DUPLICATE", "Este préstamo ya se importó antes."
        if external_id in ctx.live:
            return "DUPLICATE", f"Ya existe un préstamo de {lender} por ese monto con esa fecha."

        if start > ctx.periods.today:
            return "ERROR", f"Fecha futura ({start.strftime('%d/%m/%Y')}): registra el préstamo el día que entre el dinero."
        before_cutoff = ctx.cutoff is not None and start < ctx.cutoff
        if before_cutoff:
            owed = principal if balance is None else balance
            if owed <= 0:
                return "ERROR", "El saldo al corte debe ser mayor a cero; si ya se pagó, no lo importes."
            if owed > principal:
                return "ERROR", "El saldo al corte no puede ser mayor que el monto del préstamo."
            payload["outstanding"] = str(two(owed))
            payload["opening_date"] = ctx.cutoff.isoformat()
            closed = ctx.periods.closed_message(ctx.cutoff)
        else:
            if balance is not None and two(balance) != two(principal):
                return "ERROR", (
                    "Un préstamo posterior al corte se debe completo; registra sus pagos en Préstamos."
                )
            closed = ctx.periods.closed_message(start)
        if closed:
            return "ERROR", closed

        account_name = clean_text(cell("cuenta"))
        account = ctx.accounts.get(normalize_alias(account_name)) if account_name else None
        if account is not None:
            payload["financial_account_id"], payload["account_name"] = account.id, account.name
        elif account_name:
            return "ERROR", f"La cuenta {account_name} no existe."
        elif ctx.defaults.get("financial_account_id"):
            payload["financial_account_id"] = ctx.defaults["financial_account_id"]
        elif not before_cutoff:
            return "ERROR", "Falta la cuenta donde entró el dinero: mapea una columna o elige una por defecto."

        contract = clean_text(cell("referencia"))
        notes = " · ".join(part for part in (f"Contrato: {contract}" if contract else "", clean_text(cell("notas"))) if part)
        if notes:
            payload["notes"] = notes[:1000]
        # Sólo una fila válida ocupa la llave: una con error no vuelve duplicada a la siguiente.
        ctx.seen.add(external_id)
        return "OK", None

    def confirm(self, db: Session, org_id: str, batch: ImportBatch, rows: list[ImportRow], user_id: str) -> int:
        created = 0
        for row in rows:
            if row.status != "OK":
                continue
            payload = row.payload
            opening = payload.get("opening_date")
            loan = build_loan(
                db,
                org_id,
                lender=payload["lender"],
                description=payload["description"],
                principal=Decimal(payload["amount"]),
                annual_rate=Decimal(payload["annual_rate"]),
                term_months=int(payload["term_months"]),
                start_date=date_type.fromisoformat(payload["date"]),
                financial_account_id=payload.get("financial_account_id"),
                payment_day=int(payload["payment_day"]),
                notes=payload.get("notes"),
                user_id=user_id,
                outstanding=Decimal(payload["outstanding"]) if payload.get("outstanding") else None,
                opening_date=date_type.fromisoformat(opening) if opening else None,
            )
            row.result_type, row.result_id = "loan", loan.id
            row.status, row.message = "CREATED", None
            created += 1
        return created


register(LoansKind())
