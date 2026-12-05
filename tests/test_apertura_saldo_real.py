"""«Cuadrar con el saldo de hoy»: la apertura al corte que deja la cuenta en su saldo real.

`apertura = saldo real − movimientos del corte a la fecha`, así lo registrado
después del corte no se cuenta dos veces.
"""

from datetime import date, timedelta
from decimal import Decimal

from tests.helpers import auth_headers, register

TODAY = date.today()
# El primer día del mes pasado: hay espacio para movimientos entre el corte y hoy.
CUTOFF = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)


def _company(client, email="lafe@example.com"):
    headers = auth_headers(register(client, email=email, business="La Fe"))
    response = client.patch("/api/opening", headers=headers, json={"opening_date": CUTOFF.isoformat()})
    assert response.status_code == 200, response.text
    return headers


def _account(client, headers, name="Caja central", kind="CASH"):
    response = client.post("/api/accounts", headers=headers, json={"name": name, "type": kind, "opening_balance": "0"})
    assert response.status_code == 201, response.text
    return response.json()


def _category(client, headers, kind):
    body = client.get(f"/api/categories?kind={kind}", headers=headers).json()
    return (body["items"] if isinstance(body, dict) else body)[0]["id"]


def _operation(client, headers, account_id, kind, amount, when):
    path = "/api/income" if kind == "INCOME" else "/api/expenses"
    response = client.post(
        path,
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Venta del día" if kind == "INCOME" else "Compra de insumos",
            "amount": amount,
            "category_id": _category(client, headers, kind),
            "financial_account_id": account_id,
            "status": "PAID",
        },
    )
    assert response.status_code == 201, response.text


def _preview(client, headers, account_id, balance, as_of=TODAY):
    return client.get(
        f"/api/accounts/{account_id}/opening-adjustment/from-balance",
        headers=headers,
        params={"balance": balance, "as_of": as_of.isoformat()},
    )


def _apply(client, headers, account_id, balance, as_of=TODAY, reason="Arqueo de caja de hoy", **extra):
    return client.post(
        f"/api/accounts/{account_id}/opening-adjustment/from-balance",
        headers=headers,
        json={"balance": balance, "as_of": as_of.isoformat(), "reason": reason, **extra},
    )


def _trial(client, headers):
    report = client.get("/api/accounting/trial-balance", headers=headers).json()
    assert Decimal(str(report["total_debit"])) == Decimal(str(report["total_credit"]))
    return {row["code"]: Decimal(str(row["balance"])) for row in report["rows"]}


def _cash_with_movements(client, headers):
    """Caja con apertura de 1,000 al corte, una venta de 5,000 y un gasto de 1,200 después."""
    cash = _account(client, headers)
    adjusted = client.post(
        f"/api/accounts/{cash['id']}/opening-adjustment",
        headers=headers,
        json={"target_opening_balance": "1000", "reason": "Arqueo al corte"},
    )
    assert adjusted.status_code == 200, adjusted.text
    _operation(client, headers, cash["id"], "INCOME", "5000", CUTOFF)
    _operation(client, headers, cash["id"], "EXPENSE", "1200", CUTOFF + timedelta(days=3))
    return cash


def test_squaring_with_todays_balance_leaves_the_real_balance_and_the_ledger_square(client):
    headers = _company(client)
    cash = _cash_with_movements(client, headers)

    preview = _preview(client, headers, cash["id"], "4000")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert Decimal(body["current_opening"]) == Decimal("1000.00")
    assert Decimal(body["net_movements"]) == Decimal("3800.00")
    assert Decimal(body["required_opening"]) == Decimal("200.00")
    assert Decimal(body["difference"]) == Decimal("-800.00")
    assert body["movement_count"] == 2  # el ajuste de apertura no cuenta
    assert body["is_negative"] is False and body["suspects"] == []

    response = _apply(client, headers, cash["id"], "4000", status="CONFIRMED", note="Arqueo 4-dic")
    assert response.status_code == 200, response.text
    account = response.json()
    assert Decimal(account["current_balance"]) == Decimal("4000.00")
    assert Decimal(account["opening_balance"]) == Decimal("200.00")
    assert account["opening_status"] == "CONFIRMED"

    # La caja cuadra con el ledger: 1100 es la suma de las cajas y bancos.
    assert _trial(client, headers)["1100"] == Decimal("4000.00")

    # El ajuste quedó fechado al corte, con el saldo real en su descripción.
    movements = client.get(f"/api/transactions?account_id={cash['id']}", headers=headers).json()["items"]
    adjustments = [m for m in movements if m["source_type"] == "opening_adjustment"]
    assert len(adjustments) == 2
    last = next(m for m in adjustments if m["transaction_type"] == "ADJUSTMENT")
    assert last["date"] == CUTOFF.isoformat() and Decimal(last["amount"]) == Decimal("800.00")
    assert "$4,000.00" in last["description"]

    # Cuadrar otra vez con la misma cifra no mueve nada.
    again = _preview(client, headers, cash["id"], "4000").json()
    assert Decimal(again["difference"]) == 0


