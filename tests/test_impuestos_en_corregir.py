"""Impuestos al corregir lo pagado (Abraham, 10-dic).

- La vista previa compara antes → después: base, IVA y cada retención.
- Con retenciones, si la base cambia, no se recalculan en silencio: 409 con la
  propuesta hasta que el payload traiga las retenciones o `recalculate_retentions`.
- Un cambio fiscal de un mes anterior pide `confirm_prior_month_tax` y queda en
  el historial; el registro original nunca se sustituye (original + espejo).
"""

from datetime import date, timedelta
from decimal import Decimal

from app.models.accounting import JournalEntry, JournalEntryLine
from app.models.change_log import ChangeLog
from tests.helpers import auth_headers, register

TODAY = date.today()
LAST_MONTH_DAY = TODAY.replace(day=1) - timedelta(days=1)


def _setup(client):
    headers = auth_headers(register(client, email="dueno@example.com", initial_cash="100000"))
    cats = {c["kind"] + ":" + c["name"]: c for c in client.get("/api/categories", headers=headers).json()}
    cash = client.get("/api/accounts", headers=headers).json()[0]
    return headers, cats, cash


def _expense(client, headers, cats, cash, amount="11600", rate="0.16", when=TODAY, **extra):
    response = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Honorarios",
            "amount": amount,
            "tax_rate": rate,
            "category_id": cats["EXPENSE:Renta"]["id"],
            "financial_account_id": cash["id"],
            "status": "PAID",
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _entries(db, expense_id):
    return db.query(JournalEntry).filter(JournalEntry.source_id == expense_id).all()


def _balanced(db, entry) -> bool:
    lines = db.query(JournalEntryLine).filter(JournalEntryLine.journal_entry_id == entry.id).all()
    return sum(Decimal(line.debit) for line in lines) == sum(Decimal(line.credit) for line in lines)


def test_vista_previa_compara_impuestos_antes_y_despues(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, retention_isr_rate="0.10")
    response = client.post(
        f"/api/expenses/{expense['id']}/correction-preview",
        headers=headers,
        json={"amount": "23200", "reason": "Monto mal capturado"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    taxes = body["taxes"]
    assert Decimal(taxes["base"]["before"]) == Decimal("10000")
    assert Decimal(taxes["base"]["after"]) == Decimal("20000")
    assert Decimal(taxes["tax_amount"]["after"]) == Decimal("3200")
    isr = next(item for item in taxes["retentions"] if item["kind"] == "ISR")
    assert Decimal(isr["before"]["amount"]) == Decimal("1000")
    assert Decimal(isr["after"]["amount"]) == Decimal("2000")
    assert Decimal(isr["after"]["rate"]) == Decimal("0.10")
    assert body["tax_review"]["retention_review_required"] is True
    assert body["tax_review"]["prior_month"] is None


def test_sin_cambio_fiscal_no_hay_bloque_de_impuestos(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, retention_isr_rate="0.10")
    response = client.post(
        f"/api/expenses/{expense['id']}/correction-preview",
        headers=headers,
        json={"description": "Honorarios de diciembre", "reason": "Concepto"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["taxes"] is None
    assert response.json()["tax_review"] is None


def test_cambiar_base_con_retenciones_pide_revision(client, db):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, retention_isr_rate="0.10")
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"amount": "23200", "reason": "Monto"}
    )
    assert response.status_code == 409, response.text
    review = response.json()["tax_review"]
    assert review["retention_review_required"] is True
    assert Decimal(review["proposal"]["retention_isr"]) == Decimal("2000.00")
    # Nada se guardó.
    assert Decimal(client.get(f"/api/expenses/{expense['id']}", headers=headers).json()["amount"]) == Decimal("11600")

    ok = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"amount": "23200", "reason": "Monto", "recalculate_retentions": True},
    )
    assert ok.status_code == 200, ok.text
    assert Decimal(ok.json()["retention_isr"]) == Decimal("2000")
    entries = _entries(db, expense["id"])
    assert len(entries) == 3  # original, espejo y reemisión
    assert all(_balanced(db, entry) for entry in entries)


def test_retenciones_explicitas_se_respetan(client, db):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, retention_isr_rate="0.10")
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={
            "amount": "23200",
            "retention_isr_rate": None,
            "retention_isr": "1500",
            "reason": "La factura nueva retiene un importe fijo",
        },
    )
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["retention_isr"]) == Decimal("1500")
    assert response.json()["retention_isr_rate"] is None
    assert all(_balanced(db, entry) for entry in _entries(db, expense["id"]))


