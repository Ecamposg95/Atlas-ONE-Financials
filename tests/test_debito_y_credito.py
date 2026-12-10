"""L4-9: débito y crédito se identifican y reportan por separado por unidad,
aunque los dos pasen por el mismo procesador (NetPay)."""

from decimal import Decimal

from tests.helpers import auth_headers, register
from tests.toronja_fixture import UNIT_MORELOS, UNIT_MOVIL, render_html, ticket

DAY = "2026-12-05"


def _setup(client, email="dueno@example.com"):
    body = register(client, email=email, initial_cash="1000")
    headers = auth_headers(body)
    morelos = client.post(
        "/api/business-units", headers=headers, json={"name": "Morelos", "aliases": [UNIT_MORELOS]}
    ).json()
    movil = client.post(
        "/api/business-units", headers=headers, json={"name": "Centro Móvil", "aliases": [UNIT_MOVIL]}
    ).json()
    for unit in (morelos, movil):
        response = client.post(
            "/api/accounts",
            headers=headers,
            json={"name": f"Caja {unit['name']}", "type": "CASH", "business_unit_id": unit["id"]},
        )
        assert response.status_code == 201, response.text
    bank = client.post("/api/accounts", headers=headers, json={"name": "BBVA", "type": "BANK"}).json()
    processor = client.post(
        "/api/accounts", headers=headers, json={"name": "NetPay", "type": "OTHER"}
    ).json()
    response = client.patch(
        "/api/organizations/current/import-settings",
        headers=headers,
        json={"toronja": {"bank_account_id": bank["id"], "processor_account_id": processor["id"]}},
    )
    assert response.status_code == 200, response.text
    ventas = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas"
    )
    return {
        "headers": headers,
        "morelos": morelos,
        "movil": movil,
        "bank": bank,
        "processor": processor,
        "ventas": ventas,
    }


def _import(client, headers, tickets):
    response = client.post(
        "/api/imports",
        headers=headers,
        files={"file": ("ventas.xls", render_html(tickets), "application/vnd.ms-excel")},
        data={"kind": "TORONJA"},
    )
    assert response.status_code == 201, response.text
    confirmed = client.post(f"/api/imports/{response.json()['id']}/confirm", headers=headers)
    assert confirmed.status_code == 200, confirmed.text


def _balance(client, headers, account_id) -> Decimal:
    return Decimal(client.get(f"/api/accounts/{account_id}", headers=headers).json()["current_balance"])


