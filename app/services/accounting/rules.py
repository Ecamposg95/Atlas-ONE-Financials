"""Motor de reglas contables (task pack §18) — centralizado.

Cada evento de negocio tiene UNA función aquí que construye su póliza.
Prohibido armar asientos en routers o en el frontend.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.transaction import EQUITY_REGULARIZATION_SOURCE
from app.services.accounting.coa import (
    CODE_ACCOUNTS_PAYABLE,
    CODE_ACCOUNTS_RECEIVABLE,
    CODE_ACCUMULATED_DEPRECIATION,
    CODE_CAPITAL,
    CODE_CASH_BANK,
    CODE_CREDIT_CARDS,
    CODE_DEPRECIATION_EXPENSE,
    CODE_FIXED_ASSETS,
    CODE_IN_TRANSIT,
    CODE_INSURANCE_EXPENSE,
    CODE_INTEREST_EXPENSE,
    CODE_ISR_WITHHELD,
    CODE_LOANS_PAYABLE,
    CODE_OPENING_BRIDGE,
    CODE_PREPAID_EXPENSES,
    CODE_RETAINED_EARNINGS,
    CODE_VAT_WITHHELD,
    CODE_VAT_CHARGED_COLLECTED,
    CODE_VAT_CHARGED_PENDING,
    CODE_VAT_CREDITABLE_PAID,
    CODE_VAT_CREDITABLE_PENDING,
)
from app.services.accounting.engine import (
    TWO_PLACES,
    YEAR_CLOSE_SOURCE,
    AccountingError,
    LineSpec,
    post_journal_entry,
)


def opening_balance_entry(
    db: Session,
    organization_id: str,
    account_name: str,
    amount: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
    account_code: str = CODE_CASH_BANK,
    liability: bool = False,
) -> JournalEntry:
    """Alta de instrumento con saldo inicial.

    Activo: Cargo al instrumento / Abono Capital (aportas dinero).
    Pasivo: Cargo Capital / Abono al instrumento (arrastras una deuda).
    """
    lines = (
        [
            LineSpec(CODE_CAPITAL, debit=amount, description="Deuda inicial"),
            LineSpec(account_code, credit=amount, description=account_name),
        ]
        if liability
        else [
            LineSpec(account_code, debit=amount, description=account_name),
            LineSpec(CODE_CAPITAL, credit=amount, description="Aportación inicial"),
        ]
    )
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=f"Saldo inicial de {account_name}",
        lines=lines,
        source_type="financial_account",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def income_paid_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    revenue_account_code: str,
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
    tax_amount: Decimal = Decimal("0"),
) -> JournalEntry:
    """Ingreso cobrado: Cargo Caja y Bancos (total) / Abono Ingresos (base) + IVA trasladado."""
    tax_amount = Decimal(tax_amount)
    lines = [
        LineSpec(cash_account_code, debit=amount),
        LineSpec(revenue_account_code, credit=amount - tax_amount),
    ]
    if tax_amount > 0:
        lines.append(LineSpec(CODE_VAT_CHARGED_COLLECTED, credit=tax_amount, description="IVA trasladado"))
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="income",
        source_id=source_id,
        created_by=created_by,
        kind="INGRESO",
    )


def expense_paid_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    expense_account_code: str,
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
    tax_amount: Decimal = Decimal("0"),
    retention_isr: Decimal = Decimal("0"),
    retention_iva: Decimal = Decimal("0"),
) -> JournalEntry:
    """Gasto pagado: Cargo Gastos (base) + IVA acreditable / Abono Caja y Bancos.

    Con retenciones, al proveedor le sale menos dinero del que factura: la
    diferencia se queda como pasivo con el SAT hasta que se entera.
    """
    tax_amount = Decimal(tax_amount)
    retention_isr = Decimal(retention_isr)
    retention_iva = Decimal(retention_iva)
    withheld = retention_isr + retention_iva

    lines = [LineSpec(expense_account_code, debit=amount - tax_amount)]
    if tax_amount > 0:
        lines.append(LineSpec(CODE_VAT_CREDITABLE_PAID, debit=tax_amount, description="IVA acreditable"))
    if retention_isr > 0:
        lines.append(LineSpec(CODE_ISR_WITHHELD, credit=retention_isr, description="ISR retenido"))
    if retention_iva > 0:
        lines.append(LineSpec(CODE_VAT_WITHHELD, credit=retention_iva, description="IVA retenido"))
    lines.append(LineSpec(cash_account_code, credit=amount - withheld))
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="expense",
        source_id=source_id,
        created_by=created_by,
        kind="EGRESO",
    )


def expense_paid_split_entry(
    db: Session,
    organization_id: str,
    description: str,
    date: date_type,
    bases: list[tuple[str, Decimal]],
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
    tax_amount: Decimal = Decimal("0"),
    retention_isr: Decimal = Decimal("0"),
    retention_iva: Decimal = Decimal("0"),
) -> JournalEntry:
    """Gasto pagado repartido en renglones (punto 3 de La Fe): la parte de una
    unidad. Una línea de cargo por cuenta de gasto (la base de sus renglones),
    el IVA acreditable de esa parte, sus retenciones y el abono a la cuenta de
    dinero por lo que sale del banco. Mismas cuentas que `expense_paid_entry`.
    """
    tax_amount = Decimal(tax_amount)
    retention_isr = Decimal(retention_isr)
    retention_iva = Decimal(retention_iva)
    lines = [LineSpec(code, debit=Decimal(base)) for code, base in bases if Decimal(base) != 0]
    total = sum((Decimal(base) for _, base in bases), Decimal("0")) + tax_amount
    if tax_amount > 0:
        lines.append(LineSpec(CODE_VAT_CREDITABLE_PAID, debit=tax_amount, description="IVA acreditable"))
    if retention_isr > 0:
        lines.append(LineSpec(CODE_ISR_WITHHELD, credit=retention_isr, description="ISR retenido"))
    if retention_iva > 0:
        lines.append(LineSpec(CODE_VAT_WITHHELD, credit=retention_iva, description="IVA retenido"))
    lines.append(LineSpec(cash_account_code, credit=total - retention_isr - retention_iva))
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="expense",
        source_id=source_id,
        created_by=created_by,
        kind="EGRESO",
    )


def expense_reclassification_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    from_account_code: str,
    to_account_code: str,
    source_id: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Corrección de la categoría de un gasto ya pagado (R2·HU-02): la base pasa
    de una cuenta de gasto a otra. No toca dinero, IVA ni retenciones.

    Cargo cuenta nueva / Abono cuenta anterior, con el gasto como origen: su
    reverso (si después se cancela) también la deshace.
    """
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=[
            LineSpec(to_account_code, debit=amount),
            LineSpec(from_account_code, credit=amount),
        ],
        source_type="expense",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def income_reclassification_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    from_account_code: str,
    to_account_code: str,
    source_id: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Corrección de la categoría de un ingreso ya cobrado (R2·HU-02.d): la base
    pasa de una cuenta de ingreso a otra. No toca dinero ni IVA.

    Cargo cuenta anterior / Abono cuenta nueva, con el ingreso como origen: su
    reverso (si después se cancela) también la deshace.
    """
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=[
            LineSpec(from_account_code, debit=amount),
            LineSpec(to_account_code, credit=amount),
        ],
        source_type="income",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def expense_vat_reclassification_entry(
    db: Session,
    organization_id: str,
    description: str,
    tax_delta: Decimal,
    date: date_type,
    expense_account_code: str,
    source_id: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Corrección de la tasa de IVA de un gasto ya pagado (R3-03, decisión B).

    El total pagado no cambia: sólo se reparte distinto entre base e IVA. El
    dinero no se mueve, así que banco, conciliación y CONTPAQi no ven ruido.

    `tax_delta` = IVA nuevo − IVA anterior.
    - Sube (p. ej. 0 → 16 %): Cargo IVA acreditable pagado / Abono cuenta del gasto.
    - Baja (16 % → 8 %): Cargo cuenta del gasto / Abono IVA acreditable pagado.

    Ligada al gasto: si después se cancela o se corrige, su reverso la deshace.
    """
    tax_delta = Decimal(tax_delta)
    if tax_delta == 0:
        raise AccountingError("La reclasificación de IVA necesita una diferencia distinta de cero.")
    amount = abs(tax_delta)
    if tax_delta > 0:
        lines = [
            LineSpec(CODE_VAT_CREDITABLE_PAID, debit=amount, description="IVA acreditable"),
            LineSpec(expense_account_code, credit=amount),
        ]
    else:
        lines = [
            LineSpec(expense_account_code, debit=amount),
            LineSpec(CODE_VAT_CREDITABLE_PAID, credit=amount, description="IVA acreditable"),
        ]
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="expense",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def income_vat_reclassification_entry(
    db: Session,
    organization_id: str,
    description: str,
    tax_delta: Decimal,
    date: date_type,
    revenue_account_code: str,
    source_id: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Corrección de la tasa de IVA de un ingreso ya cobrado (R3-03, decisión B).

    El total cobrado no cambia: sólo se reparte distinto entre base e IVA.

    `tax_delta` = IVA nuevo − IVA anterior.
    - Sube: Cargo cuenta del ingreso / Abono IVA trasladado cobrado.
    - Baja: Cargo IVA trasladado cobrado / Abono cuenta del ingreso.

    Ligada al ingreso: si después se cancela o se corrige, su reverso la deshace.
    """
    tax_delta = Decimal(tax_delta)
    if tax_delta == 0:
        raise AccountingError("La reclasificación de IVA necesita una diferencia distinta de cero.")
    amount = abs(tax_delta)
    if tax_delta > 0:
        lines = [
            LineSpec(revenue_account_code, debit=amount),
            LineSpec(CODE_VAT_CHARGED_COLLECTED, credit=amount, description="IVA trasladado"),
        ]
    else:
        lines = [
            LineSpec(CODE_VAT_CHARGED_COLLECTED, debit=amount, description="IVA trasladado"),
            LineSpec(revenue_account_code, credit=amount),
        ]
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="income",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def receivable_created_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    revenue_account_code: str,
    source_id: str,
    created_by: str | None = None,
    tax_amount: Decimal = Decimal("0"),
) -> JournalEntry:
    """CxC emitida (devengo): Cargo CxC (total) / Abono Ingresos (base) + IVA pendiente de cobro."""
    tax_amount = Decimal(tax_amount)
    lines = [
        LineSpec(CODE_ACCOUNTS_RECEIVABLE, debit=amount),
        LineSpec(revenue_account_code, credit=amount - tax_amount),
    ]
    if tax_amount > 0:
        lines.append(
            LineSpec(CODE_VAT_CHARGED_PENDING, credit=tax_amount, description="IVA pendiente de cobro")
        )
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="receivable",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def receivable_collected_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
    tax_amount: Decimal = Decimal("0"),
) -> JournalEntry:
    """Cobro de CxC: Cargo Caja y Bancos / Abono CxC.

    El IVA proporcional pasa de "pendiente de cobro" a "cobrado": es hasta
    ahora cuando se declara ante el SAT.
    """
    tax_amount = Decimal(tax_amount)
    lines = [
        LineSpec(cash_account_code, debit=amount),
        LineSpec(CODE_ACCOUNTS_RECEIVABLE, credit=amount),
    ]
    if tax_amount > 0:
        lines.append(LineSpec(CODE_VAT_CHARGED_PENDING, debit=tax_amount, description="IVA ahora cobrado"))
        lines.append(LineSpec(CODE_VAT_CHARGED_COLLECTED, credit=tax_amount, description="IVA trasladado"))
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="receivable",
        source_id=source_id,
        created_by=created_by,
        kind="INGRESO",
    )


def payable_created_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    expense_account_code: str,
    source_id: str,
    created_by: str | None = None,
    tax_amount: Decimal = Decimal("0"),
) -> JournalEntry:
    """CxP registrada (devengo): Cargo Gastos (base) + IVA pendiente / Abono CxP (total)."""
    tax_amount = Decimal(tax_amount)
    lines = [LineSpec(expense_account_code, debit=amount - tax_amount)]
    if tax_amount > 0:
        lines.append(
            LineSpec(CODE_VAT_CREDITABLE_PENDING, debit=tax_amount, description="IVA pendiente de pago")
        )
    lines.append(LineSpec(CODE_ACCOUNTS_PAYABLE, credit=amount))
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="payable",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def payable_payment_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
    tax_amount: Decimal = Decimal("0"),
) -> JournalEntry:
    """Pago de CxP: Cargo CxP / Abono Caja y Bancos.

    El IVA proporcional pasa de "pendiente de pago" a acreditable: es hasta
    ahora cuando puede acreditarse.
    """
    tax_amount = Decimal(tax_amount)
    lines = [
        LineSpec(CODE_ACCOUNTS_PAYABLE, debit=amount),
        LineSpec(cash_account_code, credit=amount),
    ]
    if tax_amount > 0:
        lines.append(LineSpec(CODE_VAT_CREDITABLE_PAID, debit=tax_amount, description="IVA acreditable"))
        lines.append(
            LineSpec(CODE_VAT_CREDITABLE_PENDING, credit=tax_amount, description="IVA ya pagado")
        )
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="payable",
        source_id=source_id,
        created_by=created_by,
        kind="EGRESO",
    )


REVERSAL_PREFIX = "reversal:"


def reversal_of(
    db: Session,
    organization_id: str,
    entry: JournalEntry,
    description: str,
    date: date_type,
    created_by: str | None = None,
    bypass_period_lock: bool = False,
) -> JournalEntry:
    """Asiento de reversa: las mismas líneas del original con cargo↔abono invertidos.

    Es la única forma correcta de 'deshacer' contabilidad: el original nunca
    se toca (task pack §27). `bypass_period_lock` sólo lo usa la reapertura de
    un ejercicio (ver `post_journal_entry`).

    Nunca con fecha futura (invariante 12). La única excepción es el espejo de
    una póliza que ya nació con fecha futura, en su misma fecha: es la única
    forma de anularla en todos los periodos.
    """
    from app.services.operation_dates import company_today

    # El «hoy» del servidor (UTC) puede ir un día adelante del de la empresa:
    # se tolera para no trabar un reverso fechado con date.today() en la noche.
    today = max(company_today(db, organization_id), date_type.today())
    if date > today and date != entry.date:
        raise ValueError(
            f"El reverso no puede tener fecha posterior a hoy ({today.strftime('%d/%m/%Y')})."
        )
    rows = (
        db.query(JournalEntryLine, Account.code)
        .join(Account, Account.id == JournalEntryLine.account_id)
        .filter(JournalEntryLine.journal_entry_id == entry.id)
        .all()
    )
    if not rows:
        raise ValueError("El asiento original no tiene líneas que revertir.")
    lines = [
        LineSpec(
            code,
            debit=Decimal(line.credit),
            credit=Decimal(line.debit),
            description=line.description,
        )
        for line, code in rows
    ]
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type=entry.source_type,
        source_id=entry.source_id,
        reference=f"{REVERSAL_PREFIX}{entry.id}",
        created_by=created_by,
        kind="DIARIO",
        bypass_period_lock=bypass_period_lock,
    )


def transfer_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    from_account_name: str,
    to_account_name: str,
    source_id: str,
    created_by: str | None = None,
    from_account_code: str = CODE_CASH_BANK,
    to_account_code: str = CODE_CASH_BANK,
) -> JournalEntry:
    """Traspaso entre instrumentos propios.

    Entre dos activos es neutro. De banco a tarjeta es un PAGO de deuda:
    Cargo 2200 (debes menos) / Abono 1100 (tienes menos). No es un gasto:
    el gasto ocurrió cuando deslizaste la tarjeta.
    """
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=[
            LineSpec(to_account_code, debit=amount, description=f"Entrada a {to_account_name}"),
            LineSpec(from_account_code, credit=amount, description=f"Salida de {from_account_name}"),
        ],
        source_type="transfer",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def fixed_asset_purchase_entry(
    db: Session,
    organization_id: str,
    description: str,
    cost: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
    tax_amount: Decimal = Decimal("0"),
) -> JournalEntry:
    """Compra de activo fijo: Cargo 1400 (costo) + IVA acreditable / Abono la cuenta.

    El costo NO pasa por gasto: se queda en el activo y se lleva a resultados
    mes a mes vía depreciación.
    """
    cost = Decimal(cost)
    tax_amount = Decimal(tax_amount)
    lines = [LineSpec(CODE_FIXED_ASSETS, debit=cost, description="Activo fijo")]
    if tax_amount > 0:
        lines.append(
            LineSpec(CODE_VAT_CREDITABLE_PAID, debit=tax_amount, description="IVA acreditable")
        )
    lines.append(LineSpec(cash_account_code, credit=cost + tax_amount))
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="fixed_asset",
        source_id=source_id,
        created_by=created_by,
        kind="EGRESO",
    )


def depreciation_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Depreciación del mes: Cargo 5800 / Abono 1490 (acumulada).

    No mueve dinero: reconoce el desgaste. 1490 es contra-activo, así que restar
    del activo se logra abonando, nunca borrando el costo original.
    """
    amount = Decimal(amount)
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=[
            LineSpec(CODE_DEPRECIATION_EXPENSE, debit=amount),
            LineSpec(CODE_ACCUMULATED_DEPRECIATION, credit=amount, description="Depreciación acumulada"),
        ],
        source_type="depreciation",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def loan_received_entry(
    db: Session,
    organization_id: str,
    description: str,
    amount: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
) -> JournalEntry:
    """Alta del crédito: Cargo la cuenta donde entró / Abono 2300.

    Recibir un préstamo no es ingreso: es dinero que entra y deuda que nace.
    """
    amount = Decimal(amount)
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=[
            LineSpec(cash_account_code, debit=amount),
            LineSpec(CODE_LOANS_PAYABLE, credit=amount, description="Préstamo por pagar"),
        ],
        source_type="loan",
        source_id=source_id,
        created_by=created_by,
        kind="INGRESO",
    )