def test_cambiar_tasa_con_retenciones_reemite_tras_revision(client, db):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, retention_isr_rate="0.10")
    pending = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"tax_rate": "0.08", "reason": "Frontera"}
    )
    assert pending.status_code == 409
    ok = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"tax_rate": "0.08", "reason": "Frontera", "recalculate_retentions": True},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert Decimal(body["subtotal"]) == Decimal("10740.74")
    assert Decimal(body["retention_isr"]) == Decimal("1074.07")
    assert all(_balanced(db, entry) for entry in _entries(db, expense["id"]))


def test_mes_anterior_pide_confirmacion_y_queda_en_historial(client, db):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, amount="11600", rate="0.16", when=LAST_MONTH_DAY)
    original_ids = {entry.id for entry in _entries(db, expense["id"])}

    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"amount": "17400", "reason": "Monto"}
    )
    assert response.status_code == 409, response.text
    assert "complementaria" in response.json()["detail"]
    assert response.json()["tax_review"]["prior_month"]

    preview = client.post(
        f"/api/expenses/{expense['id']}/correction-preview",
        headers=headers,
        json={"amount": "17400", "reason": "Monto"},
    ).json()
    assert preview["tax_review"]["prior_month"] == response.json()["tax_review"]["prior_month"]

    ok = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"amount": "17400", "reason": "Monto", "confirm_prior_month_tax": True},
    )
    assert ok.status_code == 200, ok.text
    db.expire_all()
    entries = _entries(db, expense["id"])
    # El original sigue ahí con su espejo; la reemisión es otra póliza.
    assert original_ids <= {entry.id for entry in entries}
    assert len(entries) == 3
    log = (
        db.query(ChangeLog)
        .filter(ChangeLog.entity_id == expense["id"], ChangeLog.action == "UPDATE")
        .order_by(ChangeLog.created_at.desc())
        .first()
    )
    assert "IVA $1,600.00 → $2,400.00" in log.reason
    assert "Confirmado que afecta" in log.reason


def test_mes_anterior_iva_reclasificado_tambien_pide_confirmacion(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, amount="11600", rate="0", when=LAST_MONTH_DAY)
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"tax_rate": "0.16", "reason": "Traía IVA"}
    )
    assert response.status_code == 409
    ok = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"tax_rate": "0.16", "reason": "Traía IVA", "confirm_prior_month_tax": True},
    )
    assert ok.status_code == 200, ok.text


def test_mes_anterior_sin_cambio_fiscal_no_pide_nada(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, when=LAST_MONTH_DAY)
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"description": "Honorarios octubre", "reason": "Concepto"},
    )
    assert response.status_code == 200, response.text


def test_sin_retenciones_mes_actual_igual_que_antes(client, db):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash)
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"amount": "23200", "reason": "Monto"}
    )
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["tax_amount"]) == Decimal("3200")


def test_lote_de_mes_anterior_pide_confirmacion(client):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash, amount="11600", rate="0", when=LAST_MONTH_DAY)
    body = {"ids": [expense["id"]], "reason": "Traían IVA", "dry_run": False}
    changes = {"tax_rate": "0.16", "tax_treatment": "TAXED"}
    blocked = client.post("/api/expenses/bulk-update", headers=headers, json={**body, "changes": changes})
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["rejected"] == 1
    assert "complementaria" in blocked.json()["items"][0]["detail"]
    ok = client.post(
        "/api/expenses/bulk-update",
        headers=headers,
        json={**body, "changes": {**changes, "confirm_prior_month_tax": True}},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["updated"] == 1


def test_ingreso_de_mes_anterior_pide_confirmacion(client):
    headers, cats, cash = _setup(client)
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": LAST_MONTH_DAY.isoformat(),
            "description": "Venta",
            "amount": "11600",
            "tax_rate": "0.16",
            "category_id": cats["INCOME:Ventas"]["id"],
            "financial_account_id": cash["id"],
            "status": "PAID",
        },
    )
    assert response.status_code in (200, 201), response.text
    income = response.json()
    blocked = client.patch(
        f"/api/income/{income['id']}", headers=headers, json={"amount": "5800", "reason": "Monto"}
    )
    assert blocked.status_code == 409
    ok = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"amount": "5800", "reason": "Monto", "confirm_prior_month_tax": True},
    )
    assert ok.status_code == 200, ok.text
