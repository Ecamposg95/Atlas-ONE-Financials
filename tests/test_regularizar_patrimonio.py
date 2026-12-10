"""L4-5 · Regularizar una cuenta de dinero contra patrimonio.

Caso de La Fe (Abraham, 10-dic): la cuenta de control «Diferencias de efectivo
por identificar» quedó en −$271,356.00. Si la contadora determina que es de la
apertura, se regulariza con una póliza contra la cuenta de patrimonio que ella
indique: sin venta, gasto, depósito ni retiro, sin mover meses cerrados, y la
póliza queda en el diario y en el historial.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from tests.helpers import auth_headers, register

TODAY = datetime.now(ZoneInfo("America/Mexico_City")).date()
LAST_MONTH = TODAY.replace(day=1) - timedelta(days=1)
PUENTE = "Diferencias de efectivo por identificar"
REASON = "La contadora determinó que es diferencia de la apertura"


def _company(client, email="lafe@example.com"):
    return auth_headers(register(client, email=email, business="La Fe", initial_cash="1000"))


def _account(client, headers, name, kind, opening="0"):
    response = client.post("/api/accounts", headers=headers, json={"name": name, "type": kind, "opening_balance": opening})
    assert response.status_code == 201, response.text
    return response.json()


def _transfer(client, headers, source, target, amount, when=TODAY):
    response = client.post(
        "/api/transactions/transfer",
        headers=headers,
        json={
            "from_account_id": source["id"],
            "to_account_id": target["id"],
            "amount": amount,
            "date": when.isoformat(),
            "description": "Diferencias por identificar",
        },
    )
    assert response.status_code == 201, response.text


def _setup(client, email="lafe@example.com"):
    """La cuenta puente en −271,356.00 (salió al banco sin haber entrado)."""
    headers = _company(client, email)
    bank = _account(client, headers, "BBVA", "BANK", "90049.13")
    bridge = _account(client, headers, PUENTE, "CASH")
    _transfer(client, headers, bridge, bank, "271356.00")
    return headers, bank, bridge


def _equity(client, headers, code):
    accounts = client.get("/api/accounting/accounts", headers=headers).json()
    return next(a for a in accounts if a["code"] == code)


def _balance(client, headers, account_id):
    return Decimal(str(client.get(f"/api/accounts/{account_id}", headers=headers).json()["current_balance"]))


def _trial(client, headers):
    report = client.get("/api/accounting/trial-balance", headers=headers).json()
    assert Decimal(str(report["total_debit"])) == Decimal(str(report["total_credit"]))
    return {row["code"]: Decimal(str(row["balance"])) for row in report["rows"]}


def _pnl(client, headers):
    report = client.get(
        f"/api/reports/profit-loss?start={TODAY.replace(day=1).isoformat()}&end={TODAY.isoformat()}", headers=headers
    ).json()
    return Decimal(str(report["total_revenue"])), Decimal(str(report["total_expenses"]))


def _regularize(client, headers, account, equity, amount=None, when=TODAY, reason=REASON):
    body = {"equity_account_id": equity["id"], "date": when.isoformat(), "reason": reason}
    if amount is not None:
        body["amount"] = amount
    return client.post(f"/api/accounts/{account['id']}/equity-regularizations", headers=headers, json=body)


def test_preview_explains_the_entry_and_writes_nothing(client):
    headers, _bank, bridge = _setup(client)
    equity = _equity(client, headers, "3200")
    response = client.post(
        f"/api/accounts/{bridge['id']}/equity-regularization/preview",
        headers=headers,
        json={"equity_account_id": equity["id"], "date": TODAY.isoformat()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(body["balance_before"]) == Decimal("-271356.00")
    assert Decimal(body["delta"]) == Decimal("271356.00")
    assert Decimal(body["balance_after"]) == 0
    money, equity_line = body["lines"]
    assert money["code"] == "1100" and Decimal(money["debit"]) == Decimal("271356.00")
    assert equity_line["code"] == "3200" and Decimal(equity_line["credit"]) == Decimal("271356.00")
    assert "sube $271,356.00" in body["explanation"]
    assert _balance(client, headers, bridge["id"]) == Decimal("-271356.00")
    assert client.get(f"/api/accounts/{bridge['id']}/equity-regularizations", headers=headers).json() == []


def test_regularize_negative_balance_to_zero_against_equity(client):
    headers, _bank, bridge = _setup(client)
    equity = _equity(client, headers, "3901")
    before = _trial(client, headers)
    pnl_before = _pnl(client, headers)

    response = _regularize(client, headers, bridge, equity)
    assert response.status_code == 201, response.text
    item = response.json()
    assert Decimal(item["delta"]) == Decimal("271356.00")
    assert item["equity_code"] == "3901" and item["reversed"] is False

    assert _balance(client, headers, bridge["id"]) == 0
    after = _trial(client, headers)
    assert after["1100"] - before["1100"] == Decimal("271356.00")
    assert after["3901"] - before.get("3901", Decimal("0")) == Decimal("271356.00")
    # Ni venta ni gasto.
    assert _pnl(client, headers) == pnl_before

    entry = client.get(f"/api/accounting/journal-entries/{item['journal_entry_id']}", headers=headers).json()
    assert entry["folio"] == item["folio"]
    assert REASON in entry["description"]


def test_positive_balance_goes_down_against_equity(client):
    headers = _company(client)
    sobrante = _account(client, headers, "Sobrantes por identificar", "CASH", "5000")
    equity = _equity(client, headers, "3200")
    before = _trial(client, headers)

    response = _regularize(client, headers, sobrante, equity, amount="1200.50")
    assert response.status_code == 201, response.text
    assert Decimal(response.json()["delta"]) == Decimal("-1200.50")
    assert _balance(client, headers, sobrante["id"]) == Decimal("3799.50")
    after = _trial(client, headers)
    assert before["1100"] - after["1100"] == Decimal("1200.50")
    # 3200 es acreedora: el cargo la baja.
    assert before.get("3200", Decimal("0")) - after["3200"] == Decimal("1200.50")


def test_partial_amount_and_limits(client):
    headers, _bank, bridge = _setup(client)
    equity = _equity(client, headers, "3200")
    too_much = _regularize(client, headers, bridge, equity, amount="300000")
    assert too_much.status_code == 400
    assert "mayor que el saldo" in too_much.json()["detail"]
    partial = _regularize(client, headers, bridge, equity, amount="71356")
    assert partial.status_code == 201, partial.text
    assert _balance(client, headers, bridge["id"]) == Decimal("-200000.00")


def test_not_an_inflow_in_cash_flow_but_its_own_line(client):
    headers, _bank, bridge = _setup(client)
    start = TODAY.replace(day=1).isoformat()
    flow_before = client.get(f"/api/reports/cash-flow?start={start}&end={TODAY.isoformat()}", headers=headers).json()
    assert _regularize(client, headers, bridge, _equity(client, headers, "3200")).status_code == 201
    flow = client.get(f"/api/reports/cash-flow?start={start}&end={TODAY.isoformat()}", headers=headers).json()
    assert Decimal(str(flow["inflows"])) == Decimal(str(flow_before["inflows"]))
    assert Decimal(str(flow["outflows"])) == Decimal(str(flow_before["outflows"]))
    assert Decimal(str(flow["equity_adjustments"])) == Decimal("271356.00")
    assert Decimal(str(flow["closing_cash"])) - Decimal(str(flow_before["closing_cash"])) == Decimal("271356.00")


def test_reverse_mirrors_and_restores_balance(client):
    headers, _bank, bridge = _setup(client)
    item = _regularize(client, headers, bridge, _equity(client, headers, "3200")).json()
    before = _trial(client, headers)

    reversed_ = client.post(
        f"/api/accounts/{bridge['id']}/equity-regularizations/{item['id']}/reverse",
        headers=headers,
        json={"reason": "La contadora se equivocó de cuenta"},
    )
    assert reversed_.status_code == 200, reversed_.text
    assert reversed_.json()["reversed"] is True and reversed_.json()["reversal_folio"]
    assert _balance(client, headers, bridge["id"]) == Decimal("-271356.00")
    after = _trial(client, headers)
    assert before["1100"] - after["1100"] == Decimal("271356.00")

    again = client.post(
        f"/api/accounts/{bridge['id']}/equity-regularizations/{item['id']}/reverse",
        headers=headers,
        json={"reason": "Otra vez por error"},
    )
    assert again.status_code == 400
    # Desde el diario no se revierte suelta: el movimiento quedaría sin espejo.
    journal = client.post(
        f"/api/accounting/journal-entries/{item['journal_entry_id']}/reverse",
        headers=headers,
        json={"date": TODAY.isoformat()},
    )
    assert journal.status_code == 400


def test_closed_month_and_future_and_reason(client):
    headers, _bank, bridge = _setup(client)
    equity = _equity(client, headers, "3200")
    closed = client.post("/api/periods/close", headers=headers, json={"year": LAST_MONTH.year, "month": LAST_MONTH.month})
    assert closed.status_code in (200, 201), closed.text
    blocked = _regularize(client, headers, bridge, equity, when=LAST_MONTH)
    assert blocked.status_code == 400
    assert "cerrad" in blocked.json()["detail"]
    future = _regularize(client, headers, bridge, equity, when=TODAY + timedelta(days=2))
    assert future.status_code == 400
    short = _regularize(client, headers, bridge, equity, reason="corta")
    assert short.status_code == 400
    assert _balance(client, headers, bridge["id"]) == Decimal("-271356.00")


def test_rejects_non_equity_and_zero_balance(client):
    headers, bank, bridge = _setup(client)
    sales = _equity(client, headers, "4100")
    wrong = _regularize(client, headers, bridge, sales)
    assert wrong.status_code == 400
    assert "patrimonio" in wrong.json()["detail"]
    group = _regularize(client, headers, bridge, _equity(client, headers, "3000"))
    assert group.status_code == 400
    empty = _account(client, headers, "Vacía", "CASH")
    zero = _regularize(client, headers, empty, _equity(client, headers, "3200"))
    assert zero.status_code == 400


def test_member_cannot_and_other_tenant_404(client):
    headers, _bank, bridge = _setup(client)
    created = client.post(
        "/api/organizations/current/members",
        headers=headers,
        json={"email": "capturista@example.com", "name": "Capturista", "role": "MEMBER", "password": "supersegura123"},
    )
    assert created.status_code == 201, created.text
    member = auth_headers(client.post("/api/auth/login", json={"email": "capturista@example.com", "password": "supersegura123"}).json())
    equity = _equity(client, headers, "3200")
    assert _regularize(client, member, bridge, equity).status_code == 403

    other = _company(client, email="otra@example.com")
    other_equity = _equity(client, other, "3200")
    assert _regularize(client, other, bridge, other_equity).status_code == 404
    # La cuenta de patrimonio de otra empresa tampoco sirve.
    assert _regularize(client, headers, bridge, other_equity).status_code == 400
