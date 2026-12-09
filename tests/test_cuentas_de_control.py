"""L3-4 · Cuentas de control: en los libros, fuera del Disponible.

Caso de La Fe (8-dic): la cuenta puente «Diferencias de efectivo por
identificar» quedó en −$271,356.00 y bajaba el Disponible a negativo. Marcada
como cuenta de control, el Disponible deja de bajar por ella, se muestra aparte
y la balanza no cambia.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from tests.helpers import auth_headers, register

TODAY = datetime.now(ZoneInfo("America/Mexico_City")).date()
PUENTE = "Diferencias de efectivo por identificar"


def _company(client):
    body = register(client, email="lafe@example.com", business="La Fe", initial_cash="1000")
    return auth_headers(body)


def _account(client, headers, name, kind, opening="0", **extra):
    response = client.post("/api/accounts", headers=headers, json={"name": name, "type": kind, "opening_balance": opening, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def _setup(client):
    """Banco con 90,049.13 y la cuenta puente en −271,356.00 (sale al banco sin haber entrado)."""
    headers = _company(client)  # «Caja» con 1,000
    bank = _account(client, headers, "BBVA", "BANK", "90049.13")
    bridge = _account(client, headers, PUENTE, "CASH")
    moved = client.post(
        "/api/transactions/transfer",
        headers=headers,
        json={
            "from_account_id": bridge["id"],
            "to_account_id": bank["id"],
            "amount": "271356.00",
            "date": TODAY.isoformat(),
            "description": "Diferencias por identificar",
        },
    )
    assert moved.status_code == 201, moved.text
    return headers, bank, bridge


def _mark_control(client, headers, account_id, control=True):
    response = client.patch(f"/api/accounts/{account_id}", headers=headers, json={"counts_as_available": not control})
    assert response.status_code == 200, response.text
    return response.json()


def _summary(client, headers):
    response = client.get("/api/dashboard/summary", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _money_today(client, headers):
    response = client.get("/api/dashboard/today", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["money"]


def _trial_balance(client, headers):
    response = client.get("/api/accounting/trial-balance", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_cuenta_nueva_cuenta_en_el_disponible_por_omision(client):
    headers = _company(client)
    bank = _account(client, headers, "BBVA", "BANK", "100")
    assert bank["counts_as_available"] is True and bank["available"] is True


def test_sin_marcar_la_puente_hunde_el_disponible(client):
    headers, _bank, bridge = _setup(client)
    assert Decimal(bridge["current_balance"]) == 0  # el alta; el traspaso la deja en negativo
    # 1,000 + 90,049.13 + 271,356.00 − 271,356.00 = 91,049.13: el traspaso no cambia el total.
    assert Decimal(str(_summary(client, headers)["cash"])) == Decimal("91049.13")
    # Lo que pasa en producción: la puente se lleva el dinero que el banco sí tiene.
    accounts = {a["name"]: a for a in client.get("/api/accounts", headers=headers).json()}
    assert Decimal(accounts[PUENTE]["current_balance"]) == Decimal("-271356.00")


def test_marcada_como_control_sale_del_disponible(client):
    headers, bank, bridge = _setup(client)
    before = _trial_balance(client, headers)

    updated = _mark_control(client, headers, bridge["id"])
    assert updated["counts_as_available"] is False and updated["available"] is False

    summary = _summary(client, headers)
    # Caja 1,000 + BBVA 361,405.13: la puente ya no resta.
    assert Decimal(str(summary["cash"])) == Decimal("362405.13")
    assert Decimal(str(summary["control_total"])) == Decimal("-271356.00")

    money = _money_today(client, headers)
    assert money["available"] == "362405.13" and money["total"] == "362405.13"
    assert money["control"] == {
        "total": "-271356.00",
        "accounts": [{"id": bridge["id"], "name": PUENTE, "amount": "-271356.00"}],
    }
    # La cuenta de control no se esconde en ningún renglón del total.
    assert sum(Decimal(row["amount"]) for row in money["rows"]) == Decimal("362405.13")

    # Sigue en los libros: la balanza es la misma.
    assert _trial_balance(client, headers) == before


def test_proyeccion_serie_y_cartera_sin_la_cuenta_de_control(client):
    headers, _bank, bridge = _setup(client)
    _mark_control(client, headers, bridge["id"])

    projection = client.get("/api/reports/cash-projection", headers=headers, params={"days": 30}).json()
    assert Decimal(str(projection["opening_cash"])) == Decimal("362405.13")

    series = client.get("/api/reports/cash-series", headers=headers, params={"days": 30}).json()
    assert Decimal(str(series["points"][-1]["balance"])) == Decimal("362405.13")
    assert all(account.get("id") != bridge["id"] for account in series["accounts"])

    portfolio = client.get("/api/portfolio", headers=headers)
    assert portfolio.status_code == 200, portfolio.text
    assert [Decimal(str(item["cash"])) for item in portfolio.json()["items"]] == [Decimal("362405.13")]


def test_se_puede_desmarcar(client):
    headers, _bank, bridge = _setup(client)
    _mark_control(client, headers, bridge["id"])
    back = _mark_control(client, headers, bridge["id"], control=False)
    assert back["counts_as_available"] is True
    assert Decimal(str(_summary(client, headers)["cash"])) == Decimal("91049.13")
    assert _money_today(client, headers)["control"] is None


def test_alta_como_cuenta_de_control(client):
    headers = _company(client)
    bridge = _account(client, headers, PUENTE, "OTHER", "500", counts_as_available=False)
    assert bridge["counts_as_available"] is False
    assert Decimal(str(_summary(client, headers)["cash"])) == Decimal("1000")


def test_procesador_y_tarjeta_no_son_cuenta_de_control(client):
    headers = _company(client)
    netpay = _account(client, headers, "NetPay", "PROCESSOR", "300", counts_as_available=False)
    card = _account(client, headers, "AMEX", "CREDIT_CARD")
    assert netpay["counts_as_available"] is True
    patched = _mark_control(client, headers, card["id"])
    assert patched["counts_as_available"] is True
    money = _money_today(client, headers)
    assert money["in_transit"] == "300.00" and money["control"] is None


def test_el_asistente_ve_la_marca(client, db):
    from app.agents.tools import _list_accounts

    headers, _bank, bridge = _setup(client)
    _mark_control(client, headers, bridge["id"])
    org_id = client.get("/api/organizations/current", headers=headers).json()["id"]
    rows = {row["name"]: row for row in _list_accounts(db, org_id, None)}
    assert rows[PUENTE]["counts_as_available"] is False
    assert rows["BBVA"]["counts_as_available"] is True


def test_solo_roles_contables_marcan_cuenta_de_control(client):
    from tests.test_liquidaciones import _member_headers

    headers, _bank, bridge = _setup(client)
    member = _member_headers(client, headers)
    denied = client.patch(f"/api/accounts/{bridge['id']}", headers=member, json={"counts_as_available": False})
    assert denied.status_code == 403
    assert "contador" in denied.json()["detail"]
    created = client.post(
        "/api/accounts", headers=member, json={"name": "Otra puente", "type": "CASH", "counts_as_available": False}
    )
    assert created.status_code == 403
    # El mismo PATCH sin tocar la marca sigue abierto al rol de escritura.
    renamed = client.patch(f"/api/accounts/{bridge['id']}", headers=member, json={"name": "Puente", "counts_as_available": True})
    assert renamed.status_code == 200, renamed.text
    accountant = _member_headers(client, headers, email="contadora@example.com", role="ACCOUNTANT")
    assert _mark_control(client, accountant, bridge["id"])["counts_as_available"] is False
