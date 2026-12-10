"""Catálogo contable inicial (task pack §17), sembrado por organización.

El emprendedor nunca configura esto; Atlas Financials lo crea al dar de alta la empresa.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntryLine
from app.services.accounting.sat import DEFAULT_SAT_CODES

# Códigos usados por el motor de reglas (app/services/accounting/rules.py)
CODE_CASH_BANK = "1100"
# Cobrado con tarjeta pero todavía en manos del procesador (NetPay, Mercado
# Pago): es activo tuyo, no disponible, hasta que liquida al banco.
CODE_IN_TRANSIT = "1110"
CODE_ACCOUNTS_RECEIVABLE = "1200"
CODE_OTHER_ASSETS = "1300"
# IVA por flujo de efectivo: lo "pendiente" aún no se declara ante el SAT.
CODE_VAT_CREDITABLE_PAID = "1190"
CODE_VAT_CREDITABLE_PENDING = "1191"
CODE_VAT_CHARGED_COLLECTED = "2190"
CODE_VAT_CHARGED_PENDING = "2191"
CODE_ACCOUNTS_PAYABLE = "2100"
CODE_CREDIT_CARDS = "2200"
CODE_CAPITAL = "3100"
CODE_RETAINED_EARNINGS = "3200"
# Cuenta puente de la apertura: lo que se capturó al corte sin documento que lo
# respalde todavía. Se vacía conforme llegan los estados de cuenta.
CODE_OPENING_BRIDGE = "3901"
CODE_SALES = "4100"
CODE_SERVICES = "4200"
# Lo que entra sin ser venta: el sobrante de un corte de caja (R3-13).
CODE_OTHER_INCOME = "4300"
CODE_OPERATING_EXPENSES = "5100"
CODE_OTHER_EXPENSES = "5700"
# Patrimonio: lo que se compra para usar años, y lo que se debe a plazos.
CODE_FIXED_ASSETS = "1400"
CODE_ACCUMULATED_DEPRECIATION = "1490"  # contra-activo: naturaleza acreedora
CODE_DEPRECIATION_EXPENSE = "5800"
CODE_LOANS_PAYABLE = "2300"
# Retenciones: impuesto que le descuentas al proveedor y le entregas al SAT.
# Mientras no lo enteras, es dinero de terceros que traes en la bolsa.
CODE_ISR_WITHHELD = "2400"
CODE_VAT_WITHHELD = "2410"
CODE_INTEREST_EXPENSE = "5900"
# Lo que cobra el banco o la terminal por mover tu dinero (L3-6).
CODE_BANK_FEES = "5910"
# L4-7: seguro de préstamos. A gasto del mes (5920) o pagado por anticipado
# (1350) y devengado mes a mes, según decida la contadora por préstamo.
CODE_PREPAID_EXPENSES = "1350"
CODE_INSURANCE_EXPENSE = "5920"

# (code, name, type, parent_code)
DEFAULT_CHART = (
    ("1000", "Activo", "ASSET", None),
    ("1100", "Caja y Bancos", "ASSET", "1000"),
    ("1110", "Cobros en tránsito", "ASSET", "1000"),
    ("1200", "Cuentas por Cobrar", "ASSET", "1000"),
    ("1190", "IVA acreditable pagado", "ASSET", "1000"),
    ("1191", "IVA acreditable pendiente de pago", "ASSET", "1000"),
    ("1300", "Otros Activos", "ASSET", "1000"),
    ("1350", "Pagos anticipados", "ASSET", "1000"),
    ("1400", "Activo Fijo", "ASSET", "1000"),
    ("1490", "Depreciación Acumulada", "ASSET", "1000"),
    ("2000", "Pasivo", "LIABILITY", None),
    ("2100", "Cuentas por Pagar", "LIABILITY", "2000"),
    ("2200", "Tarjetas de crédito", "LIABILITY", "2000"),
    ("2300", "Préstamos por Pagar", "LIABILITY", "2000"),
    ("2400", "ISR Retenido por Enterar", "LIABILITY", "2000"),
    ("2410", "IVA Retenido por Enterar", "LIABILITY", "2000"),
    ("2190", "IVA trasladado cobrado", "LIABILITY", "2000"),
    ("2191", "IVA trasladado pendiente de cobro", "LIABILITY", "2000"),
    ("3000", "Capital", "EQUITY", None),
    ("3100", "Capital", "EQUITY", "3000"),
    ("3200", "Resultados Acumulados", "EQUITY", "3000"),
    ("3901", "Saldos de apertura por identificar", "EQUITY", "3000"),
    ("4000", "Ingresos", "REVENUE", None),
    ("4100", "Ventas", "REVENUE", "4000"),
    ("4200", "Servicios", "REVENUE", "4000"),
    ("4300", "Otros ingresos", "REVENUE", "4000"),
    ("5000", "Gastos", "EXPENSE", None),
    ("5100", "Gastos Operativos", "EXPENSE", "5000"),
    ("5200", "Nómina", "EXPENSE", "5000"),
    ("5300", "Renta", "EXPENSE", "5000"),
    ("5400", "Software", "EXPENSE", "5000"),
    ("5500", "Marketing", "EXPENSE", "5000"),
    ("5600", "Transporte", "EXPENSE", "5000"),
    ("5700", "Otros Gastos", "EXPENSE", "5000"),
    ("5800", "Depreciación", "EXPENSE", "5000"),
    ("5900", "Intereses", "EXPENSE", "5000"),
    ("5910", "Comisiones bancarias", "EXPENSE", "5000"),
    ("5920", "Seguros", "EXPENSE", "5000"),
)


def seed_chart_of_accounts(db: Session, organization_id: str) -> None:
    """Crea el catálogo §17. Idempotente por (org, code). No hace commit."""
    existing = {
        code: account_id
        for code, account_id in db.query(Account.code, Account.id)
        .filter(Account.organization_id == organization_id)
        .all()
    }
    created: dict[str, Account] = {}
    for code, name, account_type, parent_code in DEFAULT_CHART:
        if code in existing:
            continue
        # Una cuenta nueva en una empresa vieja (4300) cuelga de su padre ya sembrado.
        parent = created.get(parent_code) if parent_code else None
        parent_id = parent.id if parent else existing.get(parent_code) if parent_code else None
        account = Account(
            organization_id=organization_id,
            code=code,
            name=name,
            type=account_type,
            parent_id=parent_id,
            system=True,
            sat_code=DEFAULT_SAT_CODES.get(code),
        )
        db.add(account)
        db.flush()
        created[code] = account


def get_account_by_code(db: Session, organization_id: str, code: str) -> Account:
    account = (
        db.query(Account)
        .filter(
            Account.organization_id == organization_id,
            Account.code == code,
            Account.active.is_(True),
        )
        .first()
    )
    if account is None:
        raise ValueError(f"No existe la cuenta contable {code} en esta organización.")
    return account


def ledger_code_for(account_type: str) -> str:
    """Cuenta contable donde vive cada instrumento.

    Efectivo y bancos comparten 1100; las tarjetas viven en 2200 porque son
    deuda, no dinero disponible; un procesador de pagos en 1110 porque el
    cobro ya es tuyo pero todavía no llega al banco.
    """
    from app.models.financial_account import is_liability

    if is_liability(account_type):
        return CODE_CREDIT_CARDS
    if account_type == "PROCESSOR":
        return CODE_IN_TRANSIT
    return CODE_CASH_BANK


# --- Catálogo editable (C-1) ---


class CatalogError(ValueError):
    """Regla del catálogo violada. Mensaje apto para el usuario."""


def validate_detail_code(code: str, parent_code: str) -> str:
    """Sólo dígitos, de 4 a 10, y el primero igual al de la cuenta mayor."""
    code = (code or "").strip()
    if not (code.isascii() and code.isdigit()) or not 4 <= len(code) <= 10:
        raise CatalogError("El código de la cuenta lleva sólo dígitos, de 4 a 10.")
    if code[0] != parent_code[0]:
        raise CatalogError(f"Una cuenta bajo {parent_code} debe empezar con {parent_code[0]}.")
    return code


def create_account(
    db: Session,
    organization_id: str,
    parent_id: str,
    code: str,
    name: str,
    sat_code: str | None = None,
    contpaqi_code: str | None = None,
) -> Account:
    """Cuenta de detalle bajo una mayor. El tipo se hereda; el código SAT también si no viene. No hace commit."""
    parent = db.query(Account).filter(Account.id == parent_id, Account.organization_id == organization_id).first()
    if parent is None:
        raise LookupError("Esa cuenta mayor no existe.")
    if parent.parent_id is not None:
        raise CatalogError(
            f"{parent.code} no es una cuenta mayor; las cuentas nuevas van bajo 1000, 2000, 3000, 4000 o 5000."
        )
    code = validate_detail_code(code, parent.code)
    name = (name or "").strip()
    if not 1 <= len(name) <= 255:
        raise CatalogError("La cuenta necesita un nombre.")
    taken = db.query(Account.id).filter(Account.organization_id == organization_id, Account.code == code).first()
    if taken is not None:
        raise CatalogError(f"Ya existe la cuenta {code}.")
    account = Account(
        organization_id=organization_id,
        code=code,
        name=name,
        type=parent.type,
        parent_id=parent.id,
        active=True,
        system=False,
        sat_code=sat_code or parent.sat_code,
        contpaqi_code=contpaqi_code,
    )
    db.add(account)
    db.flush()
    return account


def rename_account(account: Account, name: str) -> Account:
    name = (name or "").strip()
    if not 1 <= len(name) <= 255:
        raise CatalogError("La cuenta necesita un nombre.")
    account.name = name
    return account


def account_has_movements(db: Session, account_id: str) -> bool:
    return db.query(JournalEntryLine.id).filter(JournalEntryLine.account_id == account_id).first() is not None


def accounts_with_movements(db: Session, organization_id: str) -> set[str]:
    """Ids de las cuentas de la empresa con al menos una línea en el ledger (una consulta)."""
    rows = (
        db.query(JournalEntryLine.account_id)
        .join(Account, Account.id == JournalEntryLine.account_id)
        .filter(Account.organization_id == organization_id)
        .distinct()
        .all()
    )
    return {account_id for (account_id,) in rows}


def set_account_active(db: Session, account: Account, active: bool) -> Account:
    """Reactivar siempre; desactivar sólo cuentas propias sin movimientos (las sembradas las usan las reglas)."""
    if active:
        account.active = True
        return account
    if account.system:
        raise CatalogError("Las cuentas que Atlas Financials sembró no se desactivan.")
    if account_has_movements(db, account.id):
        raise CatalogError(f"La cuenta {account.code} tiene movimientos; no se puede desactivar.")
    account.active = False
    return account