def loan_payment_entry(
    db: Session,
    organization_id: str,
    description: str,
    principal: Decimal,
    interest: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
    cash_account_code: str = CODE_CASH_BANK,
    interest_vat: Decimal = Decimal("0"),
    insurance: Decimal = Decimal("0"),
    insurance_mode: str = "NONE",
) -> JournalEntry:
    """Pago del crédito, separado en lo que es cada peso (L4-7):

        Cargo 2300  capital            (baja la deuda; no es gasto)
        Cargo 5900  interés            (gasto financiero)
        Cargo 1190  IVA del interés    (acreditable pagado; sólo si el préstamo lo lleva)
        Cargo 5920  seguro             (gasto del mes)   ─┐ según el préstamo
        Cargo 1350  seguro             (pago anticipado) ─┘
        Abono la cuenta de dinero por el total

    Aquí vive la razón del módulo: sólo el interés (y el seguro a gasto) es
    gasto. Tratar el pago completo como gasto infla los costos y deja la deuda
    inmóvil para siempre. El tratamiento de IVA y seguro lo decide la contadora
    en el préstamo; con NONE el pago queda como antes: capital e interés.
    """
    principal = Decimal(principal)
    interest = Decimal(interest)
    interest_vat = Decimal(interest_vat)
    insurance = Decimal(insurance)
    if min(principal, interest, interest_vat, insurance) < 0:
        raise AccountingError("Ninguna parte del pago puede ser negativa.")
    if insurance > 0 and insurance_mode not in ("EXPENSE", "PREPAID"):
        raise AccountingError("Elige si el seguro es gasto del mes o pago anticipado.")
    lines = [LineSpec(CODE_LOANS_PAYABLE, debit=principal, description="Capital")]
    if interest > 0:
        lines.append(LineSpec(CODE_INTEREST_EXPENSE, debit=interest, description="Intereses"))
    if interest_vat > 0:
        lines.append(LineSpec(CODE_VAT_CREDITABLE_PAID, debit=interest_vat, description="IVA de intereses"))
    if insurance > 0:
        code = CODE_PREPAID_EXPENSES if insurance_mode == "PREPAID" else CODE_INSURANCE_EXPENSE
        lines.append(LineSpec(code, debit=insurance, description="Seguro"))
    lines.append(LineSpec(cash_account_code, credit=principal + interest + interest_vat + insurance))
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=lines,
        source_type="loan_payment",
        source_id=source_id,
        created_by=created_by,
        kind="EGRESO",
    )


