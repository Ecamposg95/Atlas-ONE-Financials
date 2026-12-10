"""Punto 2 de La Fe: corregir la sucursal y el contribuyente de lo ya guardado.

Las dos dimensiones viajan en la póliza. En lo pendiente (sin póliza) cambian
directo; en lo pagado o cobrado se revierte la póliza original (el reverso
conserva sus dimensiones) y se reemite con las nuevas. Nada se edita en sitio.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.models.accounting import JournalEntry, JournalEntryLine
from tests.helpers import auth_headers, register

TODAY = date.today()
LAST_MONTH = TODAY.replace(day=1) - timedelta(days=1)


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="50000"))
    cats = {c["kind"] + ":" + c["name"]: c for c in client.get("/api/categories", headers=headers).json()}
    cash = client.get("/api/accounts", headers=headers).json()[0]
    return headers, cats, cash


def _unit(client, headers, name):
    response = client.post("/api/business-units", headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _entity(client, headers, name):
    response = client.post("/api/fiscal-entities", headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _expense(client, headers, cats, cash, status="PAID", when=TODAY, **extra):
    body = {
        "date": when.isoformat(),
        "description": "Reactivos",
        "amount": "1160",
        "tax_rate": "0.16",
        "category_id": cats["EXPENSE:Renta"]["id"],
        "financial_account_id": cash["id"],
        "status": status,
        **extra,
    }
    response = client.post("/api/expenses", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _income(client, headers, cats, cash, status="PAID", **extra):
    body = {
        "date": TODAY.isoformat(),
        "description": "Estudios",
        "amount": "1160",
        "tax_rate": "0.16",
        "category_id": cats["INCOME:Ventas"]["id"],
        "financial_account_id": cash["id"],
        "status": status,
        **extra,
    }
    response = client.post("/api/income", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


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


def _balanced(db, entry) -> bool:
    lines = db.query(JournalEntryLine).filter(JournalEntryLine.journal_entry_id == entry.id).all()
    return sum(Decimal(line.debit) for line in lines) == sum(Decimal(line.credit) for line in lines)


def test_gasto_pendiente_cambia_sucursal_directo(client, db):
    headers, cats, cash = _setup(client)
    morelos = _unit(client, headers, "Morelos")
    liza = _entity(client, headers, "Liza")
    expense = _expense(client, headers, cats, cash, status="PENDING")
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"business_unit_id": morelos["id"], "fiscal_entity_id": liza["id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["business_unit_id"] == morelos["id"]
    assert body["fiscal_entity_id"] == liza["id"]
    assert _entries(db, headers["X-Organization-ID"], "expense", expense["id"]) == []


def test_gasto_pagado_cambia_sucursal_con_reverso_y_reemision(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    centro = _unit(client, headers, "Centro")
    morelos = _unit(client, headers, "Morelos")
    liza = _entity(client, headers, "Liza")
    expense = _expense(client, headers, cats, cash, business_unit_id=centro["id"])
    [original] = _entries(db, org_id, "expense", expense["id"])
    assert original.business_unit_id == centro["id"]

    preview = client.post(
        f"/api/expenses/{expense['id']}/correction-preview",
        headers=headers,
        json={"business_unit_id": morelos["id"], "fiscal_entity_id": liza["id"]},
    )
    assert preview.status_code == 200, preview.text
    assert len(preview.json()["entries"]) == 2
    db.expire_all()
    assert len(_entries(db, org_id, "expense", expense["id"])) == 1

    sin_motivo = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"business_unit_id": morelos["id"]}
    )
    assert sin_motivo.status_code == 400

    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"business_unit_id": morelos["id"], "fiscal_entity_id": liza["id"], "reason": "Era de Morelos"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["business_unit_id"] == morelos["id"]
    db.expire_all()
    entries = _entries(db, org_id, "expense", expense["id"])
    assert len(entries) == 3
    reversal = next(e for e in entries if e.id != original.id and e.correction_of_id is None)
    reissue = next(e for e in entries if e.correction_of_id is not None)
    # El reverso descuenta de Centro; la reemisión suma a Morelos.
    assert reversal.business_unit_id == centro["id"]
    assert reissue.business_unit_id == morelos["id"]
    assert reissue.fiscal_entity_id == liza["id"]
    assert all(_balanced(db, entry) for entry in entries)
    # El dinero no se movió de más: sigue un solo pago neto.
    accounts = client.get("/api/accounts", headers=headers).json()
    assert Decimal(str(next(a for a in accounts if a["id"] == cash["id"])["current_balance"])) == Decimal("48840.00")

    # Reenviar lo mismo no reemite.
    again = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"business_unit_id": morelos["id"], "reason": "Era de Morelos"},
    )
    assert again.status_code == 200
    db.expire_all()
    assert len(_entries(db, org_id, "expense", expense["id"])) == 3


def test_quitar_la_sucursal_de_un_gasto_pagado(client, db):
    headers, cats, cash = _setup(client)
    centro = _unit(client, headers, "Centro")
    expense = _expense(client, headers, cats, cash, business_unit_id=centro["id"])
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"business_unit_id": None, "reason": "No es de ninguna sucursal"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["business_unit_id"] is None


def test_mes_cerrado_bloquea_el_cambio_de_sucursal(client):
    headers, cats, cash = _setup(client)
    morelos = _unit(client, headers, "Morelos")
    paid = _expense(client, headers, cats, cash, when=LAST_MONTH)
    pending = _expense(client, headers, cats, cash, status="PENDING", when=LAST_MONTH)
    closed = client.post(
        "/api/periods/close", headers=headers, json={"year": LAST_MONTH.year, "month": LAST_MONTH.month}
    )
    assert closed.status_code == 200, closed.text
    for expense in (paid, pending):
        response = client.patch(
            f"/api/expenses/{expense['id']}",
            headers=headers,
            json={"business_unit_id": morelos["id"], "reason": "Era de Morelos"},
        )
        assert response.status_code == 400, response.text
        assert "cerrado" in response.json()["detail"]


def test_gasto_cancelado_no_cambia_sucursal(client):
    headers, cats, cash = _setup(client)
    morelos = _unit(client, headers, "Morelos")
    expense = _expense(client, headers, cats, cash, status="PENDING")
    assert client.post(f"/api/expenses/{expense['id']}/cancel", headers=headers, json={"reason": "duplicado"}).status_code == 200
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"business_unit_id": morelos["id"]}
    )
    assert response.status_code == 400


def test_sucursal_de_otra_empresa_no_existe(client, db):
    headers_a, cats, cash = _setup(client)
    headers_b, _, _ = _setup(client, email="otra@example.com")
    ajena = _unit(client, headers_b, "Ajena")
    ajeno = _entity(client, headers_b, "Ajeno")
    expense = _expense(client, headers_a, cats, cash)
    for body in ({"business_unit_id": ajena["id"]}, {"fiscal_entity_id": ajeno["id"]}):
        response = client.patch(
            f"/api/expenses/{expense['id']}", headers=headers_a, json={**body, "reason": "Prueba"}
        )
        assert response.status_code == 404, response.text
    db.expire_all()
    assert len(_entries(db, headers_a["X-Organization-ID"], "expense", expense["id"])) == 1


def test_sucursal_inactiva_no_se_asigna(client):
    headers, cats, cash = _setup(client)
    morelos = _unit(client, headers, "Morelos")
    assert (
        client.patch(f"/api/business-units/{morelos['id']}", headers=headers, json={"active": False}).status_code
        == 200
    )
    expense = _expense(client, headers, cats, cash, status="PENDING")
    response = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"business_unit_id": morelos["id"]}
    )
    assert response.status_code == 400
    assert "inactiva" in response.json()["detail"]


def test_ingreso_cobrado_cambia_sucursal_y_contribuyente(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    morelos = _unit(client, headers, "Morelos")
    liza = _entity(client, headers, "Liza")
    income = _income(client, headers, cats, cash)
    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"business_unit_id": morelos["id"], "fiscal_entity_id": liza["id"], "reason": "Cobró Morelos"},
    )
    assert response.status_code == 200, response.text
    db.expire_all()
    entries = _entries(db, org_id, "income", income["id"])
    assert len(entries) == 3
    reissue = next(e for e in entries if e.correction_of_id is not None)
    assert reissue.business_unit_id == morelos["id"]
    assert reissue.fiscal_entity_id == liza["id"]
    assert all(_balanced(db, entry) for entry in entries)


def test_ingreso_pendiente_cambia_directo(client, db):
    headers, cats, cash = _setup(client)
    liza = _entity(client, headers, "Liza")
    income = _income(client, headers, cats, cash, status="PENDING")
    response = client.patch(f"/api/income/{income['id']}", headers=headers, json={"fiscal_entity_id": liza["id"]})
    assert response.status_code == 200, response.text
    assert response.json()["fiscal_entity_id"] == liza["id"]


def test_ingreso_con_cfdi_timbrado_no_cambia_de_contribuyente(client, monkeypatch):
    headers, cats, cash = _setup(client)
    morelos = _unit(client, headers, "Morelos")
    liza = _entity(client, headers, "Liza")
    income = _income(client, headers, cats, cash)
    monkeypatch.setattr("app.domains.income.service.has_stamped_cfdi", lambda *_args: True)
    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"fiscal_entity_id": liza["id"], "reason": "Lo emitió Liza"},
    )
    assert response.status_code == 400
    assert "CFDI timbrado" in response.json()["detail"]
    # La sucursal no es del CFDI: sí cambia.
    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"business_unit_id": morelos["id"], "reason": "Cobró Morelos"},
    )
    assert response.status_code == 200, response.text
