"""L4-12 · Excluir un ingreso suelto de ventas e ingresos operativos.

Es una etiqueta de reporte, como el proyecto marcado: no borra el movimiento,
no cambia saldos ni pólizas, se puede revertir y queda en el historial.
"""

from datetime import date, timedelta
from decimal import Decimal

from tests.helpers import auth_headers, register

TODAY = date.today()
MONTH_START = TODAY.replace(day=1)
LAST_MONTH = MONTH_START - timedelta(days=1)
PERIOD = {"year": LAST_MONTH.year, "month": LAST_MONTH.month}


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="10000"))
    account = client.get("/api/accounts", headers=headers).json()[0]
    ventas = next(c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas")
    return headers, account, ventas


def _income(client, headers, account, ventas, amount, when=TODAY):
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Venta",
            "amount": amount,
            "category_id": ventas["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _exclude(client, headers, income, exclude=True, reason="Reembolso de un socio"):
    return client.post(
        f"/api/income/{income['id']}/exclude-from-revenue",
        headers=headers,
        json={"exclude": exclude, "reason": reason},
    )


def _pl(client, headers, query=""):
    response = client.get(f"/api/reports/profit-loss?start={MONTH_START}&end={TODAY}{query}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _trial_balance(client, headers):
    return client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]


def _ledger_revenue(client, headers) -> Decimal:
    return sum(
        (
            Decimal(str(r["credit"])) - Decimal(str(r["debit"]))
            for r in _trial_balance(client, headers)
            if r["code"].startswith("4")
        ),
        Decimal("0"),
    )


def _member_headers(client, headers, email, role):
    response = client.post(
        "/api/organizations/current/members",
        headers=headers,
        json={"email": email, "name": "Alguien", "role": role, "password": "supersegura123"},
    )
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "supersegura123"}).json()
    return {"Authorization": f"Bearer {login['access_token']}", "X-Organization-ID": headers["X-Organization-ID"]}


def test_excluir_quita_de_ventas_sin_tocar_saldos_ni_libro(client):
    headers, account, ventas = _setup(client)
    _income(client, headers, account, ventas, "1000")
    puntual = _income(client, headers, account, ventas, "5000")
    balance_before = client.get(f"/api/accounts/{account['id']}", headers=headers).json()["current_balance"]
    trial_before = _trial_balance(client, headers)

    response = _exclude(client, headers, puntual)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["exclude_from_revenue"] is True
    assert body["exclude_reason"] == "Reembolso de un socio"
    assert body["status"] == "PAID"

    report = _pl(client, headers)
    assert Decimal(str(report["total_revenue"])) == Decimal("1000")
    assert Decimal(str(report["total_excluded"])) == Decimal("5000")
    assert report["excluded_incomes_count"] == 1
    assert Decimal(str(report["excluded_incomes_total"])) == Decimal("5000")
    # Ingresos + excluido = la balanza, que no cambia.
    assert Decimal(str(report["total_revenue"])) + Decimal(str(report["total_excluded"])) == _ledger_revenue(
        client, headers
    )
    assert _trial_balance(client, headers) == trial_before
    balance_after = client.get(f"/api/accounts/{account['id']}", headers=headers).json()["current_balance"]
    assert balance_after == balance_before

    # Verlo todo: el estado de resultados del libro.
    full = _pl(client, headers, "&include_excluded=true")
    assert Decimal(str(full["total_revenue"])) == Decimal("6000")
    assert full["excluded_incomes_count"] == 0


def test_inicio_y_serie_de_ventas_quitan_el_ingreso(client):
    headers, account, ventas = _setup(client)
    _income(client, headers, account, ventas, "1000")
    puntual = _income(client, headers, account, ventas, "5000")
    assert _exclude(client, headers, puntual).status_code == 200

    summary = client.get("/api/dashboard/summary", headers=headers).json()
    assert Decimal(str(summary["monthly_revenue"])) == Decimal("1000")
    assert Decimal(str(summary["excluded_revenue"])) == Decimal("5000")
    month = TODAY.strftime("%Y-%m")
    point = next(p for p in summary["revenue_vs_expenses"] if p["month"] == month)
    assert Decimal(str(point["revenue"])) == Decimal("1000")
    # El dinero sí entró.
    flow = next(p for p in summary["cash_flow"] if p["month"] == month)
    assert Decimal(str(flow["inflows"])) == Decimal("6000")

    url = f"/api/analytics/series?from={MONTH_START}&to={TODAY}&grain=month"
    body = client.get(url, headers=headers).json()
    assert sum(Decimal(str(p["value"])) for p in body["points"]) == Decimal("1000")
    full = client.get(url + "&include_excluded=true", headers=headers).json()
    assert sum(Decimal(str(p["value"])) for p in full["points"]) == Decimal("6000")


