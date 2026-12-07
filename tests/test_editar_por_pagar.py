"""R3-04 (G4): editar una cuenta por pagar.

Monto y fecha reemiten sólo el registro (devengo) con reverso en su fecha
original; los pagos no se tocan. El monto nunca queda debajo de lo pagado y el
IVA se recalcula. Cancelar puede revertir en la fecha original.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.models.accounting import JournalEntry, JournalEntryLine
from app.models.change_log import ChangeLog
from app.models.transaction import FinancialTransaction
from app.services.accounting.rules import REVERSAL_PREFIX
from tests.helpers import auth_headers, register

TODAY = date.today()
THIS_MONTH = TODAY.replace(day=1)
LAST_MONTH = THIS_MONTH - timedelta(days=1)


def _period(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="50000"))
    account = client.get("/api/accounts", headers=headers).json()[0]
    renta = next(
        c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json() if c["name"] == "Renta"
    )
    vendor = client.post("/api/vendors", headers=headers, json={"name": "Inmobiliaria Centro"}).json()
    return headers, account, renta, vendor


def _create(client, headers, renta, vendor, amount="11600", when=THIS_MONTH):
    response = client.post(
        "/api/payables",
        headers=headers,
        json={
            "vendor_id": vendor["id"],
            "description": "Renta del mes",
            "amount": amount,
            "tax_rate": "0.16",
            "date": when.isoformat(),
            "due_date": (when + timedelta(days=30)).isoformat(),
            "category_id": renta["id"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _pay(client, headers, payable, account, amount, when=None):
    body = {"amount": amount, "financial_account_id": account["id"]}
    if when:
        body["date"] = when.isoformat()
    response = client.post(f"/api/payables/{payable['id']}/pay", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _patch(client, headers, payable_id, body):
    return client.patch(f"/api/payables/{payable_id}", headers=headers, json=body)


def _trial(client, headers):
    rows = client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]
    return {row["code"]: Decimal(str(row["balance"])) for row in rows}


def _balance(client, headers, account_id) -> Decimal:
    return Decimal(str(client.get(f"/api/accounts/{account_id}", headers=headers).json()["current_balance"]))


def _entries(db, org_id, payable_id):
    return (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == org_id,
            JournalEntry.source_type == "payable",
            JournalEntry.source_id == payable_id,
        )
        .order_by(JournalEntry.created_at, JournalEntry.folio)
        .all()
    )


def _assert_balanced(db, entries):
    for entry in entries:
        lines = db.query(JournalEntryLine).filter(JournalEntryLine.journal_entry_id == entry.id).all()
        assert sum(Decimal(line.debit) for line in lines) == sum(Decimal(line.credit) for line in lines)


def _close_last_month(client, headers):
    response = client.post(
        "/api/periods/close", headers=headers, json={"year": LAST_MONTH.year, "month": LAST_MONTH.month}
    )
    assert response.status_code == 200, response.text


def _gaps(client, headers, day: date):
    response = client.get("/api/accounting/folio-gaps", headers=headers, params={"period": _period(day)})
    assert response.status_code == 200, response.text
    return response.json()["gaps"]


# --- Monto y fecha ----------------------------------------------------------------


def test_cambia_monto_y_fecha_reemite_solo_el_registro(client, db):
    headers, account, renta, vendor = _setup(client)
    org_id = headers["X-Organization-ID"]
    payable = _create(client, headers, renta, vendor, when=THIS_MONTH)
    _pay(client, headers, payable, account, "5800", when=THIS_MONTH)
    original = _entries(db, org_id, payable["id"])
    accrual = next(e for e in original if e.kind == "DIARIO")
    payment = next(e for e in original if e.kind == "EGRESO")

    sin_motivo = _patch(client, headers, payable["id"], {"amount": "13920"})
    assert sin_motivo.status_code == 400
    assert "motivo" in sin_motivo.json()["detail"]

    response = _patch(
        client,
        headers,
        payable["id"],
        {"amount": "13920", "date": LAST_MONTH.isoformat(), "reason": "La factura es de 13,920 y del mes pasado"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(body["amount"]) == Decimal("13920.00")
    assert Decimal(body["subtotal"]) == Decimal("12000.00")
    assert Decimal(body["tax_amount"]) == Decimal("1920.00")
    assert body["date"] == LAST_MONTH.isoformat()
    assert body["status"] == "PARTIAL"
    assert Decimal(body["balance"]) == Decimal("8120.00")

    # El dinero no se mueve: el pago sigue igual.
    assert _balance(client, headers, account["id"]) == Decimal("44200.00")
    trial = _trial(client, headers)
    assert trial["5300"] == Decimal("12000.00")
    assert trial["2100"] == Decimal("8120.00")
    assert trial["1190"] == Decimal("800.00")  # IVA del pago, intacto
    assert trial["1191"] == Decimal("1120.00")  # 1,920 − 800 aún pendiente

    entries = _entries(db, org_id, payable["id"])
    _assert_balanced(db, entries)
    assert len(entries) == 4  # registro, pago, espejo del registro y registro reemitido
    mirror = next(e for e in entries if e.reference == f"{REVERSAL_PREFIX}{accrual.id}")
    assert mirror.date == accrual.date
    assert not any(e.reference == f"{REVERSAL_PREFIX}{payment.id}" for e in entries)
    reissued = next(e for e in entries if e.correction_of_id)
    assert reissued.correction_of_id == accrual.id
    assert reissued.kind == "DIARIO"
    assert reissued.date == LAST_MONTH
    assert reissued.folio.startswith(f"Dr-{_period(LAST_MONTH)}-")
    assert _gaps(client, headers, THIS_MONTH) == 0
    assert _gaps(client, headers, LAST_MONTH) == 0

    movements = db.query(FinancialTransaction).filter(FinancialTransaction.source_id == payable["id"]).all()
    assert len(movements) == 1  # sólo el pago

    logs = db.query(ChangeLog).filter(ChangeLog.organization_id == org_id).all()
    update = next(log for log in logs if log.entity_id == payable["id"] and log.action == "UPDATE")
    assert update.reason.startswith("La factura")
    assert update.changes["amount"] == {"old": "11600.00", "new": "13920.00"}
    assert any(log.entity_type == "journal_entry" and log.action == "REVERSE" for log in logs)


def test_segunda_correccion_revierte_solo_el_registro_vivo(client, db):
    headers, _account, renta, vendor = _setup(client)
    org_id = headers["X-Organization-ID"]
    payable = _create(client, headers, renta, vendor)
    assert _patch(client, headers, payable["id"], {"amount": "5800", "reason": "Primera"}).status_code == 200
    assert _patch(client, headers, payable["id"], {"amount": "2320", "reason": "Segunda"}).status_code == 200
    entries = _entries(db, org_id, payable["id"])
    _assert_balanced(db, entries)
    assert len(entries) == 5  # 3 registros y 2 espejos
    trial = _trial(client, headers)
    assert trial["5300"] == Decimal("2000.00")
    assert trial["1191"] == Decimal("320.00")
    assert trial["2100"] == Decimal("2320.00")


def test_monto_menor_a_lo_pagado_se_rechaza(client):
    headers, account, renta, vendor = _setup(client)
    payable = _create(client, headers, renta, vendor)
    _pay(client, headers, payable, account, "5800")
    response = _patch(client, headers, payable["id"], {"amount": "5000", "reason": "Descuento"})
    assert response.status_code == 400
    assert "menor a lo ya pagado" in response.json()["detail"]
    assert _trial(client, headers)["2100"] == Decimal("5800.00")


def test_monto_igual_a_lo_pagado_la_salda_sin_iva_pendiente(client):
    headers, account, renta, vendor = _setup(client)
    payable = _create(client, headers, renta, vendor)
    _pay(client, headers, payable, account, "5800")
    response = _patch(client, headers, payable["id"], {"amount": "5800", "reason": "Nos hicieron nota de crédito"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PAID"
    assert Decimal(body["balance"]) == Decimal("0.00")
    trial = _trial(client, headers)
    assert trial.get("2100", Decimal("0")) == Decimal("0")
    assert trial.get("1191", Decimal("0")) == Decimal("0")
    assert trial["1190"] == Decimal("800.00")
    assert trial["5300"] == Decimal("5000.00")


def test_cuenta_pagada_que_sube_vuelve_a_parcial(client):
    headers, account, renta, vendor = _setup(client)
    payable = _create(client, headers, renta, vendor)
    _pay(client, headers, payable, account, "11600")
    body = _patch(client, headers, payable["id"], {"amount": "12760", "reason": "Faltó un cargo"}).json()
    assert body["status"] == "PARTIAL"
    assert Decimal(body["balance"]) == Decimal("1160.00")


def test_mes_cerrado_y_fecha_futura_se_rechazan(client):
    headers, _account, renta, vendor = _setup(client)
    previous = _create(client, headers, renta, vendor, when=LAST_MONTH)
    current = _create(client, headers, renta, vendor, when=THIS_MONTH)
    _close_last_month(client, headers)

    origen = _patch(client, headers, previous["id"], {"amount": "5800", "reason": "Ajuste"})
    assert origen.status_code == 400
    destino = _patch(client, headers, current["id"], {"date": LAST_MONTH.isoformat(), "reason": "Ajuste"})
    assert destino.status_code == 400
    futura = _patch(
        client, headers, current["id"], {"date": (TODAY + timedelta(days=3)).isoformat(), "reason": "Ajuste"}
    )
    assert futura.status_code == 400
    assert _trial(client, headers)["2100"] == Decimal("23200.00")


def test_datos_sin_contabilidad_no_piden_motivo_ni_reemiten(client, db):
    headers, _account, renta, vendor = _setup(client)
    org_id = headers["X-Organization-ID"]
    payable = _create(client, headers, renta, vendor)
    other = client.post("/api/vendors", headers=headers, json={"name": "Otro arrendador"}).json()
    response = _patch(
        client,
        headers,
        payable["id"],
        {
            "vendor_id": other["id"],
            "description": "Renta local 2",
            "reference": "F-123",
            "due_date": (TODAY + timedelta(days=10)).isoformat(),
            "notes": "Pagar por transferencia",
            # El mismo monto no es un cambio: no exige motivo.
            "amount": "11600",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["vendor_id"] == other["id"]
    assert body["reference"] == "F-123"
    assert body["description"] == "Renta local 2"
    assert len(_entries(db, org_id, payable["id"])) == 1


def test_validaciones(client):
    headers, _account, renta, vendor = _setup(client)
    payable = _create(client, headers, renta, vendor)
    assert _patch(client, headers, payable["id"], {"vendor_id": "no-existe"}).status_code == 400
    assert _patch(client, headers, payable["id"], {"category_id": renta["id"]}).status_code == 422
    assert _patch(client, headers, payable["id"], {"description": None}).status_code == 400
    client.post(f"/api/payables/{payable['id']}/cancel", headers=headers, json={"reason": "Duplicada"})
    cancelada = _patch(client, headers, payable["id"], {"notes": "x"})
    assert cancelada.status_code == 400


def test_otra_empresa_no_edita(client):
    headers, _account, renta, vendor = _setup(client)
    payable = _create(client, headers, renta, vendor)
    otros, _, _, _ = _setup(client, email="otro@example.com")
    assert _patch(client, otros, payable["id"], {"amount": "1", "reason": "Intruso"}).status_code == 404
    assert (
        client.post(
            f"/api/payables/{payable['id']}/cancel", headers=otros, json={"reason": "Intruso", "reversal_date": "original"}
        ).status_code
        == 404
    )


# --- Cancelar ---------------------------------------------------------------------


def test_cancelar_en_fecha_original_revierte_registro_y_pagos(client, db):
    headers, account, renta, vendor = _setup(client)
    org_id = headers["X-Organization-ID"]
    payable = _create(client, headers, renta, vendor, when=LAST_MONTH)
    _pay(client, headers, payable, account, "5800", when=LAST_MONTH)
    response = client.post(
        f"/api/payables/{payable['id']}/cancel",
        headers=headers,
        json={"reason": "Duplicada", "reversal_date": "original"},
    )
    assert response.status_code == 200, response.text
    mirrors = [e for e in _entries(db, org_id, payable["id"]) if e.reference]
    assert len(mirrors) == 2
    assert all(m.date == LAST_MONTH for m in mirrors)
    reversal = (
        db.query(FinancialTransaction)
        .filter(FinancialTransaction.source_type == "payable_reversal", FinancialTransaction.source_id == payable["id"])
        .one()
    )
    assert reversal.date == LAST_MONTH
    assert _balance(client, headers, account["id"]) == Decimal("50000.00")
    trial = _trial(client, headers)
    assert trial.get("2100", Decimal("0")) == Decimal("0")
    assert trial.get("5300", Decimal("0")) == Decimal("0")


def test_cancelar_en_fecha_original_con_mes_cerrado_se_rechaza(client, db):
    headers, _account, renta, vendor = _setup(client)
    payable = _create(client, headers, renta, vendor, when=LAST_MONTH)
    _close_last_month(client, headers)
    url = f"/api/payables/{payable['id']}/cancel"
    original = client.post(url, headers=headers, json={"reason": "Duplicada", "reversal_date": "original"})
    assert original.status_code == 400
    assert "fecha de hoy" in original.json()["detail"]
    today = client.post(url, headers=headers, json={"reason": "Duplicada"})
    assert today.status_code == 200, today.text
    mirror = next(e for e in _entries(db, headers["X-Organization-ID"], payable["id"]) if e.reference)
    assert mirror.date == TODAY


def test_cancelar_despues_de_corregir_revierte_solo_lo_vivo(client, db):
    headers, _account, renta, vendor = _setup(client)
    org_id = headers["X-Organization-ID"]
    payable = _create(client, headers, renta, vendor)
    assert _patch(client, headers, payable["id"], {"amount": "5800", "reason": "Ajuste"}).status_code == 200
    response = client.post(f"/api/payables/{payable['id']}/cancel", headers=headers, json={"reason": "Ya no va"})
    assert response.status_code == 200, response.text
    entries = _entries(db, org_id, payable["id"])
    _assert_balanced(db, entries)
    assert len(entries) == 4  # registro, espejo, reemitido y su espejo
    trial = _trial(client, headers)
    for code in ("2100", "5300", "1191"):
        assert trial.get(code, Decimal("0")) == Decimal("0")