def _report(client, headers, **params):
    query = "&".join(f"{key}={value}" for key, value in {"start": DAY, "end": DAY, **params}.items())
    response = client.get(f"/api/reports/sales-by-method?{query}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _toronja_day(client, ctx):
    _import(
        client,
        ctx["headers"],
        [
            ticket("0512260001", DAY, UNIT_MORELOS, tarjeta_debito="1200"),
            ticket("0512260002", DAY, UNIT_MORELOS, tarjeta_credito="300", tarjeta_debito="100"),
            ticket("0512260003", DAY, UNIT_MORELOS, efectivo="500"),
            ticket("0512260004", DAY, UNIT_MOVIL, tarjeta_credito="250", transferencia="80"),
        ],
    )


def test_toronja_splits_debit_and_credit_into_the_same_processor(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    _toronja_day(client, ctx)

    incomes = client.get("/api/income?limit=100", headers=headers).json()["items"]
    to_processor = [i for i in incomes if i["financial_account_id"] == ctx["processor"]["id"]]
    by_desc = {i["description"]: Decimal(i["amount"]) for i in to_processor}
    assert by_desc == {
        "Ventas Toronja · Morelos · tarjeta de débito · 2 tickets": Decimal("1300.00"),
        "Ventas Toronja · Morelos · tarjeta de crédito · 1 ticket": Decimal("300.00"),
        "Ventas Toronja · Centro Móvil · tarjeta de crédito · 1 ticket": Decimal("250.00"),
    }
    # El saldo del procesador es la suma de las dos tarjetas: no cambia por separarlas.
    assert _balance(client, headers, ctx["processor"]["id"]) == Decimal("1850.00")

    movements = client.get(
        f"/api/transactions?account_id={ctx['processor']['id']}", headers=headers
    ).json()["items"]
    assert sorted(m["payment_method"] for m in movements) == ["TARJETA_CREDITO", "TARJETA_CREDITO", "TARJETA_DEBITO"]


def test_report_by_unit_and_method_matches_incomes(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    _toronja_day(client, ctx)

    report = _report(client, headers)
    units = {unit["name"]: unit for unit in report["units"]}
    assert set(units) == {"Morelos", "Centro Móvil"}
    morelos = units["Morelos"]
    assert Decimal(morelos["debit_card"]) == Decimal("1300.00")
    assert Decimal(morelos["credit_card"]) == Decimal("300.00")
    assert Decimal(morelos["cash"]) == Decimal("500.00")
    assert Decimal(morelos["total"]) == Decimal("2100.00")
    movil = units["Centro Móvil"]
    assert Decimal(movil["credit_card"]) == Decimal("250.00")
    assert Decimal(movil["transfer"]) == Decimal("80.00")
    assert Decimal(movil["debit_card"]) == 0

    # El total cuadra contra los ingresos cobrados del día.
    incomes = client.get("/api/income?limit=100", headers=headers).json()["items"]
    paid = sum(Decimal(i["amount"]) for i in incomes if i["status"] == "PAID" and i["date"] == DAY)
    assert Decimal(report["totals"]["total"]) == paid == Decimal("2430.00")

    # Filtrar por unidad deja sólo esa unidad.
    only = _report(client, headers, business_unit_id=ctx["morelos"]["id"])
    assert [unit["name"] for unit in only["units"]] == ["Morelos"]

    # Y se descarga.
    download = client.get(f"/api/reports/sales-by-method/csv?start={DAY}&end={DAY}", headers=headers)
    assert download.status_code == 200
    assert "Tarjeta de débito" in download.text


def test_manual_capture_keeps_the_method_and_link_is_its_own_column(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    for method, amount in (("TARJETA_DEBITO", "400"), ("TARJETA_CREDITO", "150"), ("PASARELA", "90"), (None, "60")):
        payload = {
            "date": DAY,
            "description": f"Cobro {method}",
            "amount": amount,
            "category_id": ctx["ventas"]["id"],
            "financial_account_id": ctx["processor"]["id"],
            "business_unit_id": ctx["movil"]["id"],
            "status": "PAID",
        }
        if method:
            payload["payment_method"] = method
        response = client.post("/api/income", headers=headers, json=payload)
        assert response.status_code == 201, response.text

    movements = client.get(
        f"/api/transactions?account_id={ctx['processor']['id']}", headers=headers
    ).json()["items"]
    # Sin forma, el cobro se guarda como «OTRO».
    assert {m["payment_method"] for m in movements} == {"TARJETA_DEBITO", "TARJETA_CREDITO", "PASARELA", "OTRO"}

    movil = next(unit for unit in _report(client, headers)["units"] if unit["name"] == "Centro Móvil")
    assert Decimal(movil["debit_card"]) == Decimal("400.00")
    assert Decimal(movil["credit_card"]) == Decimal("150.00")
    assert Decimal(movil["payment_link"]) == Decimal("90.00")
    assert Decimal(movil["other"]) == Decimal("60.00")
    assert _balance(client, headers, ctx["processor"]["id"]) == Decimal("700.00")


def test_report_respects_excluded_projects(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    project = client.post(
        "/api/projects", headers=headers, json={"name": "Depósitos de nómina", "exclude_from_revenue": True}
    )
    assert project.status_code == 201, project.text
    for project_id in (None, project.json()["id"]):
        response = client.post(
            "/api/income",
            headers=headers,
            json={
                "date": DAY,
                "description": "Cobro",
                "amount": "100",
                "category_id": ctx["ventas"]["id"],
                "financial_account_id": ctx["bank"]["id"],
                "payment_method": "TRANSFERENCIA",
                "project_id": project_id,
                "status": "PAID",
            },
        )
        assert response.status_code == 201, response.text
    assert Decimal(_report(client, headers)["totals"]["transfer"]) == Decimal("100.00")
    assert Decimal(_report(client, headers, include_excluded="true")["totals"]["transfer"]) == Decimal("200.00")


def test_report_is_per_tenant(client):
    ctx = _setup(client)
    _toronja_day(client, ctx)
    other = _setup(client, email="otra@example.com")
    report = _report(client, other["headers"])
    assert report["units"] == []
    assert Decimal(report["totals"]["total"]) == 0
    # Una unidad ajena no filtra nada de la otra empresa.
    foreign = _report(client, other["headers"], business_unit_id=ctx["morelos"]["id"])
    assert foreign["units"] == []
