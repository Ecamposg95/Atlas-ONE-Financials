"""G6 (L3-1): corregir una cuenta por cobrar y refechar pólizas sin editarlas.

El caso de aceptación es JATCO: una cuenta por cobrar de $23,200.00 asentada
en el mes en curso pasa al último día del mes anterior. La póliza original no
cambia: recibe su espejo con su fecha y la reemisión toma folio del mes destino.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.models.accounting import JournalEntry, JournalEntryLine
from app.models.change_log import ChangeLog
from app.models.fiscal_document import FiscalDocument
from app.services.accounting.rules import REVERSAL_PREFIX
from tests.helpers import auth_headers, register

TODAY = date.today()
THIS_MONTH = TODAY.replace(day=1)
LAST_MONTH_END = THIS_MONTH - timedelta(days=1)
LAST_MONTH = LAST_MONTH_END.replace(day=1)


def _period(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _setup(client, email="dueno@example.com"):
    body = register(client, email=email, initial_cash="50000")
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    ventas = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas"
    )
    customer = client.post("/api/customers", headers=headers, json={"name": "JATCO"}).json()
    return headers, account, ventas, customer


def _create(client, headers, ventas, customer, amount="23200", when=TODAY, rate=None):
    body = {
        "customer_id": customer["id"],
        "description": "Folios del 25 al 30 de noviembre",
        "amount": amount,
        "date": when.isoformat(),
        "due_date": (when + timedelta(days=30)).isoformat(),
        "category_id": ventas["id"],
    }
    if rate is not None:
        body["tax_rate"] = rate
    response = client.post("/api/receivables", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _collect(client, headers, receivable, account, amount, when=None):
    body = {"amount": amount, "financial_account_id": account["id"]}
    if when:
        body["date"] = when.isoformat()
    response = client.post(f"/api/receivables/{receivable['id']}/collect", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _patch(client, headers, receivable_id, body):
    return client.patch(f"/api/receivables/{receivable_id}", headers=headers, json=body)


def _redate(client, headers, entry_id, when, reason="La venta es de noviembre", dry_run=False):
    return client.post(
        f"/api/accounting/journal-entries/{entry_id}/redate",
        headers=headers,
        json={"date": when.isoformat(), "reason": reason, "dry_run": dry_run},
    )


def _trial(client, headers):
    rows = client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]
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
    return response.json()["gaps"]


def _close_last_month(client, headers):
    response = client.post(
        "/api/periods/close", headers=headers, json={"year": LAST_MONTH.year, "month": LAST_MONTH.month}
    )
    assert response.status_code == 200, response.text


def _manual(client, headers, when=TODAY, amount="1500"):
    accounts = client.get("/api/accounting/accounts", headers=headers).json()
    by_code = {account["code"]: account for account in accounts}
    response = client.post(
        "/api/accounting/journal-entries",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Reclasificación de gastos",
            "reference": "AJ-7",
            "lines": [
                {"account_id": by_code["5700"]["id"], "debit": amount, "credit": "0"},
                {"account_id": by_code["5100"]["id"], "debit": "0", "credit": amount},
            ],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


# --- G6a: corregir la cuenta por cobrar -----------------------------------------------


def test_jatco_se_mueve_al_mes_anterior_sin_editar_ni_dejar_huecos(client, db):
    headers, _account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    receivable = _create(client, headers, ventas, customer, when=TODAY)
    original = _entries(db, org_id, "receivable", receivable["id"])[0]
    original_folio, original_date = original.folio, original.date

    sin_motivo = _patch(client, headers, receivable["id"], {"date": LAST_MONTH_END.isoformat()})
    assert sin_motivo.status_code == 400
    assert "motivo" in sin_motivo.json()["detail"]

    response = _patch(
        client, headers, receivable["id"], {"date": LAST_MONTH_END.isoformat(), "reason": "Folios de noviembre"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == LAST_MONTH_END.isoformat()
    assert Decimal(body["amount"]) == Decimal("23200.00")
    assert body["status"] == "OPEN"

    db.expire_all()
    entries = _entries(db, org_id, "receivable", receivable["id"])
    assert len(entries) == 3
    _assert_balanced(db, entries)
    same = next(entry for entry in entries if entry.id == original.id)
    # La original no se tocó.
    assert (same.folio, same.date) == (original_folio, original_date)
    mirror = next(entry for entry in entries if entry.reference == f"{REVERSAL_PREFIX}{original.id}")
    assert mirror.date == original_date
    reissue = next(entry for entry in entries if entry.correction_of_id == original.id)
    assert reissue.date == LAST_MONTH_END
    assert reissue.kind == "DIARIO"
    assert reissue.folio.startswith(f"Dr-{LAST_MONTH_END.year:04d}-{LAST_MONTH_END.month:02d}-")

    trial = _trial(client, headers)
    assert trial["1200"] == Decimal("23200.00")
    assert trial["4100"] == Decimal("23200.00")
    assert _gaps(client, headers, TODAY) == 0
    assert _gaps(client, headers, LAST_MONTH_END) == 0

    # Bitácora: la cuenta con motivo y la póliza revertida.
    logs = db.query(ChangeLog).filter(ChangeLog.organization_id == org_id).all()
    assert any(log.entity_id == receivable["id"] and log.reason == "Folios de noviembre" for log in logs)
    assert any(log.entity_id == original.id and log.action == "REVERSE" for log in logs)


def test_monto_e_iva_se_recalculan_y_la_segunda_correccion_revierte_solo_lo_vivo(client, db):
    headers, _account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    receivable = _create(client, headers, ventas, customer, amount="11600", rate="0.16")

    first = _patch(client, headers, receivable["id"], {"amount": "13920", "reason": "Faltó un folio"})
    assert first.status_code == 200, first.text
    assert Decimal(first.json()["subtotal"]) == Decimal("12000.00")
    assert Decimal(first.json()["tax_amount"]) == Decimal("1920.00")

    second = _patch(client, headers, receivable["id"], {"tax_rate": "0.08", "reason": "Es de frontera"})
    assert second.status_code == 200, second.text
    body = second.json()
    assert Decimal(body["tax_rate"]) == Decimal("0.08")
    assert Decimal(body["tax_amount"]) == Decimal("1031.11")
    assert body["tax_treatment"] == "TAXED"

    db.expire_all()
    entries = _entries(db, org_id, "receivable", receivable["id"])
    assert len(entries) == 5  # original, espejo, reemisión, espejo, reemisión
    _assert_balanced(db, entries)
    trial = _trial(client, headers)
    assert trial["1200"] == Decimal("13920.00")
    assert trial["2191"] == Decimal("1031.11")
    assert trial["4100"] == Decimal("12888.89")


def test_cobros_parciales_se_respetan(client):
    headers, account, ventas, customer = _setup(client)
    receivable = _create(client, headers, ventas, customer, amount="11600", rate="0.16", when=LAST_MONTH_END)
    _collect(client, headers, receivable, account, "5800", when=TODAY)

    menor = _patch(client, headers, receivable["id"], {"amount": "5000", "reason": "Descuento"})
    assert menor.status_code == 400
    assert "cobrado" in menor.json()["detail"]

    tasa = _patch(client, headers, receivable["id"], {"tax_rate": "0.08", "reason": "Frontera"})
    assert tasa.status_code == 400
    assert "cobros" in tasa.json()["detail"]

    # Mover el registro hasta la fecha del cobro está bien.
    mismo_dia = _patch(client, headers, receivable["id"], {"date": TODAY.isoformat(), "reason": "Otra fecha"})
    assert mismo_dia.status_code == 200, mismo_dia.text

    igual = _patch(client, headers, receivable["id"], {"amount": "5800", "reason": "Solo eran cinco folios"})
    assert igual.status_code == 200, igual.text
    body = igual.json()
    assert body["status"] == "PAID"
    assert Decimal(body["balance"]) == Decimal("0")
    # Saldada: el IVA es el ya cobrado y no queda IVA pendiente.
    assert Decimal(body["tax_amount"]) == Decimal("800.00")
    trial = _trial(client, headers)
    assert trial.get("1200", Decimal("0")) == Decimal("0")
    assert trial.get("2191", Decimal("0")) == Decimal("0")


def test_fecha_posterior_al_primer_cobro_se_rechaza(client):
    headers, account, ventas, customer = _setup(client)
    receivable = _create(client, headers, ventas, customer, when=LAST_MONTH)
    _collect(client, headers, receivable, account, "1000", when=LAST_MONTH)
    response = _patch(
        client, headers, receivable["id"], {"date": LAST_MONTH_END.isoformat(), "reason": "Otra fecha"}
    )
    assert response.status_code == 400
    assert "primer cobro" in response.json()["detail"]


def test_mes_cerrado_y_fecha_futura_se_rechazan(client):
    headers, _account, ventas, customer = _setup(client)
    receivable = _create(client, headers, ventas, customer, when=TODAY)
    futura = _patch(
        client, headers, receivable["id"], {"date": (TODAY + timedelta(days=2)).isoformat(), "reason": "Futura"}
    )
    assert futura.status_code == 400

    _close_last_month(client, headers)
    cerrado = _patch(
        client, headers, receivable["id"], {"date": LAST_MONTH_END.isoformat(), "reason": "Al mes cerrado"}
    )
    assert cerrado.status_code == 400
    assert "cerrado" in cerrado.json()["detail"].lower()


def test_cfdi_timbrado_bloquea_monto_iva_y_cliente(client, db):
    headers, _account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    receivable = _create(client, headers, ventas, customer, amount="11600", rate="0.16")
    now = datetime.now(timezone.utc)
    db.add(
        FiscalDocument(
            organization_id=org_id,
            estado="TIMBRADO",
            origen_tipo="receivable",
            origen_id=receivable["id"],
            receivable_id=receivable["id"],
            emisor_clave=org_id,
            serie="A",
            folio="1",
            fecha_emision=now.replace(tzinfo=None),
            fecha_emision_utc=now,
            subtotal=Decimal("10000"),
            total=Decimal("11600"),
        )
    )
    db.flush()
    other = client.post("/api/customers", headers=headers, json={"name": "Otro"}).json()
    for change in ({"amount": "12000"}, {"tax_rate": "0.08"}, {"customer_id": other["id"]}):
        response = _patch(client, headers, receivable["id"], {**change, "reason": "Corrección"})
        assert response.status_code == 400, response.text
        assert "CFDI timbrado" in response.json()["detail"]
    ok = _patch(client, headers, receivable["id"], {"description": "Concepto corregido", "notes": "ok"})
    assert ok.status_code == 200, ok.text


def test_datos_sin_contabilidad_no_piden_motivo_ni_reemiten(client, db):
    headers, _account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    receivable = _create(client, headers, ventas, customer)
    other = client.post("/api/customers", headers=headers, json={"name": "JATCO México"}).json()
    response = _patch(
        client,
        headers,
        receivable["id"],
        {
            "customer_id": other["id"],
            "description": "58 folios x $400",
            "due_date": (TODAY + timedelta(days=45)).isoformat(),
            "notes": "Pedido 4412",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["customer_id"] == other["id"]
    assert len(_entries(db, org_id, "receivable", receivable["id"])) == 1

    # Los datos de CFDI siguen funcionando igual.
    cfdi = _patch(client, headers, receivable["id"], {"cfdi_payment_method": "PPD"})
    assert cfdi.status_code == 200, cfdi.text


def test_vista_previa_no_guarda_nada(client, db):
    headers, _account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    receivable = _create(client, headers, ventas, customer)
    response = client.post(
        f"/api/receivables/{receivable['id']}/correction-preview",
        headers=headers,
        json={"date": LAST_MONTH_END.isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    roles = [entry["role"] for entry in body["entries"]]
    assert roles == ["REVERSAL", "REISSUE"]
    assert body["entries"][1]["date"] == LAST_MONTH_END.isoformat()
    assert body["operation"]["financial_account_id"] is None
    db.expire_all()
    assert len(_entries(db, org_id, "receivable", receivable["id"])) == 1
    assert client.get(f"/api/receivables/{receivable['id']}", headers=headers).json()["date"] == TODAY.isoformat()


def test_cancelada_no_se_corrige(client):
    headers, _account, ventas, customer = _setup(client)
    receivable = _create(client, headers, ventas, customer)
    client.post(f"/api/receivables/{receivable['id']}/cancel", headers=headers, json={"reason": "Error"})
    response = _patch(client, headers, receivable["id"], {"amount": "100", "reason": "Ya no"})
    assert response.status_code == 400


def test_otra_empresa_no_corrige_ni_refecha(client, db):
    headers, _account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    receivable = _create(client, headers, ventas, customer)
    entry = _entries(db, org_id, "receivable", receivable["id"])[0]
    other = auth_headers(register(client, email="otra@example.com", business="Otra"))
    assert _patch(client, other, receivable["id"], {"amount": "1", "reason": "Ajena"}).status_code == 404
    assert _redate(client, other, entry.id, LAST_MONTH_END).status_code == 404


# --- G6b: refechar una póliza -----------------------------------------------------------


def test_refechar_el_devengo_de_jatco_desde_el_diario(client, db):
    headers, _account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    receivable = _create(client, headers, ventas, customer)
    entry = _entries(db, org_id, "receivable", receivable["id"])[0]

    preview = _redate(client, headers, entry.id, LAST_MONTH_END, dry_run=True)
    assert preview.status_code == 200, preview.text
    assert [item["role"] for item in preview.json()["entries"]] == ["REVERSAL", "REISSUE"]
    db.expire_all()
    assert len(_entries(db, org_id, "receivable", receivable["id"])) == 1

    response = _redate(client, headers, entry.id, LAST_MONTH_END)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == LAST_MONTH_END.isoformat()
    assert body["correction_of_id"] == entry.id
    assert client.get(f"/api/receivables/{receivable['id']}", headers=headers).json()["date"] == (
        LAST_MONTH_END.isoformat()
    )

    # La original ya está revertida: no se refecha otra vez; tampoco su espejo.
    again = _redate(client, headers, entry.id, LAST_MONTH)
    assert again.status_code == 400
    assert "revertida" in again.json()["detail"]
    db.expire_all()
    mirror = next(
        e for e in _entries(db, org_id, "receivable", receivable["id"]) if e.reference == f"{REVERSAL_PREFIX}{entry.id}"
    )
    assert _redate(client, headers, mirror.id, LAST_MONTH).status_code == 400


def test_refechar_poliza_manual_la_reemite_igual(client, db):
    headers, _account, _ventas, _customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    manual = _manual(client, headers)

    sin_motivo = _redate(client, headers, manual["id"], LAST_MONTH_END, reason="")
    assert sin_motivo.status_code == 422

    response = _redate(client, headers, manual["id"], LAST_MONTH_END)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == LAST_MONTH_END.isoformat()
    assert body["reference"] == "AJ-7"
    assert body["correction_of_id"] == manual["id"]

    def _shape(lines):
        return sorted((line["account_id"], Decimal(line["debit"]), Decimal(line["credit"])) for line in lines)

    assert _shape(body["lines"]) == _shape(manual["lines"])
    entries = (
        db.query(JournalEntry).filter(JournalEntry.organization_id == org_id, JournalEntry.source_type == "manual").all()
    )
    assert len(entries) == 3
    _assert_balanced(db, entries)
    assert _gaps(client, headers, TODAY) == 0
    assert _gaps(client, headers, LAST_MONTH_END) == 0
    assert _trial(client, headers).get("5700", Decimal("0")) == Decimal("1500.00")


def test_refechar_rechaza_lo_que_se_corrige_en_otro_lado(client, db):
    headers, account, ventas, customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    # Un cobro: se corrige revirtiéndolo, no refechando su póliza.
    receivable = _create(client, headers, ventas, customer)
    _collect(client, headers, receivable, account, "1000")
    collection = next(e for e in _entries(db, org_id, "receivable", receivable["id"]) if e.kind == "INGRESO")
    response = _redate(client, headers, collection.id, LAST_MONTH_END)
    assert response.status_code == 400
    assert "dinero" in response.json()["detail"]

    # El registro de una cuenta por pagar: Editar en Por pagar.
    renta = next(
        c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json() if c["name"] == "Renta"
    )
    vendor = client.post("/api/vendors", headers=headers, json={"name": "Inmobiliaria"}).json()
    payable = client.post(
        "/api/payables",
        headers=headers,
        json={
            "vendor_id": vendor["id"],
            "description": "Renta",
            "amount": "1000",
            "date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=10)).isoformat(),
            "category_id": renta["id"],
        },
    ).json()
    accrual = _entries(db, org_id, "payable", payable["id"])[0]
    response = _redate(client, headers, accrual.id, LAST_MONTH_END)
    assert response.status_code == 400
    assert "Por pagar" in response.json()["detail"]

    # Misma fecha y fecha futura.
    manual = _manual(client, headers)
    assert _redate(client, headers, manual["id"], TODAY).status_code == 400
    assert _redate(client, headers, manual["id"], TODAY + timedelta(days=3)).status_code == 400


def test_refechar_a_mes_cerrado_se_rechaza_sin_dejar_nada(client, db):
    headers, _account, _ventas, _customer = _setup(client)
    org_id = headers["X-Organization-ID"]
    manual = _manual(client, headers)
    _close_last_month(client, headers)
    response = _redate(client, headers, manual["id"], LAST_MONTH_END)
    assert response.status_code == 400
    db.expire_all()
    count = db.query(JournalEntry).filter(JournalEntry.organization_id == org_id, JournalEntry.source_type == "manual").count()
    assert count == 1


def test_solo_contabilidad_refecha(client, db):
    headers, _account, _ventas, _customer = _setup(client)
    manual = _manual(client, headers)
    invited = client.post(
        "/api/organizations/current/members",
        headers=headers,
        json={"email": "captura@example.com", "name": "Captura", "role": "MEMBER", "password": "supersegura123"},
    )
    assert invited.status_code == 201, invited.text
    login = client.post("/api/auth/login", json={"email": "captura@example.com", "password": "supersegura123"})
    member = auth_headers(login.json())
    assert _redate(client, member, manual["id"], LAST_MONTH_END).status_code == 403