def loan_insurance_accrual_entry(
    db: Session,
    organization_id: str,
    *,
    description: str,
    amount: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Devengo del seguro pagado por anticipado: Cargo 5920 / Abono 1350.

    No mueve dinero: el pago ya salió del banco cuando se pagó la cuota.
    """
    amount = Decimal(amount)
    if amount <= 0:
        raise AccountingError("El devengo del seguro debe ser mayor a cero.")
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=[
            LineSpec(CODE_INSURANCE_EXPENSE, debit=amount, description="Seguro del mes"),
            LineSpec(CODE_PREPAID_EXPENSES, credit=amount, description="Seguro pagado por anticipado"),
        ],
        source_type="loan_insurance_accrual",
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


# --- Pólizas manuales (C-1) ---

# Cuentas que mantienen un saldo espejo fuera del ledger (instrumentos,
# cartera, activos fijos y préstamos). Una póliza manual contra ellas
# descuadraría ese espejo, así que se capturan desde su módulo.
MODULE_CONTROLLED_CODES = {
    CODE_CASH_BANK: "Movimientos",
    CODE_IN_TRANSIT: "Movimientos",
    CODE_CREDIT_CARDS: "Movimientos",
    CODE_ACCOUNTS_RECEIVABLE: "Por cobrar",
    CODE_ACCOUNTS_PAYABLE: "Por pagar",
    CODE_FIXED_ASSETS: "Patrimonio",
    CODE_ACCUMULATED_DEPRECIATION: "Patrimonio",
    CODE_LOANS_PAYABLE: "Patrimonio",
}

MANUAL_SOURCE = "manual"
MAX_MANUAL_LINES = 100
OPENING_SOURCE = "opening"
# Pólizas que nacen a mano y por eso se revierten a mano desde el diario. Las
# de operaciones se cancelan en su módulo; la de cierre anual, reabriendo el año.
HAND_REVERSIBLE_SOURCES = (MANUAL_SOURCE, OPENING_SOURCE)


@dataclass(frozen=True)
class ManualLine:
    """Línea capturada por el contador: la cuenta viene por id, no por código."""

    account_id: str
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    description: str | None = None


def manual_entry(
    db: Session,
    organization_id: str,
    date: date_type,
    description: str,
    lines: list[ManualLine],
    reference: str | None = None,
    created_by: str | None = None,
) -> JournalEntry:
    """Póliza de diario capturada a mano.

    Valida lo propio de una captura manual (fecha, cuentas permitidas) y deja
    al motor lo demás: cuadre, montos, mes cerrado y folio. No hace commit.
    """
    if date > date_type.today():
        raise AccountingError("No se puede asentar una póliza con fecha futura.")
    description = (description or "").strip()
    if not description:
        raise AccountingError("La póliza necesita un concepto.")
    if not 2 <= len(lines) <= MAX_MANUAL_LINES:
        raise AccountingError(f"Una póliza lleva entre 2 y {MAX_MANUAL_LINES} líneas.")
    reference = (reference or "").strip() or None
    if reference and reference.startswith(REVERSAL_PREFIX):
        raise AccountingError(
            f"La referencia no puede empezar con '{REVERSAL_PREFIX}'; esa marca la pone Atlas Financials al revertir."
        )

    wanted = {line.account_id for line in lines}
    accounts = {
        account.id: account
        for account in db.query(Account)
        .filter(Account.organization_id == organization_id, Account.id.in_(wanted))
        .all()
    }
    specs: list[LineSpec] = []
    for line in lines:
        account = accounts.get(line.account_id)
        if account is None:
            raise LookupError("Esa cuenta no existe.")
        if not account.active:
            raise AccountingError(f"La cuenta {account.code} está inactiva.")
        if account.parent_id is None:
            raise AccountingError(
                f"Las pólizas van a cuentas de detalle, no a la cuenta mayor {account.code}."
            )
        if account.code in MODULE_CONTROLLED_CODES:
            raise AccountingError(
                f"La cuenta {account.code} la mueven los módulos. Para bancos y tarjetas usa "
                "Movimientos; para cartera, Por cobrar y Por pagar; para activos fijos y "
                "préstamos, Patrimonio."
            )
        specs.append(
            LineSpec(account.code, debit=line.debit, credit=line.credit, description=line.description)
        )

    entry = post_journal_entry(
        db,
        organization_id,
        date=date,
        description=description,
        lines=specs,
        source_type=MANUAL_SOURCE,
        reference=reference,
        created_by=created_by,
        kind="DIARIO",
    )
    # El reverso la busca por (source_type, source_id) como a cualquier operación.
    entry.source_id = entry.id
    db.flush()
    return entry


def reverse_manual_entry(
    db: Session,
    organization_id: str,
    entry: JournalEntry,
    date: date_type,
    description: str | None = None,
    created_by: str | None = None,
) -> JournalEntry:
    """Reverso de una póliza manual o de apertura: espejo, una sola vez, nunca sobre un reverso.

    El reverso de una apertura lleva la fecha de la apertura: fechado después,
    los meses intermedios contarían dos aperturas. Por eso ignora la `date`
    recibida y usa `entry.date`; el candado de ejercicio del motor sigue aplicando.
    """
    if entry.source_type == YEAR_CLOSE_SOURCE:
        raise AccountingError("Una póliza de cierre se deshace reabriendo el ejercicio.")
    if entry.source_type not in HAND_REVERSIBLE_SOURCES:
        raise AccountingError("Esta póliza nació de una operación; cancélala desde su módulo.")
    if entry.reference and entry.reference.startswith(REVERSAL_PREFIX):
        raise AccountingError("Un reverso no se revierte; captura una póliza nueva.")
    if entry.status != "POSTED":
        raise AccountingError("Esta póliza no está contabilizada.")
    if entry.source_type == OPENING_SOURCE:
        date = entry.date
    else:
        if date < entry.date:
            raise AccountingError("El reverso no puede ser anterior a la póliza original.")
        if date > date_type.today():
            raise AccountingError("No se puede asentar una póliza con fecha futura.")
    already = (
        db.query(JournalEntry.id)
        .filter(JournalEntry.organization_id == organization_id, JournalEntry.reference == f"{REVERSAL_PREFIX}{entry.id}")
        .first()
    )
    if already is not None:
        raise AccountingError("Esta póliza ya fue revertida.")
    text = (description or "").strip() or f"Reverso de {entry.folio}: {entry.description}"
    return reversal_of(db, organization_id, entry, text[:500], date, created_by=created_by)


# --- Apertura (C-2) ---

# La cuenta contra la que cuadra la apertura: 3200 por defecto, 3100 si el
# contador prefiere llevar la diferencia a capital, 3901 mientras la apertura es
# provisional (lo que aún no tiene documento queda "por identificar").
OPENING_BALANCING_CODES = (CODE_RETAINED_EARNINGS, CODE_CAPITAL, CODE_OPENING_BRIDGE)
BALANCE_SHEET_TYPES = ("ASSET", "LIABILITY", "EQUITY")
MAX_OPENING_LINES = 100


@dataclass(frozen=True)
class OpeningLine:
    """Saldo inicial de una cuenta, en su naturaleza (deudora o acreedora), >= 0."""

    account_id: str
    amount: Decimal


def opening_source_id(organization_id: str) -> str:
    return f"opening:{organization_id}"


def live_opening_entry(db: Session, organization_id: str) -> JournalEntry | None:
    """La apertura vigente: contabilizada, que no es un reverso y que nadie revirtió.

    El reverso conserva `source_type`/`source_id` (lo hace `reversal_of`), así
    que originales y reversos salen de la misma consulta y se separan por
    `reference`.
    """
    entries = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == organization_id,
            JournalEntry.source_type == OPENING_SOURCE,
            JournalEntry.source_id == opening_source_id(organization_id),
            JournalEntry.status == "POSTED",
        )
        .order_by(JournalEntry.created_at.desc())
        .all()
    )
    reversed_ids = {
        entry.reference[len(REVERSAL_PREFIX):]
        for entry in entries
        if entry.reference and entry.reference.startswith(REVERSAL_PREFIX)
    }
    return next(
        (
            entry
            for entry in entries
            if not (entry.reference or "").startswith(REVERSAL_PREFIX) and entry.id not in reversed_ids
        ),
        None,
    )


def opening_entry(
    db: Session,
    organization_id: str,
    date: date_type,
    lines: list[OpeningLine],
    balancing_code: str = CODE_RETAINED_EARNINGS,
    description: str | None = None,
    created_by: str | None = None,
) -> JournalEntry:
    """Póliza de apertura: los saldos con los que la empresa llega a Atlas Financials.

    Cada cuenta de balance entra en su naturaleza (activo al cargo; pasivo y
    capital al abono) y la diferencia va a la cuenta de cuadre. Las cuentas con
    saldo espejo abren desde su módulo. Una sola apertura viva por empresa; para
    corregirla se revierte y se captura otra. No hace commit.
    """
    if balancing_code not in OPENING_BALANCING_CODES:
        raise AccountingError(
            "La apertura cuadra contra Resultados Acumulados (3200), Capital (3100) "
            "o Saldos de apertura por identificar (3901)."
        )
    if date > date_type.today():
        raise AccountingError("No se puede asentar una póliza con fecha futura.")
    if len(lines) > MAX_OPENING_LINES:
        raise AccountingError(f"La apertura lleva hasta {MAX_OPENING_LINES} cuentas.")
    existing = live_opening_entry(db, organization_id)
    if existing is not None:
        raise AccountingError(
            f"Ya existe una póliza de apertura ({existing.folio}). Reviértela desde el diario para capturar otra."
        )

    wanted = {line.account_id for line in lines}
    accounts = {
        account.id: account
        for account in db.query(Account)
        .filter(Account.organization_id == organization_id, Account.id.in_(wanted))
        .all()
    }
    specs: list[LineSpec] = []
    seen: set[str] = set()
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    for line in lines:
        account = accounts.get(line.account_id)
        if account is None:
            raise LookupError("Esa cuenta no existe.")
        if account.id in seen:
            raise AccountingError(f"La cuenta {account.code} aparece dos veces.")
        seen.add(account.id)
        if not account.active:
            raise AccountingError(f"La cuenta {account.code} está inactiva.")
        if account.parent_id is None:
            raise AccountingError(
                f"Las pólizas van a cuentas de detalle, no a la cuenta mayor {account.code}."
            )
        if account.type not in BALANCE_SHEET_TYPES:
            raise AccountingError("La apertura sólo lleva cuentas de balance; ingresos y gastos empiezan en cero.")
        if account.code in MODULE_CONTROLLED_CODES:
            raise AccountingError(
                f"La cuenta {account.code} abre desde su módulo: bancos y tarjetas en Movimientos, "
                "cartera en Por cobrar y Por pagar, activos fijos y préstamos en Patrimonio."
            )
        if account.code == balancing_code:
            raise AccountingError(f"La cuenta {account.code} es la de cuadre; su saldo se calcula.")
        if account.code == CODE_OPENING_BRIDGE:
            raise AccountingError(
                f"La cuenta {CODE_OPENING_BRIDGE} es la puente de la apertura; su saldo se calcula, no se captura."
            )
        amount = Decimal(line.amount).quantize(TWO_PLACES)
        if amount < 0:
            raise AccountingError("Los saldos iniciales no pueden ser negativos.")
        if amount == 0:
            continue  # una cuenta sin saldo no lleva línea
        if account.type == "ASSET":
            specs.append(LineSpec(account.code, debit=amount))
            total_debit += amount
        else:
            specs.append(LineSpec(account.code, credit=amount))
            total_credit += amount

    if not specs:
        raise AccountingError("Captura el saldo de al menos una cuenta.")
    residual = total_debit - total_credit
    if residual > 0:
        specs.append(LineSpec(balancing_code, credit=residual, description="Cuadre de la apertura"))
    elif residual < 0:
        specs.append(LineSpec(balancing_code, debit=-residual, description="Cuadre de la apertura"))

    text = (description or "").strip() or f"Saldos iniciales al {date:%d/%m/%Y}"
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=text[:500],
        lines=specs,
        source_type=OPENING_SOURCE,
        source_id=opening_source_id(organization_id),
        created_by=created_by,
        kind="DIARIO",
    )


OPENING_ADJUSTMENT_SOURCE = "opening_adjustment"


def opening_adjustment_entry(
    db: Session,
    organization_id: str,
    account_name: str,
    difference: Decimal,
    date: date_type,
    source_id: str,
    account_code: str = CODE_CASH_BANK,
    liability: bool = False,
    created_by: str | None = None,
) -> JournalEntry:
    """Ajuste del saldo de apertura de un instrumento, contra la cuenta puente 3901.

    `difference` = apertura nueva − apertura anterior, en la naturaleza del
    instrumento (en una tarjeta, más deuda es positivo).

    Activo que sube:  Cargo instrumento / Abono 3901.   Activo que baja: al revés.
    Pasivo que sube:  Cargo 3901 / Abono 2200.          Pasivo que baja: al revés.

    Va fechado en la fecha de corte, no el día de la captura: las operaciones
    registradas desde el corte quedan como están y sólo el punto de partida se
    corrige. No hace commit.
    """
    difference = Decimal(difference).quantize(TWO_PLACES)
    if difference == 0:
        raise AccountingError("El ajuste no cambia el saldo de apertura.")
    amount = abs(difference)
    instrument_debit = (difference > 0) != liability
    instrument = LineSpec(
        account_code,
        debit=amount if instrument_debit else Decimal("0"),
        credit=Decimal("0") if instrument_debit else amount,
        description=account_name,
    )
    bridge = LineSpec(
        CODE_OPENING_BRIDGE,
        debit=Decimal("0") if instrument_debit else amount,
        credit=amount if instrument_debit else Decimal("0"),
        description="Saldo de apertura por identificar",
    )
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=f"Ajuste de apertura de {account_name}"[:500],
        lines=[instrument, bridge],
        source_type=OPENING_ADJUSTMENT_SOURCE,
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


PROCESSOR_CUTOFF_SOURCE = "processor_cutoff_close"


def processor_cutoff_close_entry(
    db: Session,
    organization_id: str,
    processor_name: str,
    amount: Decimal,
    date: date_type,
    source_id: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Deja un procesador de pagos en cero a la fecha de corte (L3-3).

    Las ventas con tarjeta anteriores al corte siguen en 1110 aunque ese dinero
    ya llegó al banco y está en su saldo de apertura: el activo se cuenta dos
    veces. El cierre lo cancela contra la cuenta puente de la apertura:

        Cargo 3901 Saldos de apertura por identificar / Abono 1110 Cobros en tránsito

    Va fechado en el corte. Las ventas no se tocan y lo posterior al corte
    sigue por liquidar. No hace commit.
    """
    amount = Decimal(amount).quantize(TWO_PLACES)
    if amount <= 0:
        raise AccountingError("El procesador no tiene saldo al corte que cerrar.")
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=f"Cierre de {processor_name} al corte: lo anterior ya está en la apertura del banco"[:500],
        lines=[
            LineSpec(CODE_OPENING_BRIDGE, debit=amount, credit=Decimal("0"), description="Ya incluido en la apertura del banco"),
            LineSpec(CODE_IN_TRANSIT, debit=Decimal("0"), credit=amount, description=processor_name),
        ],
        source_type=PROCESSOR_CUTOFF_SOURCE,
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


def equity_regularization_entry(
    db: Session,
    organization_id: str,
    *,
    money_account_name: str,
    money_code: str,
    equity_code: str,
    delta: Decimal,
    date: date_type,
    source_id: str,
    reason: str,
    created_by: str | None = None,
) -> JournalEntry:
    """Regulariza una cuenta de dinero contra la cuenta de patrimonio que indique
    la contadora (L4-5): una diferencia que corresponde a la apertura, sin
    simular venta, gasto, depósito ni retiro.

    `delta` es el cambio del saldo de la cuenta de dinero (activo):

        Sube  (delta > 0):  Cargo 1100 cuenta de dinero / Abono patrimonio
        Baja  (delta < 0):  Cargo patrimonio / Abono 1100 cuenta de dinero

    El sentido lo dicta llevar la cuenta de dinero hacia su saldo objetivo; la
    contadora sólo elige contra qué cuenta de patrimonio. No hace commit.
    """
    delta = Decimal(delta).quantize(TWO_PLACES)
    if delta == 0:
        raise AccountingError("La regularización no cambia el saldo.")
    amount = abs(delta)
    money_up = delta > 0
    money = LineSpec(
        money_code,
        debit=amount if money_up else Decimal("0"),
        credit=Decimal("0") if money_up else amount,
        description=money_account_name,
    )
    equity = LineSpec(
        equity_code,
        debit=Decimal("0") if money_up else amount,
        credit=amount if money_up else Decimal("0"),
        description="Regularización contra patrimonio",
    )
    return post_journal_entry(
        db,
        organization_id,
        date=date,
        description=f"Regularización de {money_account_name} contra patrimonio: {reason}"[:500],
        lines=[money, equity],
        source_type=EQUITY_REGULARIZATION_SOURCE,
        source_id=source_id,
        created_by=created_by,
        kind="DIARIO",
    )


# --- Cierre de ejercicio (C-2) ---

RESULT_TYPES = ("REVENUE", "EXPENSE")


def year_close_entry(
    db: Session,
    organization_id: str,
    year: int,
    created_by: str | None = None,
) -> JournalEntry | None:
    """Póliza de cierre: deja en cero cada cuenta de resultados y traspasa la
    utilidad (o la pérdida) a Resultados Acumulados (3200), fechada el 31 de diciembre.

    El neto de cada cuenta incluye los cierres y reaperturas previos del mismo
    año, que se anulan entre sí: recerrar un año reabierto produce el cierre
    correcto. Sin cuentas con neto regresa None (el año se cierra sin póliza).
    Entra aunque diciembre esté cerrado por mes (`bypass_period_lock`): el
    módulo de periodos es dueño del candado. No hace commit.
    """
    start, end = date_type(year, 1, 1), date_type(year, 12, 31)
    rows = (
        db.query(
            Account.code,
            func.coalesce(func.sum(JournalEntryLine.debit), 0),
            func.coalesce(func.sum(JournalEntryLine.credit), 0),
        )
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .filter(
            Account.organization_id == organization_id,
            Account.type.in_(RESULT_TYPES),
            Account.parent_id.isnot(None),
            JournalEntry.organization_id == organization_id,
            JournalEntry.status == "POSTED",
            JournalEntry.date >= start,
            JournalEntry.date <= end,
        )
        .group_by(Account.code)
        .order_by(Account.code)
        .all()
    )
    lines: list[LineSpec] = []
    result = Decimal("0")  # acreedor positivo: utilidad
    for code, debit, credit in rows:
        net = (Decimal(debit or 0) - Decimal(credit or 0)).quantize(TWO_PLACES)
        if net > 0:  # saldo deudor (gasto): se abona
            lines.append(LineSpec(code, credit=net))
            result -= net
        elif net < 0:  # saldo acreedor (ingreso): se carga
            lines.append(LineSpec(code, debit=-net))
            result += -net
    if not lines:
        return None
    if result > 0:
        lines.append(LineSpec(CODE_RETAINED_EARNINGS, credit=result, description="Utilidad del ejercicio"))
    elif result < 0:
        lines.append(LineSpec(CODE_RETAINED_EARNINGS, debit=-result, description="Pérdida del ejercicio"))
    return post_journal_entry(
        db,
        organization_id,
        date=end,
        description=f"Cierre del ejercicio {year}",
        lines=lines,
        source_type=YEAR_CLOSE_SOURCE,
        source_id=f"year_close:{year}",
        created_by=created_by,
        kind="DIARIO",
        bypass_period_lock=True,
    )
