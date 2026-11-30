"""R2·HU-19.a y R2·HU-17.a: editar y eliminar proyectos; editar activos fijos y préstamos.

Un proyecto es una etiqueta: eliminarlo deja sus operaciones sin proyecto,
nunca las borra, y la contabilidad no se entera. Un activo o un préstamo se
corrige en lo descriptivo siempre; en lo financiero sólo antes de depreciar o
pagar, con motivo y con el mes abierto, revirtiendo y reasentando.
"""

from datetime import date, timedelta
from decimal import Decimal

from tests.helpers import auth_headers, register


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="500000"))
    account = client.get("/api/accounts", headers=headers).json()[0]
    return headers, account


def _category(client, headers, kind, name):
    return next(
        c for c in client.get(f"/api/categories?kind={kind}", headers=headers).json() if c["name"] == name
    )


def _trial(client, headers) -> dict[str, Decimal]:
    balance = client.get("/api/accounting/trial-balance", headers=headers).json()
    assert Decimal(str(balance["total_debit"])) == Decimal(str(balance["total_credit"]))
    return {
        row["code"]: Decimal(str(row["debit"])) - Decimal(str(row["credit"])) for row in balance["rows"]
    }


def _cash(client, headers, account_id) -> Decimal:
    accounts = client.get("/api/accounts", headers=headers).json()
    return Decimal(str(next(a for a in accounts if a["id"] == account_id)["current_balance"]))


def _history(client, headers, entity_type, entity_id):
    response = client.get(
        "/api/history", headers=headers, params={"entity_type": entity_type, "entity_id": entity_id}
    )
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _viewer(client, owner):
    client.post(
        "/api/organizations/current/members",
        headers=owner,
        json={"email": "mira@example.com", "name": "Mira", "role": "VIEWER", "password": "supersegura123"},
    )
    return auth_headers(
        client.post("/api/auth/login", json={"email": "mira@example.com", "password": "supersegura123"}).json()
    )


def _closed_month() -> tuple[int, int]:
    end = date.today().replace(day=1) - timedelta(days=1)
    return end.year, end.month


# --- Proyectos ---


def _project(client, headers, **overrides):
    payload = {"name": "ERP Fase 2", "budget": "200000"}
    payload.update(overrides)
    response = client.post("/api/projects", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _tagged_operations(client, headers, account, project_id):
    ventas = _category(client, headers, "INCOME", "Ventas")
    nomina = _category(client, headers, "EXPENSE", "Nómina")
    today = date.today().isoformat()
    income = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": today,
            "description": "Servicio",
            "amount": "50000",
            "category_id": ventas["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
            "project_id": project_id,
        },
    ).json()
    expense = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": today,
            "description": "Costo",
            "amount": "20000",
            "category_id": nomina["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
            "project_id": project_id,
        },
    ).json()
    return income, expense


