"""R2·HU-09.c y .d: plazo de vencimiento en recurrentes y anticipación de "por vencer".

- Una regla con plazo (y proveedor o cliente, sin cuenta) propone una cuenta
  por pagar o por cobrar con su vencimiento: así aparece en vencimientos.
- Cada empresa decide con cuántos días de anticipación ve lo que vence; sin
  decidirlo, "por vencer" sigue siendo la semana.
"""

from __future__ import annotations

from datetime import date, timedelta

from tests.test_inicio_hoy import MONDAY, SUNDAY, TODAY, _company, _member, _payable, _today


def _category(client, headers, kind, name):
    return next(c for c in client.get(f"/api/categories?kind={kind}", headers=headers).json() if c["name"] == name)


def _contact(client, headers, kind, name):
    response = client.post(f"/api/{kind}", headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _rule(client, headers, **overrides):
    payload = {
        "kind": "EXPENSE",
        "description": "Renta sucursal centro",
        "amount": "11600",
        "tax_rate": "0.16",
        "category_id": _category(client, headers, "EXPENSE", "Renta")["id"],
        "day_of_month": 1,
    }
    payload.update(overrides)
    return client.post("/api/recurring", headers=headers, json=payload)


def _generate(client, headers):
    response = client.post("/api/recurring/generate", headers=headers, json={"year": TODAY.year, "month": TODAY.month})
    assert response.status_code == 200, response.text
    return response.json()


def _draft(client, headers):
    items = client.get("/api/proposals?status=PROPOSED", headers=headers).json()["items"]
    assert len(items) == 1
    return items[0]


def _set_lead(client, headers, days):
    return client.patch("/api/organizations/current/reminders", headers=headers, json={"due_soon_days": days})


# --- HU-09.c · Plazo de vencimiento en recurrentes ------------------------------


def test_regla_con_plazo_propone_cuenta_por_pagar_que_aparece_en_vencimientos(client):
    _org, headers = _company(client)
    vendor_id = _contact(client, headers, "vendors", "Inmobiliaria del Centro")
    # El día de la regla cae este mes y el vencimiento, mañana.
    day = min(TODAY.day, 28)
    nominal = date(TODAY.year, TODAY.month, day)
    due_days = (TODAY - nominal).days + 1
    created = _rule(client, headers, vendor_id=vendor_id, day_of_month=day, due_days=due_days)
    assert created.status_code == 201, created.text
    assert created.json()["due_days"] == due_days

    assert _generate(client, headers)["generated"] == 1
    draft = _draft(client, headers)
    assert draft["kind"] == "PAYABLE"
    assert draft["payload"]["vendor_id"] == vendor_id
    assert draft["payload"]["date"] == nominal.isoformat()
    assert draft["payload"]["due_date"] == (TODAY + timedelta(days=1)).isoformat()

    approved = client.post(f"/api/proposals/{draft['id']}/approve", headers=headers)
    assert approved.status_code == 200, approved.text

    # Con anticipación configurada: sin ella, «por vencer» acaba el domingo y,
    # si hoy es domingo, el vencimiento de mañana queda fuera.
    assert _set_lead(client, headers, 3).status_code == 200
    payables = client.get("/api/payables", headers=headers, params={"status": "DUE_SOON"}).json()["items"]
    assert [(p["description"], p["due_date"]) for p in payables] == [
        ("Renta sucursal centro", (TODAY + timedelta(days=1)).isoformat())
    ]
    # Y en Inicio.
    week = _today(client, headers)["week"]
    assert [item["description"] for item in week["items"]] == ["Renta sucursal centro"]


def test_regla_de_ingreso_con_plazo_propone_cuenta_por_cobrar(client):
    _org, headers = _company(client)
    customer_id = _contact(client, headers, "customers", "Aseguradora Norte")
    created = _rule(
        client,
        headers,
        kind="INCOME",
        description="Iguala de laboratorio",
        category_id=_category(client, headers, "INCOME", "Servicios")["id"],
        customer_id=customer_id,
        day_of_month=1,
        due_days=30,
    )
    assert created.status_code == 201, created.text
    _generate(client, headers)
    draft = _draft(client, headers)
    assert draft["kind"] == "RECEIVABLE"
    assert draft["payload"]["customer_id"] == customer_id
    assert draft["payload"]["due_date"] == (date(TODAY.year, TODAY.month, 1) + timedelta(days=30)).isoformat()
    assert "Vence 30 días después" in draft["evidence"]

    approved = client.post(f"/api/proposals/{draft['id']}/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    receivables = client.get("/api/receivables", headers=headers).json()["items"]
    assert receivables[0]["due_date"] == draft["payload"]["due_date"]


def test_regla_sin_plazo_sigue_como_gasto_pendiente(client):
    _org, headers = _company(client)
    vendor_id = _contact(client, headers, "vendors", "Luz del Norte")
    assert _rule(client, headers, vendor_id=vendor_id).status_code == 201
    _generate(client, headers)
    draft = _draft(client, headers)
    assert draft["kind"] == "EXPENSE"
    assert draft["payload"]["status"] == "PENDING"
    assert "due_date" not in draft["payload"]


def test_plazo_exige_contacto_y_no_admite_cuenta(client):
    _org, headers = _company(client)
    account = client.get("/api/accounts", headers=headers).json()[0]
    vendor_id = _contact(client, headers, "vendors", "Papelería Sol")

    sin_proveedor = _rule(client, headers, due_days=15)
    assert sin_proveedor.status_code == 400
    assert "proveedor" in sin_proveedor.json()["detail"]

    con_cuenta = _rule(client, headers, vendor_id=vendor_id, financial_account_id=account["id"], due_days=15)
    assert con_cuenta.status_code == 400
    assert "ya pagado" in con_cuenta.json()["detail"]

    assert _rule(client, headers, due_days=500, vendor_id=vendor_id).status_code == 422

    # Editar: darle plazo a una regla sin proveedor tampoco.
    rule = _rule(client, headers).json()
    assert client.patch(f"/api/recurring/{rule['id']}", headers=headers, json={"due_days": 10}).status_code == 400
    updated = client.patch(f"/api/recurring/{rule['id']}", headers=headers, json={"due_days": 10, "vendor_id": vendor_id})
    assert updated.status_code == 200, updated.text
    assert updated.json()["due_days"] == 10
    # Y quitarle el plazo la regresa a como era.
    cleared = client.patch(f"/api/recurring/{rule['id']}", headers=headers, json={"due_days": None})
    assert cleared.status_code == 200 and cleared.json()["due_days"] is None


# --- HU-09.d · Anticipación configurable ---------------------------------------


def test_anticipacion_se_guarda_y_queda_en_la_bitacora(client):
    _org, headers = _company(client)
    assert client.get("/api/organizations/current/reminders", headers=headers).json() == {"due_soon_days": None}

    assert _set_lead(client, headers, 10).json() == {"due_soon_days": 10}
    assert client.get("/api/organizations/current/reminders", headers=headers).json() == {"due_soon_days": 10}
    # Repetir el mismo valor no ensucia la bitácora.
    _set_lead(client, headers, 10)
    assert _set_lead(client, headers, 0).status_code == 422
    assert _set_lead(client, headers, 61).status_code == 422

    events = client.get("/api/history", headers=headers, params={"entity_type": "reminder_settings"}).json()["items"]
    assert len(events) == 1
    assert events[0]["entity_label"] == "Anticipación de vencimientos"
    change = next(c for c in events[0]["changes"] if c["field"] == "due_soon_days")
    assert (change["old"], change["new"]) == (None, 10)


def test_solo_dueno_o_admin_cambia_la_anticipacion(client):
    _org, headers = _company(client)
    member = _member(client, headers, "auxiliar@example.com", "MEMBER")
    assert client.get("/api/organizations/current/reminders", headers=member).status_code == 200
    assert _set_lead(client, member, 5).status_code == 403


def test_inicio_sin_anticipacion_sigue_siendo_la_semana(client):
    _org, headers = _company(client)
    week = _today(client, headers)["week"]
    assert week["lead_days"] is None
    assert week["start"] == MONDAY.isoformat() and week["end"] == SUNDAY.isoformat()
    assert len(week["days"]) == 7


def test_inicio_con_anticipacion_ve_de_hoy_a_n_dias(client):
    _org, headers = _company(client, initial_cash="100000")
    _payable(client, headers, TODAY - timedelta(days=2), 300, description="Vencida")
    _payable(client, headers, TODAY + timedelta(days=9), 500, description="Dentro")
    _payable(client, headers, TODAY + timedelta(days=12), 700, description="Fuera")
    assert _set_lead(client, headers, 10).status_code == 200

    week = _today(client, headers)["week"]
    assert week["lead_days"] == 10
    assert week["start"] == TODAY.isoformat()
    assert week["end"] == (TODAY + timedelta(days=10)).isoformat()
    assert len(week["days"]) == 11
    assert [(item["description"], item["overdue"]) for item in week["items"]] == [("Vencida", True), ("Dentro", False)]
    # Lo vencido cae el primer día; lo demás, en su día.
    assert week["days"][0]["amount"] == "300.00"
    assert week["days"][9]["amount"] == "500.00"

    # Quien elige una semana ve esa semana, con o sin anticipación.
    picked = _today(client, headers, week_of=MONDAY.isoformat())["week"]
    assert picked["lead_days"] is None and picked["start"] == MONDAY.isoformat() and len(picked["days"]) == 7


def test_filtro_por_vencer_usa_la_anticipacion(client):
    _org, headers = _company(client)
    _payable(client, headers, TODAY - timedelta(days=1), 100, description="Vencida")
    _payable(client, headers, TODAY, 200, description="Hoy")
    _payable(client, headers, TODAY + timedelta(days=20), 300, description="En tres semanas")

    def due_soon():
        items = client.get("/api/payables", headers=headers, params={"status": "DUE_SOON"}).json()["items"]
        return [item["description"] for item in items]

    # Por defecto, de hoy al domingo: lo de dentro de 20 días no entra.
    assert due_soon() == ["Hoy"]
    _set_lead(client, headers, 30)
    assert due_soon() == ["Hoy", "En tres semanas"]

    customer_id = _contact(client, headers, "customers", "Clínica Sur")
    created = client.post(
        "/api/receivables",
        headers=headers,
        json={
            "customer_id": customer_id,
            "description": "Estudios de marzo",
            "amount": "1500",
            "due_date": (TODAY + timedelta(days=25)).isoformat(),
            "category_id": _category(client, headers, "INCOME", "Servicios")["id"],
        },
    )
    assert created.status_code == 201, created.text
    receivables = client.get("/api/receivables", headers=headers, params={"status": "DUE_SOON"}).json()["items"]
    assert [item["description"] for item in receivables] == ["Estudios de marzo"]
    _set_lead(client, headers, None)
    receivables = client.get("/api/receivables", headers=headers, params={"status": "DUE_SOON"}).json()["items"]
    assert receivables == []