def test_movements_after_as_of_are_left_out(client):
    headers = _company(client)
    cash = _cash_with_movements(client, headers)
    _operation(client, headers, cash["id"], "INCOME", "700", TODAY)
    as_of = CUTOFF + timedelta(days=3)  # en el mes pasado: la venta de hoy queda fuera
    body = _preview(client, headers, cash["id"], "4000", as_of=as_of).json()
    assert Decimal(body["net_movements"]) == Decimal("3800.00")
    assert Decimal(body["required_opening"]) == Decimal("200.00")


def test_movements_before_the_cutoff_count_and_are_flagged(client):
    headers = _company(client)
    cash = _cash_with_movements(client, headers)
    _operation(client, headers, cash["id"], "INCOME", "300", CUTOFF - timedelta(days=2))

    body = _preview(client, headers, cash["id"], "4000").json()
    assert Decimal(body["net_movements"]) == Decimal("4100.00")
    assert Decimal(body["required_opening"]) == Decimal("-100.00")  # la venta previa ya cuenta
    assert body["pre_cutoff_count"] == 1
    assert Decimal(body["pre_cutoff_amount"]) == Decimal("300.00")
    assert body["warning"] == "Hay 1 movimiento anterior a la fecha de corte por $300.00; revísalos."

    response = _apply(client, headers, cash["id"], "6000")
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["current_balance"]) == Decimal("6000.00")
    assert Decimal(response.json()["opening_balance"]) == Decimal("1900.00")
    assert _trial(client, headers)["1100"] == Decimal("6000.00")


def test_a_negative_preview_lists_the_biggest_movements(client):
    headers = _company(client)
    cash = _cash_with_movements(client, headers)

    preview = _preview(client, headers, cash["id"], "1000")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert Decimal(body["required_opening"]) == Decimal("-2800.00")
    assert body["is_negative"] is True
    assert "negativa" in body["message"] and "falta capturar" in body["message"]
    assert [Decimal(s["amount"]) for s in body["suspects"]] == [Decimal("5000.00"), Decimal("1200.00")]
    assert [Decimal(s["signed_amount"]) for s in body["suspects"]] == [Decimal("5000.00"), Decimal("-1200.00")]

    response = _apply(client, headers, cash["id"], "1000")
    assert response.status_code == 400
    assert "negativa" in response.json()["detail"]
    account = client.get(f"/api/accounts/{cash['id']}", headers=headers).json()
    assert Decimal(account["current_balance"]) == Decimal("4800.00")


def test_a_card_squares_its_debt(client):
    headers = _company(client)
    card = _account(client, headers, name="AMEX", kind="CREDIT_CARD")
    _operation(client, headers, card["id"], "EXPENSE", "3000", CUTOFF + timedelta(days=1))

    body = _preview(client, headers, card["id"], "5000").json()
    assert body["is_liability"] is True
    assert Decimal(body["net_movements"]) == Decimal("3000.00")  # más deuda
    assert Decimal(body["required_opening"]) == Decimal("2000.00")

    response = _apply(client, headers, card["id"], "5000", reason="Estado de cuenta AMEX")
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["current_balance"]) == Decimal("5000.00")
    assert _trial(client, headers)["2200"] == Decimal("5000.00")


def test_closed_cutoff_month_is_rejected(client):
    headers = _company(client)
    cash = _cash_with_movements(client, headers)
    closed = client.post("/api/periods/close", headers=headers, json={"year": CUTOFF.year, "month": CUTOFF.month})
    assert closed.status_code == 200, closed.text

    response = _apply(client, headers, cash["id"], "4000")
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]
    account = client.get(f"/api/accounts/{cash['id']}", headers=headers).json()
    assert Decimal(account["current_balance"]) == Decimal("4800.00")


def test_as_of_must_be_between_the_cutoff_and_today(client):
    headers = _company(client)
    cash = _account(client, headers)
    future = TODAY + timedelta(days=1)
    for call in (_preview, _apply):
        response = call(client, headers, cash["id"], "100", as_of=future)
        assert response.status_code == 400
        assert "futura" in response.json()["detail"]
    before = CUTOFF - timedelta(days=1)
    for call in (_preview, _apply):
        response = call(client, headers, cash["id"], "100", as_of=before)
        assert response.status_code == 400
        assert "anterior al corte" in response.json()["detail"]


def test_reason_and_balance_are_validated(client):
    headers = _company(client)
    cash = _account(client, headers)
    assert _apply(client, headers, cash["id"], "100", reason="ok").status_code == 422
    assert _apply(client, headers, cash["id"], "-5").status_code == 422
    assert _preview(client, headers, cash["id"], "-5").status_code == 422


def test_another_company_cannot_preview_or_square_my_account(client):
    headers = _company(client)
    cash = _cash_with_movements(client, headers)
    other = _company(client, email="otra@example.com")

    assert _preview(client, other, cash["id"], "4000").status_code == 404
    assert _apply(client, other, cash["id"], "4000").status_code == 404
    account = client.get(f"/api/accounts/{cash['id']}", headers=headers).json()
    assert Decimal(account["current_balance"]) == Decimal("4800.00")


def test_moving_the_cutoff_suggests_squaring_with_todays_balance(client):
    headers = _company(client)
    _cash_with_movements(client, headers)
    response = client.patch("/api/opening", headers=headers, json={"opening_date": TODAY.isoformat()})
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "dos veces" in detail and "Cuadrar con el saldo de hoy" in detail
