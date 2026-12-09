"""NetPay al corte (L3-3) y comisiones bancarias (L3-6).

Las ventas con tarjeta anteriores al corte ya están en la apertura del banco:
el cierre deja el procesador en $0 al corte contra 3901, sin tocar las ventas,
y lo posterior al corte sigue por liquidar.
"""

from datetime import date, timedelta
from decimal import Decimal

from tests.helpers import auth_headers, register

TODAY = date.today()
# Corte el primer día del mes pasado: hay días antes y después.
CUTOFF = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)
BEFORE = CUTOFF - timedelta(days=10)
AFTER = CUTOFF + timedelta(days=3)
REASON = "Las ventas de ago-oct ya están en la apertura de BBVA"


def _company(client, email="lafe@example.com"):
    headers = auth_headers(register(client, email=email, business="La Fe"))
    response = client.patch("/api/opening", headers=headers, json={"opening_date": CUTOFF.isoformat()})
    assert response.status_code == 200, response.text
    banco = client.post(
        "/api/accounts", headers=headers, json={"name": "BBVA", "type": "BANK", "opening_balance": "0"}
    ).json()
    netpay = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "NetPay", "type": "PROCESSOR", "fee_rate": "0.03", "settlement_account_id": banco["id"]},
    ).json()
    ventas = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas"
    )
    return headers, banco, netpay, ventas


def _sale(client, headers, ventas, netpay, amount, when):
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Ventas con tarjeta",
            "amount": amount,
            "category_id": ventas["id"],
            "financial_account_id": netpay["id"],
            "status": "PAID",
            "payment_method": "TARJETA_DEBITO",
        },
    )
    assert response.status_code == 201, response.text


def _balances(client, headers):
    report = client.get("/api/accounting/trial-balance", headers=headers).json()
    assert Decimal(str(report["total_debit"])) == Decimal(str(report["total_credit"]))
    return {row["code"]: Decimal(str(row["balance"])) for row in report["rows"]}


def _account(client, headers, account_id):
    return client.get(f"/api/accounts/{account_id}", headers=headers).json()


def _close(client, headers, netpay, reason=REASON):
    return client.post(f"/api/accounts/{netpay['id']}/cutoff-close", headers=headers, json={"reason": reason})


def test_close_leaves_processor_at_zero_at_cutoff_and_keeps_later_sales(client):
    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "1006555.93", BEFORE)
    _sale(client, headers, ventas, netpay, "68863.43", AFTER)
    before = _balances(client, headers)

    preview = client.get(f"/api/accounts/{netpay['id']}/cutoff-close", headers=headers)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["cutoff_date"] == CUTOFF.isoformat()
    assert body["amount"] == "1006555.93"
    assert body["before_cutoff"] == "1006555.93"
    assert body["opening_balance"] == "0.00"
    assert body["after_cutoff"] == "68863.43"
    assert body["can_close"] is True and body["active_close"] is None
    # La vista previa no escribe.
    assert _balances(client, headers) == before

    response = _close(client, headers, netpay)
    assert response.status_code == 201, response.text
    after_close = response.json()
    assert after_close["amount"] == "0.00" and after_close["can_close"] is False
    close = after_close["active_close"]
    assert close["amount"] == "1006555.93" and close["status"] == "ACTIVE"

    # Lo posterior al corte sigue por liquidar.
    assert _account(client, headers, netpay["id"])["current_balance"] == "68863.43"
    after = _balances(client, headers)
    assert after["1110"] == Decimal("68863.43")
    assert after["3901"] - before.get("3901", Decimal("0")) == Decimal("-1006555.93")
    # Las ventas no se tocan.
    assert after["4100"] == before["4100"]

    # La póliza: Dr 3901 / Cr 1110, fechada en el corte, de diario.
    entry = client.get(f"/api/accounting/journal-entries/{close['journal_entry_id']}", headers=headers).json()
    assert entry["date"] == CUTOFF.isoformat()
    assert entry["kind"] == "DIARIO"
    assert entry["source_type"] == "processor_cutoff_close"
    assert entry["folio"].startswith(f"Dr-{CUTOFF:%Y-%m}-")
    accounts = {a["id"]: a["code"] for a in client.get("/api/accounting/accounts", headers=headers).json()}
    lines = {accounts[line["account_id"]]: (line["debit"], line["credit"]) for line in entry["lines"]}
    assert Decimal(lines["3901"][0]) == Decimal("1006555.93")
    assert Decimal(lines["1110"][1]) == Decimal("1006555.93")