def test_editing_a_project_changes_its_data_and_logs_it(client):
    headers, _account = _setup(client)
    project = _project(client, headers)

    response = client.patch(
        f"/api/projects/{project['id']}",
        headers=headers,
        json={"name": "ERP Fase 2 (ampliado)", "budget": "250000", "end_date": "2026-12-31"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "ERP Fase 2 (ampliado)"
    assert Decimal(str(body["budget"])) == Decimal("250000")

    events = _history(client, headers, "project", project["id"])
    update = next(e for e in events if e["action"] == "UPDATE")
    fields = {change["field"] for change in update["changes"]}
    assert {"name", "budget", "end_date"} <= fields


def test_project_dates_must_be_in_order(client):
    headers, _account = _setup(client)
    project = _project(client, headers, start_date="2026-06-01")
    response = client.patch(
        f"/api/projects/{project['id']}", headers=headers, json={"end_date": "2026-05-01"}
    )
    assert response.status_code == 400


def test_budget_can_be_cleared(client):
    headers, _account = _setup(client)
    project = _project(client, headers)
    response = client.patch(f"/api/projects/{project['id']}", headers=headers, json={"budget": None})
    assert response.status_code == 200
    assert response.json()["budget"] is None


def test_deleting_a_project_unassigns_its_operations_without_deleting_them(client):
    headers, account = _setup(client)
    project = _project(client, headers)
    income, expense = _tagged_operations(client, headers, account, project["id"])
    trial_before = _trial(client, headers)
    cash_before = _cash(client, headers, account["id"])

    usage = client.get(f"/api/projects/{project['id']}/usage", headers=headers).json()
    assert usage["income"] == 1 and usage["expenses"] == 1 and usage["total"] == 2

    response = client.delete(f"/api/projects/{project['id']}", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["unassigned"]["total"] == 2

    # Las operaciones siguen ahí, sin proyecto.
    income_after = client.get(f"/api/income/{income['id']}", headers=headers).json()
    expense_after = client.get(f"/api/expenses/{expense['id']}", headers=headers).json()
    assert income_after["project_id"] is None and income_after["status"] == "PAID"
    assert expense_after["project_id"] is None and expense_after["status"] == "PAID"

    # La contabilidad y el dinero no se enteran.
    assert _trial(client, headers) == trial_before
    assert _cash(client, headers, account["id"]) == cash_before

    # El proyecto ya no aparece y lo no asignado absorbe sus operaciones.
    listing = client.get("/api/projects", headers=headers).json()
    assert all(row["id"] != project["id"] for row in listing["items"])
    assert Decimal(str(listing["unassigned"]["revenue"])) > 0

    # La bitácora guarda la eliminación con el conteo y el rastro en cada operación.
    events = _history(client, headers, "project", project["id"])
    deleted = next(e for e in events if e["action"] == "DELETE")
    count = next(c for c in deleted["changes"] if c["field"] == "unassigned_operations")
    assert count["new"] == 2
    expense_events = _history(client, headers, "expense", expense["id"])
    assert any(
        e["action"] == "UPDATE" and any(c["field"] == "project_id" for c in e["changes"]) for e in expense_events
    )


def test_a_deleted_project_cannot_be_edited_nor_receive_operations(client):
    headers, account = _setup(client)
    project = _project(client, headers)
    client.delete(f"/api/projects/{project['id']}", headers=headers)

    assert client.patch(f"/api/projects/{project['id']}", headers=headers, json={"name": "X"}).status_code == 404
    assert client.delete(f"/api/projects/{project['id']}", headers=headers).status_code == 404

    nomina = _category(client, headers, "EXPENSE", "Nómina")
    response = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": date.today().isoformat(),
            "description": "Costo",
            "amount": "100",
            "category_id": nomina["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
            "project_id": project["id"],
        },
    )
    assert response.status_code == 400


def test_a_viewer_cannot_edit_or_delete_projects(client):
    owner, _account = _setup(client)
    project = _project(client, owner)
    viewer = _viewer(client, owner)
    assert client.patch(f"/api/projects/{project['id']}", headers=viewer, json={"name": "X"}).status_code == 403
    assert client.delete(f"/api/projects/{project['id']}", headers=viewer).status_code == 403


def test_projects_of_another_company_are_invisible(client):
    headers_a, _ = _setup(client)
    headers_b, _ = _setup(client, email="otro@example.com")
    project = _project(client, headers_a)
    assert client.patch(f"/api/projects/{project['id']}", headers=headers_b, json={"name": "X"}).status_code == 404
    assert client.delete(f"/api/projects/{project['id']}", headers=headers_b).status_code == 404
    assert client.get(f"/api/projects/{project['id']}/usage", headers=headers_b).status_code == 404


# --- Activos fijos ---


def _asset(client, headers, account, **overrides):
    payload = {
        "name": "Laptop del equipo",
        "category": "EQUIPO_COMPUTO",
        "acquisition_date": "2026-01-15",
        "cost": "36000",
        "tax_amount": "5760",
        "useful_life_months": 36,
        "financial_account_id": account["id"],
    }
    payload.update(overrides)
    response = client.post("/api/fixed-assets", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_descriptive_asset_fields_are_always_editable(client):
    headers, account = _setup(client)
    asset = _asset(client, headers, account)
    client.post("/api/fixed-assets/depreciate", headers=headers, json={"year": 2026, "month": 3})
    trial_before = _trial(client, headers)

    response = client.patch(
        f"/api/fixed-assets/{asset['id']}",
        headers=headers,
        json={"name": "Laptop de diseño", "category": "MOBILIARIO", "notes": "Piso 2"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Laptop de diseño"
    assert _trial(client, headers) == trial_before
    events = _history(client, headers, "fixed_asset", asset["id"])
    assert any(e["action"] == "UPDATE" for e in events)


def test_financial_asset_edit_reposts_the_purchase(client):
    headers, account = _setup(client)
    asset = _asset(client, headers, account)
    assert asset["financial_lock"] is None
    cash_before = _cash(client, headers, account["id"])

    # Sin motivo no se corrige lo financiero.
    no_reason = client.patch(f"/api/fixed-assets/{asset['id']}", headers=headers, json={"cost": "40000"})
    assert no_reason.status_code == 400
    assert "motivo" in no_reason.json()["detail"]

    response = client.patch(
        f"/api/fixed-assets/{asset['id']}",
        headers=headers,
        json={"cost": "40000", "tax_amount": "6400", "useful_life_months": 40, "reason": "Factura correcta"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(str(body["cost"])) == Decimal("40000")
    assert Decimal(str(body["monthly_depreciation"])) == Decimal("1000")

    trial = _trial(client, headers)
    assert trial["1400"] == Decimal("40000")
    # Salieron 4,640 más: la diferencia del costo con IVA.
    assert _cash(client, headers, account["id"]) == cash_before - Decimal("4640")

    # Una segunda corrección no vuelve a revertir lo ya revertido.
    again = client.patch(
        f"/api/fixed-assets/{asset['id']}",
        headers=headers,
        json={"cost": "38000", "tax_amount": "6080", "reason": "Descuento"},
    )
    assert again.status_code == 200, again.text
    assert _trial(client, headers)["1400"] == Decimal("38000")
    assert _cash(client, headers, account["id"]) == cash_before - Decimal("2320")

    event = next(e for e in _history(client, headers, "fixed_asset", asset["id"]) if e["action"] == "UPDATE")
    assert event["reason"]


def test_asset_financial_edit_is_blocked_after_depreciation(client):
    headers, account = _setup(client)
    asset = _asset(client, headers, account)
    client.post("/api/fixed-assets/depreciate", headers=headers, json={"year": 2026, "month": 3})

    listed = client.get("/api/fixed-assets", headers=headers).json()["items"][0]
    assert listed["financial_lock"]

    response = client.patch(
        f"/api/fixed-assets/{asset['id']}", headers=headers, json={"cost": "40000", "reason": "x"}
    )
    assert response.status_code == 400
    assert "depreciación" in response.json()["detail"]


def test_asset_financial_edit_is_blocked_in_a_closed_month(client):
    headers, account = _setup(client)
    year, month = _closed_month()
    asset = _asset(client, headers, account, acquisition_date=date(year, month, 10).isoformat())
    assert client.post("/api/periods/close", headers=headers, json={"year": year, "month": month}).status_code == 200
    trial_before = _trial(client, headers)

    response = client.patch(
        f"/api/fixed-assets/{asset['id']}", headers=headers, json={"cost": "40000", "reason": "x"}
    )
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]
    assert _trial(client, headers) == trial_before


def test_a_viewer_cannot_edit_assets_nor_another_company(client):
    owner, account = _setup(client)
    asset = _asset(client, owner, account)
    viewer = _viewer(client, owner)
    assert client.patch(f"/api/fixed-assets/{asset['id']}", headers=viewer, json={"name": "X"}).status_code == 403
    other, _ = _setup(client, email="otro@example.com")
    assert client.patch(f"/api/fixed-assets/{asset['id']}", headers=other, json={"name": "X"}).status_code == 404


# --- Préstamos ---


def _loan(client, headers, account, **overrides):
    payload = {
        "lender": "BBVA",
        "description": "Crédito para capital de trabajo",
        "principal": "120000",
        "annual_rate": "0.24",
        "term_months": 12,
        "start_date": "2026-01-01",
        "financial_account_id": account["id"],
    }
    payload.update(overrides)
    response = client.post("/api/loans", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_financial_loan_edit_reposts_the_receipt(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account)
    cash_before = _cash(client, headers, account["id"])

    response = client.patch(
        f"/api/loans/{loan['id']}",
        headers=headers,
        json={"principal": "100000", "annual_rate": "0.18", "term_months": 24, "reason": "Contrato firmado"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(str(body["principal"])) == Decimal("100000")
    assert Decimal(str(body["outstanding"])) == Decimal("100000")
    assert _trial(client, headers)["2300"] == Decimal("-100000")
    assert _cash(client, headers, account["id"]) == cash_before - Decimal("20000")


def test_descriptive_loan_fields_are_editable_after_payments(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account)
    client.post(
        f"/api/loans/{loan['id']}/pay",
        headers=headers,
        json={"amount": "11347.13", "financial_account_id": account["id"], "date": "2026-02-01"},
    )
    trial_before = _trial(client, headers)

    response = client.patch(
        f"/api/loans/{loan['id']}", headers=headers, json={"lender": "BBVA México", "payment_day": 5}
    )
    assert response.status_code == 200, response.text
    assert _trial(client, headers) == trial_before

    blocked = client.patch(
        f"/api/loans/{loan['id']}", headers=headers, json={"principal": "100000", "reason": "x"}
    )
    assert blocked.status_code == 400
    assert "pagos" in blocked.json()["detail"]
    events = _history(client, headers, "loan", loan["id"])
    assert any(e["action"] == "UPDATE" for e in events)


def test_a_viewer_cannot_edit_loans_nor_another_company(client):
    owner, account = _setup(client)
    loan = _loan(client, owner, account)
    viewer = _viewer(client, owner)
    assert client.patch(f"/api/loans/{loan['id']}", headers=viewer, json={"lender": "X"}).status_code == 403
    other, _ = _setup(client, email="otro@example.com")
    assert client.patch(f"/api/loans/{loan['id']}", headers=other, json={"lender": "X"}).status_code == 404
