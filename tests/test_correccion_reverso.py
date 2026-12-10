"""R3-02 (G-núcleo): corregir lo pagado o cobrado con reverso y reemisión.

Corregir fecha, monto, cuenta o concepto de un gasto pagado o un ingreso
cobrado revierte lo vivo en su fecha original y reemite con los datos nuevos,
en una sola transacción. Nada se borra ni se edita; los folios no dejan hueco.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.accounting import FolioCounter, JournalEntry, JournalEntryLine
from app.models.bank_reconciliation import BankMatch, BankStatement, BankStatementLine
from app.models.change_log import ChangeLog
from app.models.income import Income
from app.models.transaction import FinancialTransaction
from app.services.accounting.rules import REVERSAL_PREFIX, reversal_of
from tests.helpers import auth_headers, register

TODAY = date.today()
THIS_MONTH = TODAY.replace(day=1)
LAST_MONTH = THIS_MONTH - timedelta(days=1)
# El caso real: el gasto de $15,000 del 2-dic. Si hoy es día 1, sirve el 1.
ORIG = min(THIS_MONTH.replace(day=2), TODAY)


def _period(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="50000"))
    cats = {c["kind"] + ":" + c["name"]: c for c in client.get("/api/categories", headers=headers).json()}
    cash = client.get("/api/accounts", headers=headers).json()[0]
    return headers, cats, cash


def _bank(client, headers, opening="10000"):
    response = client.post(
        "/api/accounts", headers=headers, json={"name": "BBVA", "type": "BANK", "opening_balance": opening}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _expense(client, headers, cats, account, amount="15000", when=ORIG):
    response = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Renta de diciembre",
            "amount": amount,
            "tax_rate": "0.16",
            "category_id": cats["EXPENSE:Renta"]["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _income(client, headers, cats, account, amount="11600", when=TODAY):
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Cobro estudios",
            "amount": amount,
            "tax_rate": "0.16",
            "category_id": cats["INCOME:Ventas"]["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
            "payment_method": "TRANSFERENCIA",
            "reference": "SPEI-123",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _balance(client, headers, account_id) -> Decimal:
    accounts = client.get("/api/accounts", headers=headers).json()
    return Decimal(str(next(a for a in accounts if a["id"] == account_id)["current_balance"]))


def _trial(client, headers, as_of: date | None = None):
    params = {"as_of": as_of.isoformat()} if as_of else {}
    rows = client.get("/api/accounting/trial-balance", headers=headers, params=params).json()["rows"]
    return {row["code"]: Decimal(str(row["balance"])) for row in rows}


def _entries(db, org_id, source_type, source_id):
    return (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == org_id,
            JournalEntry.source_type == source_type,
            JournalEntry.source_id == source_id,
        )
        .order_by(JournalEntry.created_at, JournalEntry.folio)
        .all()
    )


def _assert_balanced(db, entries):
    for entry in entries:
        lines = db.query(JournalEntryLine).filter(JournalEntryLine.journal_entry_id == entry.id).all()
        assert sum(Decimal(line.debit) for line in lines) == sum(Decimal(line.credit) for line in lines)


def _gaps(client, headers, day: date):
    response = client.get("/api/accounting/folio-gaps", headers=headers, params={"period": _period(day)})
    assert response.status_code == 200, response.text
    return response.json()


def _patch_expense(client, headers, expense_id, body):
    return client.patch(f"/api/expenses/{expense_id}", headers=headers, json=body)


# --- G2: gasto pagado -----------------------------------------------------------


def test_gasto_pagado_cambia_fecha_y_monto(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    expense = _expense(client, headers, cats, cash)
    assert _balance(client, headers, cash["id"]) == Decimal("35000.00")
    original = _entries(db, org_id, "expense", expense["id"])
    assert len(original) == 1

    sin_motivo = _patch_expense(client, headers, expense["id"], {"amount": "14500"})
    assert sin_motivo.status_code == 400
    assert "motivo" in sin_motivo.json()["detail"]

    response = _patch_expense(
        client,
        headers,
        expense["id"],
        {
            "date": LAST_MONTH.isoformat(),
            "amount": "14500",
            "reason": "La factura dice 14,500 y es de noviembre",
            # Toca el IVA de un mes anterior: se confirma (Abraham, 10-dic).
            "confirm_prior_month_tax": True,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == LAST_MONTH.isoformat()
    assert Decimal(body["amount"]) == Decimal("14500.00")
    assert Decimal(body["subtotal"]) == Decimal("12500.00")
    assert Decimal(body["tax_amount"]) == Decimal("2000.00")
    assert body["status"] == "PAID"

    # Saldo: 50,000 − 14,500. El primer pago se devolvió completo.
    assert _balance(client, headers, cash["id"]) == Decimal("35500.00")
    trial = _trial(client, headers)
    assert trial["5300"] == Decimal("12500.00")
    assert trial["1190"] == Decimal("2000.00")

    entries = _entries(db, org_id, "expense", expense["id"])
    _assert_balanced(db, entries)
    assert len(entries) == 3  # original, su espejo y la reemitida
    mirror = next(e for e in entries if e.reference == f"{REVERSAL_PREFIX}{original[0].id}")
    assert mirror.date == ORIG  # el reverso va con la fecha original
    assert mirror.folio.startswith(f"Dr-{_period(ORIG)}-")
    reissued = next(e for e in entries if e.correction_of_id)
    assert reissued.correction_of_id == original[0].id
    assert reissued.kind == "EGRESO"
    assert reissued.date == LAST_MONTH
    assert reissued.folio.startswith(f"Eg-{_period(LAST_MONTH)}-")

    # Sin huecos en ninguno de los dos meses.
    assert _gaps(client, headers, ORIG)["gaps"] == 0
    assert _gaps(client, headers, LAST_MONTH)["gaps"] == 0

    # Bitácora: el gasto, la póliza revertida y la reemitida.
    logs = db.query(ChangeLog).filter(ChangeLog.organization_id == org_id).all()
    update = next(log for log in logs if log.entity_id == expense["id"] and log.action == "UPDATE")
    assert update.reason.startswith("La factura")
    assert update.changes["amount"] == {"old": "15000.00", "new": "14500.00"}
    assert any(log.entity_type == "journal_entry" and log.action == "REVERSE" for log in logs)
    created = next(log for log in logs if log.entity_type == "journal_entry" and log.action == "CREATE")
    assert created.changes["correction_of"]["new"] == original[0].folio


def test_gasto_pagado_cambia_de_cuenta(client, db):
    headers, cats, cash = _setup(client)
    bank = _bank(client, headers)
    expense = _expense(client, headers, cats, cash, amount="1160")

    response = _patch_expense(
        client, headers, expense["id"], {"financial_account_id": bank["id"], "reason": "Se pagó con BBVA"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["financial_account_id"] == bank["id"]
    assert _balance(client, headers, cash["id"]) == Decimal("50000.00")
    assert _balance(client, headers, bank["id"]) == Decimal("8840.00")
    _assert_balanced(db, _entries(db, headers["X-Organization-ID"], "expense", expense["id"]))

    # Reenviar lo mismo no reemite nada.
    again = _patch_expense(
        client, headers, expense["id"], {"financial_account_id": bank["id"], "reason": "Se pagó con BBVA"}
    )
    assert again.status_code == 200
    assert len(_entries(db, headers["X-Organization-ID"], "expense", expense["id"])) == 3


def _close_last_month(client, headers):
    response = client.post(
        "/api/periods/close", headers=headers, json={"year": LAST_MONTH.year, "month": LAST_MONTH.month}
    )
    assert response.status_code == 200, response.text


def test_mes_origen_cerrado_se_rechaza(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, when=LAST_MONTH)
    _close_last_month(client, headers)
    response = _patch_expense(
        client, headers, expense["id"], {"date": TODAY.isoformat(), "reason": "Era de este mes"}
    )
    assert response.status_code == 400
    assert "está cerrado" in response.json()["detail"]
    assert _balance(client, headers, cash["id"]) == Decimal("35000.00")


def test_mes_destino_cerrado_o_fecha_futura_se_rechaza(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash)
    _close_last_month(client, headers)
    closed = _patch_expense(
        client, headers, expense["id"], {"date": LAST_MONTH.isoformat(), "reason": "Era de noviembre"}
    )
    assert closed.status_code == 400
    assert "está cerrado" in closed.json()["detail"]

    future = _patch_expense(
        client, headers, expense["id"], {"date": (TODAY + timedelta(days=3)).isoformat(), "reason": "Se paga luego"}
    )
    assert future.status_code == 400
    assert "posterior a hoy" in future.json()["detail"]
    assert _balance(client, headers, cash["id"]) == Decimal("35000.00")


def _match_in_statement(client, db, headers, bank, expense):
    movement = (
        db.query(FinancialTransaction)
        .filter(FinancialTransaction.source_type == "expense", FinancialTransaction.source_id == expense["id"])
        .one()
    )
    content = f"Fecha,Concepto,Referencia,Cargo,Abono\n{ORIG.strftime('%d/%m/%Y')},Renta,,1160.00,\n".encode()
    upload = client.post(
        "/api/bank-statements",
        headers=headers,
        files={"file": ("estado.csv", content, "text/csv")},
        data={"financial_account_id": bank["id"]},
    )
    assert upload.status_code == 201, upload.text
    detail = upload.json()
    line = detail["lines"][0]
    matched = client.post(
        f"/api/bank-statements/{detail['statement']['id']}/lines/{line['id']}/match",
        headers=headers,
        json={"transaction_ids": [movement.id]},
    )
    assert matched.status_code == 200, matched.text
    return detail["statement"]["id"], line["id"]


def test_estado_de_cuenta_cerrado_se_rechaza(client, db):
    headers, cats, _cash = _setup(client)
    bank = _bank(client, headers)
    expense = _expense(client, headers, cats, bank, amount="1160")
    statement_id, _line_id = _match_in_statement(client, db, headers, bank, expense)
    db.get(BankStatement, statement_id).status = "CLOSED"
    db.flush()

    response = _patch_expense(client, headers, expense["id"], {"amount": "1000", "reason": "Monto real"})
    assert response.status_code == 400
    assert "estado de cuenta cerrado" in response.json()["detail"]
    assert _balance(client, headers, bank["id"]) == Decimal("8840.00")


def test_estado_de_cuenta_abierto_se_desliga(client, db):
    headers, cats, _cash = _setup(client)
    bank = _bank(client, headers)
    expense = _expense(client, headers, cats, bank, amount="1160")
    _statement_id, line_id = _match_in_statement(client, db, headers, bank, expense)

    response = _patch_expense(client, headers, expense["id"], {"amount": "1000", "reason": "Monto real"})
    assert response.status_code == 200, response.text
    line = db.get(BankStatementLine, line_id)
    db.refresh(line)
    assert line.status == "PENDING"
    assert db.query(BankMatch).filter(BankMatch.line_id == line_id).count() == 0
    assert _balance(client, headers, bank["id"]) == Decimal("9000.00")


def test_cancelar_despues_de_corregir_revierte_solo_lo_vivo(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    expense = _expense(client, headers, cats, cash)
    _patch_expense(client, headers, expense["id"], {"amount": "14500", "reason": "Monto real"})
    _patch_expense(client, headers, expense["id"], {"description": "Renta local", "reason": "Concepto"})
    assert _balance(client, headers, cash["id"]) == Decimal("35500.00")

    cancelled = client.post(f"/api/expenses/{expense['id']}/cancel", headers=headers, json={"reason": "Duplicado"})
    assert cancelled.status_code == 200, cancelled.text
    assert _balance(client, headers, cash["id"]) == Decimal("50000.00")
    trial = _trial(client, headers)
    assert trial.get("5300", Decimal("0")) == 0
    assert trial.get("1190", Decimal("0")) == 0

    entries = _entries(db, org_id, "expense", expense["id"])
    _assert_balanced(db, entries)
    originals = [e for e in entries if not (e.reference or "").startswith(REVERSAL_PREFIX)]
    mirrors = [e.reference[len(REVERSAL_PREFIX):] for e in entries if (e.reference or "").startswith(REVERSAL_PREFIX)]
    # Cada póliza tiene exactamente un espejo: nada se revirtió dos veces.
    assert sorted(mirrors) == sorted(e.id for e in originals)
    assert len(originals) == 3


def test_cancelar_con_fecha_original(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    expense = _expense(client, headers, cats, cash, when=LAST_MONTH)
    response = client.post(
        f"/api/expenses/{expense['id']}/cancel",
        headers=headers,
        json={"reason": "Duplicado", "reversal_date": "original"},
    )
    assert response.status_code == 200, response.text
    mirror = next(e for e in _entries(db, org_id, "expense", expense["id"]) if e.reference)
    assert mirror.date == LAST_MONTH
    assert mirror.folio.startswith(f"Dr-{_period(LAST_MONTH)}-")
    reversal = (
        db.query(FinancialTransaction)
        .filter(FinancialTransaction.source_type == "expense_reversal", FinancialTransaction.source_id == expense["id"])
        .one()
    )
    assert reversal.date == LAST_MONTH
    assert _balance(client, headers, cash["id"]) == Decimal("50000.00")


def test_cancelar_con_fecha_original_en_mes_cerrado_se_rechaza(client, db):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, when=LAST_MONTH)
    _close_last_month(client, headers)
    url = f"/api/expenses/{expense['id']}/cancel"
    original = client.post(url, headers=headers, json={"reason": "Duplicado", "reversal_date": "original"})
    assert original.status_code == 400
    assert "fecha de hoy" in original.json()["detail"]
    # Por omisión, hoy: el comportamiento de siempre.
    today = client.post(url, headers=headers, json={"reason": "Duplicado"})
    assert today.status_code == 200, today.text
    mirror = next(e for e in _entries(db, headers["X-Organization-ID"], "expense", expense["id"]) if e.reference)
    assert mirror.date == TODAY


# --- G3: ingreso cobrado --------------------------------------------------------


def test_ingreso_con_fecha_futura_se_mueve_a_hoy(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    income = _income(client, headers, cats, cash)
    # Así quedó el cobro del 15-dic: capturado antes de la regla de fechas futuras.
    future = TODAY + timedelta(days=11)
    db.get(Income, income["id"]).date = future
    for entry in _entries(db, org_id, "income", income["id"]):
        entry.date = future
    for movement in db.query(FinancialTransaction).filter(FinancialTransaction.source_id == income["id"]):
        movement.date = future
    db.flush()
    assert _trial(client, headers, TODAY).get("4100", Decimal("0")) == 0

    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"date": TODAY.isoformat(), "reason": "El cliente pagó hoy"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["date"] == TODAY.isoformat()
    assert _balance(client, headers, cash["id"]) == Decimal("61600.00")
    # Hoy ya se ve la venta; el original y su espejo se anulan el día futuro.
    assert _trial(client, headers, TODAY)["4100"] == Decimal("10000.00")
    assert _trial(client, headers, future)["4100"] == Decimal("10000.00")

    entries = _entries(db, org_id, "income", income["id"])
    _assert_balanced(db, entries)
    reissued = next(e for e in entries if e.correction_of_id)
    assert reissued.date == TODAY
    assert reissued.kind == "INGRESO"
    movement = (
        db.query(FinancialTransaction)
        .filter(
            FinancialTransaction.source_type == "income",
            FinancialTransaction.source_id == income["id"],
            FinancialTransaction.date == TODAY,
        )
        .one()
    )
    # La forma de pago y la referencia del cobro se conservan.
    assert movement.payment_method == "TRANSFERENCIA"
    assert movement.reference == "SPEI-123"


def test_ingreso_cobrado_cambia_monto_y_cancela_en_fecha_original(client, db):
    headers, cats, cash = _setup(client)
    income = _income(client, headers, cats, cash)
    fixed = client.patch(
        f"/api/income/{income['id']}", headers=headers, json={"amount": "5800", "reason": "Pagó la mitad"}
    )
    assert fixed.status_code == 200, fixed.text
    assert Decimal(fixed.json()["tax_amount"]) == Decimal("800.00")
    assert _balance(client, headers, cash["id"]) == Decimal("55800.00")
    cancelled = client.post(
        f"/api/income/{income['id']}/cancel",
        headers=headers,
        json={"reason": "No era venta", "reversal_date": "original"},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert _balance(client, headers, cash["id"]) == Decimal("50000.00")
    assert _trial(client, headers).get("4100", Decimal("0")) == 0


def test_reversal_of_rechaza_fecha_futura(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    expense = _expense(client, headers, cats, cash)
    entry = _entries(db, org_id, "expense", expense["id"])[0]
    with pytest.raises(ValueError, match="posterior a hoy"):
        reversal_of(db, org_id, entry, "Reverso adelantado", TODAY + timedelta(days=5))


# --- Aislamiento, reportes y folios -----------------------------------------------


def test_otra_empresa_no_corrige_ni_cancela(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash)
    income = _income(client, headers, cats, cash)
    otros, _, _ = _setup(client, email="otro@example.com")

    assert _patch_expense(client, otros, expense["id"], {"amount": "1", "reason": "Intruso"}).status_code == 404
    assert (
        client.patch(f"/api/income/{income['id']}", headers=otros, json={"amount": "1", "reason": "Intruso"}).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/expenses/{expense['id']}/cancel", headers=otros, json={"reason": "Intruso", "reversal_date": "original"}
        ).status_code
        == 404
    )
    # Los folios de egreso e ingreso de la primera empresa no aparecen en la otra.
    theirs = {item["kind"]: item["issued"] for item in _gaps(client, otros, ORIG)["series"]}
    ours = {item["kind"]: item["issued"] for item in _gaps(client, headers, ORIG)["series"]}
    assert ours["EGRESO"] >= 1 and theirs["EGRESO"] == 0
    assert _balance(client, headers, cash["id"]) == Decimal("46600.00")


def test_balanza_coincide_con_reportes(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash)
    _patch_expense(
        client, headers, expense["id"], {"date": LAST_MONTH.isoformat(), "amount": "14500", "reason": "Ajuste", "confirm_prior_month_tax": True}
    )
    start, end = LAST_MONTH.replace(day=1), TODAY
    report = client.get(
        "/api/reports/profit-loss", headers=headers, params={"start": start.isoformat(), "end": end.isoformat()}
    ).json()
    trial = _trial(client, headers)
    assert Decimal(str(report["total_expenses"])) == trial["5300"] == Decimal("12500.00")
    sheet = client.get("/api/reports/balance-sheet", headers=headers, params={"as_of": TODAY.isoformat()}).json()
    assert sheet["balanced"] is True
    assert trial["1100"] == _balance(client, headers, cash["id"])


def test_huecos_de_folio_se_detectan(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    expense = _expense(client, headers, cats, cash, amount="1160")
    assert _gaps(client, headers, ORIG)["gaps"] == 0

    # Lo que hicieron los scripts del 3-dic: mover el folio de una póliza a otro mes.
    entry = _entries(db, org_id, "expense", expense["id"])[0]
    old_folio = entry.folio
    entry.folio = f"Eg-{_period(LAST_MONTH)}-0099"
    counter = (
        db.query(FolioCounter)
        .filter(FolioCounter.organization_id == org_id, FolioCounter.kind == "DIARIO", FolioCounter.period == _period(ORIG))
        .first()
    )
    if counter is not None:
        counter.next_number += 1  # un folio de diario entregado y nunca usado
    db.flush()

    report = _gaps(client, headers, ORIG)
    egresos = next(item for item in report["series"] if item["kind"] == "EGRESO")
    assert old_folio in egresos["missing"]
    assert any(item["folio"] == entry.folio for item in report["out_of_period"])
    assert report["gaps"] >= 1
    if counter is not None:
        diario = next(item for item in report["series"] if item["kind"] == "DIARIO")
        assert len(diario["missing"]) == 1

    bad = client.get("/api/accounting/folio-gaps", headers=headers, params={"period": "2026-13"})
    assert bad.status_code == 422
