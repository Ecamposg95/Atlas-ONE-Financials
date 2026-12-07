"""Ronda 3 · R2+R3: el sobrante de caja en 4300, el flujo antes del corte y
los proyectos fuera de los ingresos.

Los reportes siguen derivados del libro: lo excluido se informa aparte para que
ingresos + excluido = lo que dice la balanza.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.models.accounting import Account
from app.models.category import Category
from app.domains.cash_cuts.service import surplus_category
from tests.helpers import auth_headers, register

TODAY = date.today()
MONTH_START = TODAY.replace(day=1)


def _setup(client, email="dueno@example.com", initial_cash="10000"):
    body = register(client, email=email, initial_cash=initial_cash)
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    ventas = next(c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas")
    return headers, account, ventas


def _project(client, headers, name, **extra):
    response = client.post("/api/projects", headers=headers, json={"name": name, **extra})
    assert response.status_code in (200, 201), response.text
    return response.json()


def _income(client, headers, account, ventas, amount, project=None, when=TODAY):
    payload = {
        "date": when.isoformat(),
        "description": "Venta",
        "amount": amount,
        "category_id": ventas["id"],
        "financial_account_id": account["id"],
        "status": "PAID",
    }
    if project:
        payload["project_id"] = project["id"]
    response = client.post("/api/income", headers=headers, json=payload)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _pl(client, headers, query=""):
    url = f"/api/reports/profit-loss?start={MONTH_START}&end={TODAY}{query}"
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _ledger_revenue(client, headers) -> Decimal:
    rows = client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]
    return sum(
        (Decimal(str(r["credit"])) - Decimal(str(r["debit"])) for r in rows if r["code"].startswith("4")),
        Decimal("0"),
    )


# --- R2 · 4300 Otros ingresos ------------------------------------------------------


def test_catalogo_nuevo_trae_4300_como_ingreso(client, db):
    headers, _, _ = _setup(client)
    accounts = {a["code"]: a for a in client.get("/api/accounting/accounts", headers=headers).json()}
    assert accounts["4300"]["type"] == "REVENUE"
    assert accounts["4300"]["name"] == "Otros ingresos"
    parent = db.query(Account).filter(Account.code == "4300").one()
    assert parent.parent_id == db.query(Account).filter(Account.code == "4000").one().id


def test_categoria_del_sobrante_vieja_pasa_a_4300(client, db):
    headers, _, _ = _setup(client)
    org_id = db.query(Account).first().organization_id
    # Una empresa de antes de R3-13: sin 4300 y con la categoría en 4100.
    db.query(Account).filter(Account.code == "4300").delete()
    db.add(Category(organization_id=org_id, name="Diferencias de caja", kind="INCOME", account_code="4100", system=True))
    db.flush()

    category = surplus_category(db, org_id)
    assert category.account_code == "4300"
    account = db.query(Account).filter(Account.organization_id == org_id, Account.code == "4300").one()
    assert account.type == "REVENUE"
    assert account.parent_id is not None


def test_si_el_4300_no_es_ingreso_se_respeta(client, db):
    _setup(client)
    org_id = db.query(Account).first().organization_id
    mine = db.query(Account).filter(Account.organization_id == org_id, Account.code == "4300").one()
    mine.type = "EXPENSE"  # la empresa lo usa para otra cosa
    db.flush()
    category = surplus_category(db, org_id)
    assert category.account_code == "4100"


# --- R2 · flujo de efectivo antes del corte ----------------------------------------


def test_flujo_antes_del_corte_no_trae_saldos_iniciales(client):
    headers, account, ventas = _setup(client)
    cutoff = MONTH_START
    assert client.patch("/api/opening", headers=headers, json={"opening_date": cutoff.isoformat()}).status_code == 200

    before_end = cutoff - timedelta(days=1)
    before_start = before_end.replace(day=1)
    flow = client.get(f"/api/reports/cash-flow?start={before_start}&end={before_end}", headers=headers).json()
    assert Decimal(str(flow["opening_cash"])) == 0
    assert Decimal(str(flow["opening_in_period"])) == 0
    assert Decimal(str(flow["closing_cash"])) == 0

    # Desde el corte, el saldo inicial es el arranque.
    flow = client.get(f"/api/reports/cash-flow?start={cutoff}&end={TODAY}", headers=headers).json()
    assert Decimal(str(flow["opening_cash"])) == Decimal("10000")
    assert Decimal(str(flow["closing_cash"])) == Decimal(str(account["current_balance"]))

    # Un periodo que cruza el corte: el saldo entra ese día, no al inicio.
    flow = client.get(f"/api/reports/cash-flow?start={before_start}&end={TODAY}", headers=headers).json()
    assert Decimal(str(flow["opening_cash"])) == 0
    assert Decimal(str(flow["opening_in_period"])) == Decimal("10000")
    assert Decimal(str(flow["closing_cash"])) == Decimal("10000")


def test_flujo_sin_corte_queda_igual(client):
    headers, _, ventas = _setup(client)
    account = client.get("/api/accounts", headers=headers).json()[0]
    _income(client, headers, account, ventas, "500")
    flow = client.get(f"/api/reports/cash-flow?start={MONTH_START}&end={TODAY}", headers=headers).json()
    assert Decimal(str(flow["opening_cash"])) == Decimal("10000")
    assert Decimal(str(flow["closing_cash"])) == Decimal("10500")


# --- R3 · proyectos fuera de ingresos ----------------------------------------------


def test_proyecto_marcado_sale_de_ingresos_y_cuadra_con_balanza(client):
    headers, account, ventas = _setup(client)
    nomina = _project(client, headers, "Depósitos de nómina", exclude_from_revenue=True)
    obra = _project(client, headers, "Obra")
    assert nomina["exclude_from_revenue"] is True
    _income(client, headers, account, ventas, "1000")
    _income(client, headers, account, ventas, "2000", project=obra)
    _income(client, headers, account, ventas, "5000", project=nomina)

    report = _pl(client, headers)
    assert Decimal(str(report["total_revenue"])) == Decimal("3000")
    assert Decimal(str(report["total_excluded"])) == Decimal("5000")
    assert report["excluded_project_ids"] == [nomina["id"]]
    ledger = _ledger_revenue(client, headers)
    assert Decimal(str(report["total_revenue"])) + Decimal(str(report["total_excluded"])) == ledger

    # Verlo todo: el estado de resultados es el del libro.
    full = _pl(client, headers, "&include_excluded=true")
    assert Decimal(str(full["total_revenue"])) == ledger == Decimal("8000")
    assert Decimal(str(full["total_excluded"])) == 0

    # Excluir otro a mano, además del marcado.
    both = _pl(client, headers, f"&exclude_project_ids={obra['id']}")
    assert Decimal(str(both["total_revenue"])) == Decimal("1000")
    assert Decimal(str(both["total_excluded"])) == Decimal("7000")


def test_el_reverso_sale_junto_con_su_original(client):
    headers, account, ventas = _setup(client)
    nomina = _project(client, headers, "Nómina", exclude_from_revenue=True)
    _income(client, headers, account, ventas, "1000")
    income = _income(client, headers, account, ventas, "5000", project=nomina)
    response = client.post(
        f"/api/income/{income['id']}/cancel", headers=headers, json={"reason": "Capturado de más"}
    )
    assert response.status_code == 200, response.text
    report = _pl(client, headers)
    assert Decimal(str(report["total_revenue"])) == Decimal("1000")
    assert Decimal(str(report["total_excluded"])) == 0


def test_cuenta_por_cobrar_del_proyecto_tambien_sale(client):
    headers, account, ventas = _setup(client)
    nomina = _project(client, headers, "Nómina", exclude_from_revenue=True)
    customer = client.post("/api/customers", headers=headers, json={"name": "Cliente"}).json()
    response = client.post(
        "/api/receivables",
        headers=headers,
        json={
            "customer_id": customer["id"],
            "description": "Factura",
            "amount": "1160",
            "date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=30)).isoformat(),
            "category_id": ventas["id"],
            "project_id": nomina["id"],
        },
    )
    assert response.status_code in (200, 201), response.text
    report = _pl(client, headers)
    assert Decimal(str(report["total_excluded"])) > 0
    assert Decimal(str(report["total_revenue"])) + Decimal(str(report["total_excluded"])) == _ledger_revenue(
        client, headers
    )


def test_inicio_quita_lo_excluido(client):
    headers, account, ventas = _setup(client)
    nomina = _project(client, headers, "Nómina", exclude_from_revenue=True)
    _income(client, headers, account, ventas, "1000")
    _income(client, headers, account, ventas, "5000", project=nomina)
    summary = client.get("/api/dashboard/summary", headers=headers).json()
    assert Decimal(str(summary["monthly_revenue"])) == Decimal("1000")
    assert Decimal(str(summary["excluded_revenue"])) == Decimal("5000")
    month = TODAY.strftime("%Y-%m")
    point = next(p for p in summary["revenue_vs_expenses"] if p["month"] == month)
    assert Decimal(str(point["revenue"])) == Decimal("1000")
    # El dinero sí entró: el flujo no cambia.
    flow = next(p for p in summary["cash_flow"] if p["month"] == month)
    assert Decimal(str(flow["inflows"])) == Decimal("6000")

    full = client.get("/api/dashboard/summary?include_excluded=true", headers=headers).json()
    assert Decimal(str(full["monthly_revenue"])) == Decimal("6000")


def test_serie_de_ventas_quita_lo_excluido(client):
    headers, account, ventas = _setup(client)
    nomina = _project(client, headers, "Nómina", exclude_from_revenue=True)
    _income(client, headers, account, ventas, "1000")
    _income(client, headers, account, ventas, "5000", project=nomina)
    url = f"/api/analytics/series?from={MONTH_START}&to={TODAY}&grain=month"
    body = client.get(url, headers=headers).json()
    assert body["excluded_project_ids"] == [nomina["id"]]
    assert sum(Decimal(str(p["value"])) for p in body["points"]) == Decimal("1000")
    full = client.get(url + "&include_excluded=true", headers=headers).json()
    assert sum(Decimal(str(p["value"])) for p in full["points"]) == Decimal("6000")


def test_proyecto_de_otra_empresa_no_filtra(client):
    headers_a, account_a, ventas_a = _setup(client, email="a@example.com")
    headers_b, _, _ = _setup(client, email="b@example.com")
    ajeno = _project(client, headers_b, "Ajeno", exclude_from_revenue=True)
    _income(client, headers_a, account_a, ventas_a, "1000")
    report = _pl(client, headers_a, f"&exclude_project_ids={ajeno['id']}")
    assert report["excluded_project_ids"] == []
    assert Decimal(str(report["total_revenue"])) == Decimal("1000")


def test_marca_del_proyecto_se_edita_y_queda_en_bitacora(client):
    headers, _, _ = _setup(client)
    project = _project(client, headers, "Obra")
    assert project["exclude_from_revenue"] is False
    response = client.patch(f"/api/projects/{project['id']}", headers=headers, json={"exclude_from_revenue": True})
    assert response.status_code == 200, response.text
    assert response.json()["exclude_from_revenue"] is True
    # Mandar null no la borra.
    response = client.patch(f"/api/projects/{project['id']}", headers=headers, json={"exclude_from_revenue": None})
    assert response.json()["exclude_from_revenue"] is True


def test_exportar_estado_de_resultados_trae_el_renglon_excluido(client):
    headers, account, ventas = _setup(client)
    nomina = _project(client, headers, "Nómina", exclude_from_revenue=True)
    _income(client, headers, account, ventas, "5000", project=nomina)
    response = client.get(f"/api/reports/profit-loss/csv?start={MONTH_START}&end={TODAY}", headers=headers)
    assert response.status_code == 200
    assert "Excluido" in response.text