def test_close_is_once_per_processor_and_reversible_with_mirror(client):
    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "1000", BEFORE)
    _sale(client, headers, ventas, netpay, "200", AFTER)
    before = _balances(client, headers)

    close = _close(client, headers, netpay).json()["active_close"]
    # Idempotente: un segundo cierre no duplica.
    again = _close(client, headers, netpay)
    assert again.status_code == 400
    assert "ya está cerrado al corte" in again.json()["detail"]
    assert _account(client, headers, netpay["id"])["current_balance"] == "200.00"

    response = client.post(
        f"/api/accounts/{netpay['id']}/cutoff-close/{close['id']}/reverse",
        headers=headers,
        json={"reason": "Lo cerramos por error"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["active_close"] is None
    assert response.json()["amount"] == "1000.00"
    assert _account(client, headers, netpay["id"])["current_balance"] == "1200.00"
    after = _balances(client, headers)
    assert after.get("3901", Decimal("0")) == before.get("3901", Decimal("0"))
    assert after["1110"] == before["1110"]

    # La espejo existe y el original se queda (deshacer es revertir).
    entries = client.get(
        "/api/accounting/journal-entries", headers=headers, params={"limit": 100}
    ).json()["items"]
    closes = [e for e in entries if e["source_type"] == "processor_cutoff_close"]
    assert len(closes) == 2

    # Deshacer dos veces no se puede; cerrar de nuevo sí.
    twice = client.post(
        f"/api/accounts/{netpay['id']}/cutoff-close/{close['id']}/reverse",
        headers=headers,
        json={"reason": "Otra vez"},
    )
    assert twice.status_code == 400
    assert _close(client, headers, netpay).status_code == 201
    assert _account(client, headers, netpay["id"])["current_balance"] == "200.00"


def test_close_does_not_show_as_outflow_and_keeps_cash_flow_consistent(client):
    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "5000", BEFORE)
    flow_before = client.get(
        "/api/reports/cash-flow",
        headers=headers,
        params={"start": CUTOFF.isoformat(), "end": TODAY.isoformat()},
    ).json()
    assert _close(client, headers, netpay).status_code == 201
    flow = client.get(
        "/api/reports/cash-flow",
        headers=headers,
        params={"start": CUTOFF.isoformat(), "end": TODAY.isoformat()},
    ).json()
    # No es dinero que salió en el periodo.
    assert Decimal(str(flow["outflows"])) == Decimal(str(flow_before["outflows"]))
    # Y el punto de partida ya no cuenta dos veces lo que se cerró.
    start_before = Decimal(str(flow_before["opening_cash"])) + Decimal(str(flow_before["opening_in_period"]))
    start_after = Decimal(str(flow["opening_cash"])) + Decimal(str(flow["opening_in_period"]))
    assert start_before - start_after == Decimal("5000")


def test_closed_processor_blocks_opening_adjustment_until_reversed(client):
    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "1000", BEFORE)
    assert _close(client, headers, netpay).status_code == 201
    response = client.post(
        f"/api/accounts/{netpay['id']}/opening-adjustment",
        headers=headers,
        json={"target_opening_balance": "0", "reason": "Ajuste de prueba"},
    )
    assert response.status_code == 400
    assert "cerrado al corte" in response.json()["detail"]


def test_close_validations(client):
    headers, banco, netpay, ventas = _company(client)
    # Sin saldo al corte no hay nada que cerrar.
    _sale(client, headers, ventas, netpay, "300", AFTER)
    response = _close(client, headers, netpay)
    assert response.status_code == 400
    assert "no trae saldo" in response.json()["detail"]
    # Sólo procesadores.
    response = client.get(f"/api/accounts/{banco['id']}/cutoff-close", headers=headers)
    assert response.status_code == 400
    # El motivo es obligatorio.
    _sale(client, headers, ventas, netpay, "300", BEFORE)
    assert _close(client, headers, netpay, reason="").status_code == 422


def test_close_respects_closed_month(client):
    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "1000", BEFORE)
    closed = client.post(
        "/api/periods/close",
        headers=headers,
        json={"year": CUTOFF.year, "month": CUTOFF.month},
    )
    assert closed.status_code in (200, 201), closed.text
    response = _close(client, headers, netpay)
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]
    assert _account(client, headers, netpay["id"])["current_balance"] == "1000.00"


def test_close_is_tenant_isolated(client):
    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "1000", BEFORE)
    other = auth_headers(register(client, email="otra@example.com", business="Otra"))
    assert client.get(f"/api/accounts/{netpay['id']}/cutoff-close", headers=other).status_code == 404
    assert _close(client, other, netpay).status_code == 404
    assert _account(client, headers, netpay["id"])["current_balance"] == "1000.00"


# --- Comisión pactada y comisiones bancarias (NP2, NP3) ---


def test_processor_fee_settings_are_editable(client):
    headers, banco, netpay, ventas = _company(client)
    response = client.patch(
        f"/api/accounts/{netpay['id']}",
        headers=headers,
        json={"fee_rate": "0.0275", "settlement_days": 1, "settlement_account_id": banco["id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["fee_rate"] == "0.0275" and body["settlement_days"] == 1


def test_terminal_fee_goes_to_bank_fees_account(client):
    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "1000", TODAY)
    before = _balances(client, headers)
    response = client.post(
        f"/api/accounts/{netpay['id']}/settlements",
        headers=headers,
        json={"date": TODAY.isoformat(), "gross_amount": "1000", "fee_amount": "30"},
    )
    assert response.status_code == 201, response.text
    after = _balances(client, headers)
    assert after["5910"] - before.get("5910", Decimal("0")) == Decimal("30")
    assert after.get("5700", Decimal("0")) == before.get("5700", Decimal("0"))


def test_bank_fees_category_and_account_are_seeded(client):
    headers, banco, netpay, ventas = _company(client)
    accounts = {a["code"]: a for a in client.get("/api/accounting/accounts", headers=headers).json()}
    assert accounts["5910"]["name"] == "Comisiones bancarias"
    assert accounts["5910"]["type"] == "EXPENSE"
    categories = client.get("/api/categories?kind=EXPENSE", headers=headers).json()
    fees = next(c for c in categories if c["name"] == "Comisiones bancarias")
    assert fees["account_code"] == "5910"


def test_close_is_for_accounting_roles(client):
    from tests.test_liquidaciones import _member_headers

    headers, banco, netpay, ventas = _company(client)
    _sale(client, headers, ventas, netpay, "1000", BEFORE)
    member = _member_headers(client, headers)
    assert client.get(f"/api/accounts/{netpay['id']}/cutoff-close", headers=member).status_code == 403
    assert _close(client, member, netpay).status_code == 403
    accountant = _member_headers(client, headers, email="contadora@example.com", role="ACCOUNTANT")
    assert _close(client, accountant, netpay).status_code == 201