def test_volver_a_incluir_lo_regresa_y_queda_en_historial(client):
    headers, account, ventas = _setup(client)
    puntual = _income(client, headers, account, ventas, "5000")
    assert _exclude(client, headers, puntual).status_code == 200
    response = _exclude(client, headers, puntual, exclude=False, reason=None)
    assert response.status_code == 200, response.text
    assert response.json()["exclude_from_revenue"] is False
    assert response.json()["exclude_reason"] is None
    assert Decimal(str(_pl(client, headers)["total_revenue"])) == Decimal("5000")

    history = client.get(
        "/api/history", headers=headers, params={"entity_type": "income", "entity_id": puntual["id"]}
    ).json()
    changed = [item for item in history["items"] if item["action"] == "UPDATE"]
    assert len(changed) == 2


def test_motivo_obligatorio_y_cancelado_no_se_marca(client):
    headers, account, ventas = _setup(client)
    puntual = _income(client, headers, account, ventas, "5000")
    response = _exclude(client, headers, puntual, reason="  ")
    assert response.status_code == 400
    assert "motivo" in response.json()["detail"]

    cancel = client.post(f"/api/income/{puntual['id']}/cancel", headers=headers, json={"reason": "Duplicado"})
    assert cancel.status_code == 200, cancel.text
    assert _exclude(client, headers, puntual).status_code == 400


def test_lista_filtra_los_excluidos(client):
    headers, account, ventas = _setup(client)
    _income(client, headers, account, ventas, "1000")
    puntual = _income(client, headers, account, ventas, "5000")
    assert _exclude(client, headers, puntual).status_code == 200
    items = client.get("/api/income?excluded_from_revenue=true", headers=headers).json()["items"]
    assert [item["id"] for item in items] == [puntual["id"]]
    others = client.get("/api/income?excluded_from_revenue=false", headers=headers).json()["items"]
    assert puntual["id"] not in [item["id"] for item in others]


def test_mes_cerrado_no_impide_excluir(client):
    headers, account, ventas = _setup(client)
    puntual = _income(client, headers, account, ventas, "5000", when=LAST_MONTH.replace(day=10))
    assert client.post("/api/periods/close", headers=headers, json=PERIOD).status_code in (200, 201)
    response = _exclude(client, headers, puntual)
    assert response.status_code == 200, response.text


def test_solo_roles_contables_y_empresa_propia(client):
    headers, account, ventas = _setup(client)
    puntual = _income(client, headers, account, ventas, "5000")
    member = _member_headers(client, headers, "cajero@example.com", "MEMBER")
    assert _exclude(client, member, puntual).status_code == 403
    accountant = _member_headers(client, headers, "contadora@example.com", "ACCOUNTANT")
    assert _exclude(client, accountant, puntual).status_code == 200

    other, _, _ = _setup(client, email="otra@example.com")
    assert _exclude(client, other, puntual).status_code == 404


def test_ventas_por_forma_de_cobro_respeta_la_exclusion(client):
    headers, account, ventas = _setup(client)
    _income(client, headers, account, ventas, "1000")
    puntual = _income(client, headers, account, ventas, "5000")
    assert _exclude(client, headers, puntual).status_code == 200

    query = f"start={TODAY.isoformat()}&end={TODAY.isoformat()}"
    report = client.get(f"/api/reports/sales-by-method?{query}", headers=headers).json()
    assert Decimal(report["totals"]["total"]) == Decimal("1000")

    everything = client.get(f"/api/reports/sales-by-method?{query}&include_excluded=true", headers=headers).json()
    assert Decimal(everything["totals"]["total"]) == Decimal("6000")
