"""R3-02 (G5) y R3-03 (G8): Corregir completo e IVA 16 % / 8 % en lo pagado.

- La tasa de IVA de lo pagado o cobrado se corrige con una póliza Dr de
  reclasificación de IVA en la fecha del pago: el dinero no se mueve.
- Con CFDI timbrado (ingreso) no se corrige; con retenciones (gasto) pide revisión.
- La vista previa muestra las pólizas que nacerían y no guarda nada.
- Corregir el monto de un gasto pagado respeta la autorización por monto.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.change_log import ChangeLog
from app.models.fiscal_document import FiscalDocument
from app.models.transaction import FinancialTransaction
from tests.helpers import auth_headers, register

TODAY = date.today()
THIS_MONTH = TODAY.replace(day=1)
LAST_MONTH_DAY = THIS_MONTH - timedelta(days=1)


def _setup(client, email="dueno@example.com"):
    body = register(client, email=email, initial_cash="50000")
    headers = auth_headers(body)
    cats = {c["kind"] + ":" + c["name"]: c for c in client.get("/api/categories", headers=headers).json()}
    cash = client.get("/api/accounts", headers=headers).json()[0]
    return body, headers, cats, cash


def _expense(client, headers, cats, account, amount="11600", rate="0", when=TODAY, **extra):
    payload = {
        "date": when.isoformat(),
        "description": "Papelería",
        "amount": amount,
        "tax_rate": rate,
        "category_id": cats["EXPENSE:Renta"]["id"],
        "financial_account_id": account["id"],
        "status": "PAID",
        **extra,
    }
    response = client.post("/api/expenses", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _income(client, headers, cats, account, amount="10800", rate="0", when=TODAY):
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Venta frontera",
            "amount": amount,
            "tax_rate": rate,
            "category_id": cats["INCOME:Ventas"]["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _balance(client, headers, account_id) -> Decimal:
    accounts = client.get("/api/accounts", headers=headers).json()
    return Decimal(str(next(a for a in accounts if a["id"] == account_id)["current_balance"]))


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


def _lines(db, entry) -> dict[str, tuple[Decimal, Decimal]]:
    rows = (
        db.query(Account.code, JournalEntryLine.debit, JournalEntryLine.credit)
        .join(Account, Account.id == JournalEntryLine.account_id)
        .filter(JournalEntryLine.journal_entry_id == entry.id)
        .all()
    )
    return {code: (Decimal(debit), Decimal(credit)) for code, debit, credit in rows}


def _movements(db, org_id):
    return db.query(FinancialTransaction).filter(FinancialTransaction.organization_id == org_id).count()


# --- IVA de lo pagado: póliza de reclasificación ------------------------------


def test_gasto_pagado_sin_iva_pasa_a_16(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    expense = _expense(client, headers, cats, cash, amount="11600", rate="0")
    balance = _balance(client, headers, cash["id"])
    movements = _movements(db, org)
    before = _trial(client, headers)

    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"tax_rate": "0.16", "tax_treatment": "TAXED", "reason": "La factura sí traía IVA"},
    )
    assert response.status_code == 200, response.text
    fixed = response.json()
    assert Decimal(fixed["amount"]) == Decimal("11600")
    assert Decimal(fixed["subtotal"]) == Decimal("10000")
    assert Decimal(fixed["tax_amount"]) == Decimal("1600")
    assert fixed["tax_treatment"] == "TAXED"

    # El dinero no se mueve: mismo saldo, ningún movimiento nuevo.
    assert _balance(client, headers, cash["id"]) == balance
    assert _movements(db, org) == movements

    entries = _entries(db, org, "expense", expense["id"])
    reclass = entries[-1]
    assert reclass.kind == "DIARIO" and reclass.date == TODAY
    assert reclass.folio.startswith("Dr-")
    lines = _lines(db, reclass)
    assert lines["1190"] == (Decimal("1600"), Decimal("0"))
    after = _trial(client, headers)
    assert after.get("1190", Decimal("0")) - before.get("1190", Decimal("0")) == Decimal("1600")
    renta_code = cats["EXPENSE:Renta"]["account_code"]
    assert before[renta_code] - after[renta_code] == Decimal("1600")


def test_gasto_pagado_de_16_a_8_y_cancelar_deshace_todo(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    expense = _expense(client, headers, cats, cash, amount="10800", rate="0.16")
    before = _trial(client, headers)
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"tax_rate": "0.08", "reason": "Proveedor de frontera"},
    )
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["tax_amount"]) == Decimal("800")
    after = _trial(client, headers)
    # 10,800 al 16 % lleva 1,489.66 de IVA; al 8 %, 800.
    assert before["1190"] - after["1190"] == Decimal("689.66")

    cancel = client.post(
        f"/api/expenses/{expense['id']}/cancel", headers=headers, json={"reason": "Duplicado", "reversal_date": "original"}
    )
    assert cancel.status_code == 200, cancel.text
    final = _trial(client, headers)
    assert final.get("1190", Decimal("0")) == Decimal("0")
    entries = _entries(db, org, "expense", expense["id"])
    assert sum(1 for e in entries if e.reference and e.reference.startswith("reversal:")) == 2


def test_ingreso_cobrado_al_8(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    income = _income(client, headers, cats, cash, amount="10800", rate="0")
    balance = _balance(client, headers, cash["id"])
    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"tax_rate": "0.08", "tax_treatment": "TAXED", "reason": "Venta en zona fronteriza"},
    )
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["tax_amount"]) == Decimal("800")
    assert _balance(client, headers, cash["id"]) == balance
    trial = _trial(client, headers)
    assert trial["2190"] == Decimal("800")
    reclass = _entries(db, org, "income", income["id"])[-1]
    assert reclass.kind == "DIARIO"
    lines = _lines(db, reclass)
    assert sum(d for d, _ in lines.values()) == sum(c for _, c in lines.values()) == Decimal("800")
    assert lines["2190"] == (Decimal("0"), Decimal("800"))


def test_tasa_junto_con_monto_entra_en_la_reemision(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    expense = _expense(client, headers, cats, cash, amount="1000", rate="0")
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"amount": "1160", "tax_rate": "0.16", "reason": "Ticket correcto"},
    )
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["tax_amount"]) == Decimal("160")
    assert _balance(client, headers, cash["id"]) == Decimal("50000") - Decimal("1160")
    entries = _entries(db, org, "expense", expense["id"])
    reissue = entries[-1]
    assert reissue.kind == "EGRESO" and reissue.correction_of_id is not None
    # Ninguna reclasificación aparte: el IVA va en la póliza reemitida.
    assert not any(e.kind == "DIARIO" and not (e.reference or "").startswith("reversal:") for e in entries)
    assert _lines(db, reissue)["1190"] == (Decimal("160"), Decimal("0"))


def test_tasa_no_admitida_se_rechaza(client):
    _, headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash)
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"tax_rate": "0.10", "reason": "Prueba"}
    )
    assert response.status_code == 400
    assert "16 %, 8 % o 0 %" in response.json()["detail"]


def test_gasto_con_retenciones_no_cambia_tasa(client):
    _, headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, amount="11600", rate="0.16", retention_isr_rate="0.10")
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"tax_rate": "0.08", "reason": "Frontera"},
    )
    # Abraham (10-dic): ya no se rechaza, pero tampoco se recalcula en silencio:
    # 409 con la propuesta para revisarla (ver test_impuestos_en_corregir.py).
    assert response.status_code == 409
    assert "retenciones" in response.json()["detail"]
    assert response.json()["tax_review"]["retention_review_required"] is True


def test_ingreso_con_cfdi_timbrado_no_cambia_iva_ni_monto(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    income = _income(client, headers, cats, cash, amount="11600", rate="0.16")
    now = datetime.now(timezone.utc)
    db.add(
        FiscalDocument(
            organization_id=org,
            estado="TIMBRADO",
            origen_tipo="income",
            origen_id=income["id"],
            income_id=income["id"],
            emisor_clave=org,
            serie="A",
            folio="1",
            fecha_emision=now.replace(tzinfo=None),
            fecha_emision_utc=now,
            subtotal=Decimal("10000"),
            total=Decimal("11600"),
        )
    )
    db.flush()
    for change in ({"tax_rate": "0.08"}, {"amount": "12000"}):
        response = client.patch(
            f"/api/income/{income['id']}", headers=headers, json={**change, "reason": "Corrección"}
        )
        assert response.status_code == 400, response.text
        assert "CFDI timbrado" in response.json()["detail"]
    # Lo que no toca la factura sí se corrige.
    ok = client.patch(f"/api/income/{income['id']}", headers=headers, json={"notes": "ok", "reason": "Nota"})
    assert ok.status_code == 200, ok.text


def test_mes_cerrado_no_reclasifica_iva(client):
    _, headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, when=LAST_MONTH_DAY)
    closed = client.post(
        "/api/periods/close", headers=headers, json={"year": LAST_MONTH_DAY.year, "month": LAST_MONTH_DAY.month}
    )
    assert closed.status_code in (200, 201), closed.text
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"tax_rate": "0.16", "reason": "IVA"}
    )
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]


def test_otra_empresa_no_reclasifica(client):
    _, headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash)
    _, other, _, _ = _setup(client, email="otra@example.com")
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=other, json={"tax_rate": "0.16", "reason": "IVA"}
    )
    assert response.status_code == 404
    preview = client.post(
        f"/api/expenses/{expense['id']}/correction-preview", headers=other, json={"tax_rate": "0.16"}
    )
    assert preview.status_code == 404


# --- En lote ------------------------------------------------------------------


def test_lote_cambia_tasa_de_lo_pagado_y_lo_pendiente(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    paid = _expense(client, headers, cats, cash, amount="1160", rate="0")
    pending = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": TODAY.isoformat(),
            "description": "Pendiente",
            "amount": "1160",
            "category_id": cats["EXPENSE:Renta"]["id"],
        },
    ).json()
    with_retention = _expense(client, headers, cats, cash, amount="1160", rate="0.16", retention_isr_rate="0.10")
    payload = {
        "ids": [paid["id"], pending["id"], with_retention["id"]],
        "changes": {"tax_rate": "0.16", "tax_treatment": "TAXED"},
        "reason": "Facturas con IVA",
    }
    preview = client.post("/api/expenses/bulk-update", headers=headers, json={**payload, "dry_run": True}).json()
    assert preview["updated"] == 2 and preview["unchanged"] == 1 and preview["rejected"] == 0
    applied = client.post("/api/expenses/bulk-update", headers=headers, json={**payload, "dry_run": False}).json()
    assert applied["updated"] == 2
    got = client.get(f"/api/expenses/{paid['id']}", headers=headers).json()
    assert Decimal(got["tax_amount"]) == Decimal("160")
    assert _entries(db, org, "expense", paid["id"])[-1].kind == "DIARIO"
    got = client.get(f"/api/expenses/{pending['id']}", headers=headers).json()
    assert Decimal(got["tax_amount"]) == Decimal("160")


def test_lote_con_retenciones_rechaza_solo_ese(client):
    _, headers, cats, cash = _setup(client)
    plain = _expense(client, headers, cats, cash, amount="1160", rate="0.16")
    withheld = _expense(client, headers, cats, cash, amount="1160", rate="0.16", retention_isr_rate="0.10")
    result = client.post(
        "/api/expenses/bulk-update",
        headers=headers,
        json={
            "ids": [plain["id"], withheld["id"]],
            "changes": {"tax_rate": "0.08", "tax_treatment": "TAXED"},
            "reason": "Frontera",
            "dry_run": False,
        },
    ).json()
    assert result["updated"] == 1 and result["rejected"] == 1
    assert "retenciones" in next(i for i in result["items"] if i["outcome"] == "rejected")["detail"]


# --- Vista previa -------------------------------------------------------------


def test_vista_previa_no_guarda_nada(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    expense = _expense(client, headers, cats, cash, amount="15000", rate="0.16")
    entries_before = len(_entries(db, org, "expense", expense["id"]))
    movements = _movements(db, org)
    changes_before = db.query(ChangeLog).filter(ChangeLog.organization_id == org).count()

    response = client.post(
        f"/api/expenses/{expense['id']}/correction-preview",
        headers=headers,
        json={"amount": "14500", "description": "Renta corregida"},
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    roles = [entry["role"] for entry in preview["entries"]]
    assert roles == ["REVERSAL", "REISSUE"]
    for entry in preview["entries"]:
        debit = sum(Decimal(line["debit"]) for line in entry["lines"])
        credit = sum(Decimal(line["credit"]) for line in entry["lines"])
        assert debit == credit
    assert Decimal(preview["operation"]["amount"]) == Decimal("14500")
    assert sorted(m["transaction_type"] for m in preview["movements"]) == ["EXPENSE", "REVERSAL_IN"]
    assert preview["needs_authorization"] is False

    # Nada cambió.
    db.expire_all()
    assert len(_entries(db, org, "expense", expense["id"])) == entries_before
    assert _movements(db, org) == movements
    assert db.query(ChangeLog).filter(ChangeLog.organization_id == org).count() == changes_before
    assert _balance(client, headers, cash["id"]) == Decimal("50000") - Decimal("15000")
    got = client.get(f"/api/expenses/{expense['id']}", headers=headers).json()
    assert Decimal(got["amount"]) == Decimal("15000")

    # El folio que mostró es el que toma al guardar.
    saved = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"amount": "14500", "description": "Renta corregida", "reason": "Monto del ticket"},
    )
    assert saved.status_code == 200, saved.text
    reissue = _entries(db, org, "expense", expense["id"])[-1]
    assert reissue.folio == preview["entries"][-1]["folio"]


def test_vista_previa_de_iva_es_reclasificacion(client):
    _, headers, cats, cash = _setup(client)
    income = _income(client, headers, cats, cash, amount="11600", rate="0")
    response = client.post(
        f"/api/income/{income['id']}/correction-preview",
        headers=headers,
        json={"tax_rate": "0.16", "tax_treatment": "TAXED"},
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert [entry["role"] for entry in preview["entries"]] == ["RECLASSIFICATION"]
    assert preview["movements"] == []


def test_vista_previa_informa_el_error(client):
    _, headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash)
    future = (TODAY + timedelta(days=3)).isoformat()
    response = client.post(
        f"/api/expenses/{expense['id']}/correction-preview", headers=headers, json={"date": future}
    )
    assert response.status_code == 400
    assert "posterior a hoy" in response.json()["detail"]


# --- Autorización por monto ---------------------------------------------------


def _teammate(client, owner_headers, email, role, can_authorize=False):
    invited = client.post(
        "/api/organizations/current/members",
        headers=owner_headers,
        json={"email": email, "name": email.split("@")[0].title(), "role": role, "password": "supersegura123"},
    )
    assert invited.status_code == 201, invited.text
    if can_authorize:
        client.patch(
            f"/api/organizations/current/members/{invited.json()['id']}",
            headers=owner_headers,
            json={"can_authorize": True},
        )
    login = client.post("/api/auth/login", json={"email": email, "password": "supersegura123"}).json()
    return auth_headers(login)


def test_corregir_monto_respeta_el_umbral(client):
    _, owner, cats, cash = _setup(client)
    expense = _expense(client, owner, cats, cash, amount="9000", rate="0")
    response = client.patch(
        "/api/organizations/current/approvals", headers=owner, json={"approval_threshold": "10000"}
    )
    assert response.status_code == 200, response.text
    admin = _teammate(client, owner, "admin@lafe.mx", "ADMIN")

    # Sube por encima del umbral sin facultad: se rechaza y nada cambia.
    preview = client.post(
        f"/api/expenses/{expense['id']}/correction-preview", headers=admin, json={"amount": "12000"}
    ).json()
    assert preview["needs_authorization"] is True
    denied = client.patch(
        f"/api/expenses/{expense['id']}", headers=admin, json={"amount": "12000", "reason": "Ticket real"}
    )
    assert denied.status_code == 403
    assert "autorización" in denied.json()["detail"]
    assert Decimal(client.get(f"/api/expenses/{expense['id']}", headers=owner).json()["amount"]) == Decimal("9000")

    # Debajo del umbral, el administrador corrige directo.
    ok = client.patch(
        f"/api/expenses/{expense['id']}", headers=admin, json={"amount": "8500", "reason": "Descuento"}
    )
    assert ok.status_code == 200, ok.text

    # El dueño autoriza siempre.
    owner_ok = client.patch(
        f"/api/expenses/{expense['id']}", headers=owner, json={"amount": "12000", "reason": "Ticket real"}
    )
    assert owner_ok.status_code == 200, owner_ok.text
    assert _balance(client, owner, cash["id"]) == Decimal("50000") - Decimal("12000")


# --- Póliza: correction_of_id visible ----------------------------------------


def test_poliza_reemitida_expone_correction_of_id(client, db):
    body, headers, cats, cash = _setup(client)
    org = body["organization"]["id"]
    expense = _expense(client, headers, cats, cash, amount="1000")
    client.patch(f"/api/expenses/{expense['id']}", headers=headers, json={"amount": "900", "reason": "Ticket"})
    reissue = _entries(db, org, "expense", expense["id"])[-1]
    response = client.get(f"/api/accounting/journal-entries/{reissue.id}", headers=headers)
    assert response.status_code == 200, response.text
    assert reissue.correction_of_id is not None
    assert response.json()["correction_of_id"] == reissue.correction_of_id
