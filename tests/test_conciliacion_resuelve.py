"""La conciliación que resuelve (R3-14): desde un renglón del banco se crea el
traspaso o la liquidación de NetPay que falta, en una sola transacción con la
liga. Deshacer el renglón revierte lo creado con pólizas espejo."""

from datetime import date, timedelta
from decimal import Decimal

from tests.helpers import auth_headers, register
from tests.test_transito import _account, _balances

# Un día del mes anterior: se puede cerrar ese mes en las pruebas.
DAY = date.today().replace(day=1) - timedelta(days=10)


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="10000"))
    caja = client.get("/api/accounts", headers=headers).json()[0]
    banco = client.post(
        "/api/accounts", headers=headers, json={"name": "BBVA", "type": "BANK", "opening_balance": "5000"}
    ).json()
    netpay = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "name": "NetPay",
            "type": "PROCESSOR",
            "fee_rate": "0.035",
            "settlement_days": 2,
            "settlement_account_id": banco["id"],
        },
    ).json()
    ventas = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas"
    )
    return headers, caja, banco, netpay, ventas


def _upload(client, headers, banco, rows):
    content = ("\n".join(["Fecha,Concepto,Referencia,Cargo,Abono", *rows]) + "\n").encode("utf-8")
    response = client.post(
        "/api/bank-statements",
        headers=headers,
        files={"file": ("estado.csv", content, "text/csv")},
        data={"financial_account_id": banco["id"]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _line(detail, description):
    return next(line for line in detail["lines"] if line["description"] == description)


def _day(value=DAY):
    return value.strftime("%d/%m/%Y")


def _card_sale(client, headers, ventas, netpay, amount, when=DAY):
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Venta con tarjeta",
            "amount": amount,
            "category_id": ventas["id"],
            "financial_account_id": netpay["id"],
            "status": "PAID",
            "payment_method": "TARJETA_DEBITO",
        },
    )
    assert response.status_code == 201, response.text


def _balanced(client, headers):
    trial = client.get("/api/accounting/trial-balance", headers=headers).json()
    assert Decimal(str(trial["total_debit"])) == Decimal(str(trial["total_credit"]))


def _money(client, headers, *accounts):
    return [_account(client, headers, a["id"])["current_balance"] for a in accounts]


def _movements(client, headers, account):
    return client.get(f"/api/transactions?account_id={account['id']}&limit=200", headers=headers).json()["items"]


# --- Traspaso desde el renglón ------------------------------------------------


def test_deposito_crea_traspaso_desde_la_otra_cuenta_y_queda_ligado(client):
    headers, caja, banco, _netpay, _ventas = _setup(client)
    detail = _upload(client, headers, banco, [f"{_day()},Depósito de caja,DEP1,,2000.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Depósito de caja")

    response = client.post(
        f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": caja["id"]}
    )
    assert response.status_code == 200, response.text
    resolved = _line(response.json(), "Depósito de caja")
    assert resolved["status"] == "MATCHED"
    assert resolved["resolution"] == "TRANSFER"
    assert resolved["source_type"] == "transfer" and resolved["source_id"]
    assert Decimal(resolved["difference"]) == 0
    assert [m["transaction_type"] for m in resolved["matches"]] == ["TRANSFER_IN"]
    assert resolved["matches"][0]["date"] == DAY.isoformat()

    assert _money(client, headers, caja, banco) == ["8000.00", "7000.00"]
    _balanced(client, headers)

    # Ya resuelto: no se crea otro traspaso.
    again = client.post(
        f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": caja["id"]}
    )
    assert again.status_code == 409


def test_retiro_crea_traspaso_hacia_la_otra_cuenta(client):
    headers, caja, banco, _netpay, _ventas = _setup(client)
    detail = _upload(client, headers, banco, [f"{_day()},Retiro para caja,,1500.00,"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Retiro para caja")

    response = client.post(
        f"{url}/lines/{line['id']}/transfer",
        headers=headers,
        json={"counterpart_account_id": caja["id"], "description": "Fondo de caja"},
    )
    assert response.status_code == 200, response.text
    resolved = _line(response.json(), "Retiro para caja")
    assert [m["transaction_type"] for m in resolved["matches"]] == ["TRANSFER_OUT"]
    assert resolved["matches"][0]["description"] == "Fondo de caja"
    assert _money(client, headers, caja, banco) == ["11500.00", "3500.00"]
    _balanced(client, headers)


def test_traspaso_contra_la_misma_cuenta_o_cuenta_ajena_no_crea_nada(client):
    headers, caja, banco, _netpay, _ventas = _setup(client)
    otros_headers, otra_caja, *_ = _setup(client, email="otra@example.com")
    detail = _upload(client, headers, banco, [f"{_day()},Depósito,,,300.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Depósito")

    same = client.post(
        f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": banco["id"]}
    )
    assert same.status_code == 400
    foreign = client.post(
        f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": otra_caja["id"]}
    )
    assert foreign.status_code in (400, 404)
    # La otra empresa no ve el estado de cuenta.
    blocked = client.post(
        f"{url}/lines/{line['id']}/transfer", headers=otros_headers, json={"counterpart_account_id": otra_caja["id"]}
    )
    assert blocked.status_code == 404

    assert _money(client, headers, caja, banco) == ["10000.00", "5000.00"]
    assert _money(client, otros_headers, otra_caja) == ["10000.00"]
    assert _line(client.get(url, headers=headers).json(), "Depósito")["status"] == "PENDING"


def test_deshacer_revierte_el_traspaso_en_su_fecha_original(client):
    headers, caja, banco, _netpay, _ventas = _setup(client)
    before = _balances(client, headers)
    detail = _upload(client, headers, banco, [f"{_day()},Depósito de caja,,,2000.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Depósito de caja")
    client.post(f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": caja["id"]})

    response = client.post(f"{url}/lines/{line['id']}/reset", headers=headers)
    assert response.status_code == 200, response.text
    pending = _line(response.json(), "Depósito de caja")
    assert pending["status"] == "PENDING"
    assert pending["resolution"] is None and pending["source_id"] is None

    # Los saldos vuelven; el traspaso no se borra: tiene su espejo con la misma fecha.
    assert _money(client, headers, caja, banco) == ["10000.00", "5000.00"]
    assert _balances(client, headers) == before
    _balanced(client, headers)
    moves = _movements(client, headers, banco)
    transfer_moves = [m for m in moves if m["source_type"] in ("transfer", "transfer_reversal")]
    assert sorted(m["transaction_type"] for m in transfer_moves) == ["REVERSAL_OUT", "TRANSFER_IN"]
    assert {m["date"] for m in transfer_moves} == {DAY.isoformat()}

    # Se puede volver a resolver: otro traspaso nuevo.
    again = client.post(
        f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": caja["id"]}
    )
    assert again.status_code == 200, again.text
    assert _money(client, headers, caja, banco) == ["8000.00", "7000.00"]


def test_deshacer_un_ligado_normal_no_revierte_nada(client):
    headers, caja, banco, _netpay, ventas = _setup(client)
    income = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": DAY.isoformat(),
            "description": "Venta",
            "amount": "700",
            "category_id": ventas["id"],
            "financial_account_id": banco["id"],
            "status": "PAID",
        },
    )
    assert income.status_code == 201, income.text
    detail = _upload(client, headers, banco, [f"{_day()},Venta,,,700.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Venta")
    match = client.post(
        f"{url}/lines/{line['id']}/match",
        headers=headers,
        json={"transaction_ids": [line["suggestions"][0]["transactions"][0]["id"]]},
    )
    assert _line(match.json(), "Venta")["resolution"] == "MATCH"
    reset = client.post(f"{url}/lines/{line['id']}/reset", headers=headers)
    assert reset.status_code == 200
    assert _money(client, headers, banco) == ["5700.00"]


# --- Liquidación de NetPay desde el renglón ---------------------------------------


def test_deposito_neto_de_netpay_registra_la_liquidacion_sin_duplicar_ventas(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    before = _balances(client, headers)
    detail = _upload(client, headers, banco, [f"{_day()},NETPAY LIQ,NP-0001,,965.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "NETPAY LIQ")

    preview = client.get(
        f"{url}/lines/{line['id']}/settlement-preview",
        headers=headers,
        params={"processor_account_id": netpay["id"]},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["net_amount"] == "965.00"
    assert body["suggested_fee"] == "35.00"  # 3.5 % sobre el bruto
    assert body["gross_amount"] == "1000.00"
    assert body["enough"] is True
    assert body["reference"] == "NP-0001"
    # La vista previa no guarda nada.
    assert _money(client, headers, netpay, banco) == ["1000.00", "5000.00"]

    response = client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "35.00"},
    )
    assert response.status_code == 200, response.text
    resolved = _line(response.json(), "NETPAY LIQ")
    assert resolved["status"] == "MATCHED" and resolved["resolution"] == "SETTLEMENT"
    assert Decimal(resolved["difference"]) == 0

    assert _money(client, headers, netpay, banco) == ["0.00", "5965.00"]
    after = _balances(client, headers)
    assert after["4100"] == before["4100"]  # las ventas no se duplican
    assert after["5910"] - before.get("5910", Decimal("0")) == Decimal("35")
    _balanced(client, headers)

    page = client.get(f"/api/accounts/{netpay['id']}/settlements", headers=headers).json()
    assert page["total"] == 1
    settlement = page["items"][0]
    assert settlement["id"] == resolved["source_id"]
    assert settlement["reference"] == "NP-0001" and settlement["gross_amount"] == "1000.00"


def test_deshacer_la_liquidacion_la_cancela_con_espejos(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    before = _balances(client, headers)
    detail = _upload(client, headers, banco, [f"{_day()},NETPAY LIQ,NP-0002,,965.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "NETPAY LIQ")
    client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "35"},
    )

    response = client.post(f"{url}/lines/{line['id']}/reset", headers=headers, json={"reversal_date": "original"})
    assert response.status_code == 200, response.text
    assert _line(response.json(), "NETPAY LIQ")["status"] == "PENDING"
    assert _money(client, headers, netpay, banco) == ["1000.00", "5000.00"]
    after = {code: value for code, value in _balances(client, headers).items() if value}
    assert after == {code: value for code, value in before.items() if value}
    _balanced(client, headers)
    page =client.get(f"/api/accounts/{netpay['id']}/settlements", headers=headers).json()
    assert page["items"][0]["status"] == "CANCELLED"

    # La misma referencia se puede volver a registrar.
    again = client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "35"},
    )
    assert again.status_code == 200, again.text


def test_liquidacion_que_no_alcanza_no_deja_nada_a_medias(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "500")
    before = _balances(client, headers)
    detail = _upload(client, headers, banco, [f"{_day()},NETPAY LIQ,NP-9,,965.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "NETPAY LIQ")

    preview = client.get(
        f"{url}/lines/{line['id']}/settlement-preview",
        headers=headers,
        params={"processor_account_id": netpay["id"]},
    ).json()
    assert preview["enough"] is False

    response = client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "35"},
    )
    assert response.status_code == 400
    assert "por liquidar" in response.json()["detail"]
    assert _money(client, headers, netpay, banco) == ["500.00", "5000.00"]
    assert _balances(client, headers) == before
    assert _line(client.get(url, headers=headers).json(), "NETPAY LIQ")["status"] == "PENDING"
    assert client.get(f"/api/accounts/{netpay['id']}/settlements", headers=headers).json()["total"] == 0


def test_liquidacion_solo_desde_banco_y_en_depositos(client):
    headers, caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    detail = _upload(client, headers, banco, [f"{_day()},Cargo,,100.00,"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Cargo")
    retiro = client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "0"},
    )
    assert retiro.status_code == 400
    # El procesador debe ser un procesador.
    deposito = _upload(client, headers, banco, [f"{_day(DAY - timedelta(days=1))},Abono,,,50.00"])
    other = _line(deposito, "Abono")
    wrong = client.get(
        f"/api/bank-statements/{deposito['statement']['id']}/lines/{other['id']}/settlement-preview",
        headers=headers,
        params={"processor_account_id": caja["id"]},
    )
    assert wrong.status_code == 400


# --- Mes cerrado ------------------------------------------------------------------


def _close_month(client, headers, when=DAY):
    response = client.post("/api/periods/close", headers=headers, json={"year": when.year, "month": when.month})
    assert response.status_code == 200, response.text


def _reopen_month(client, headers, when=DAY):
    response = client.post(
        "/api/periods/reopen", headers=headers, json={"year": when.year, "month": when.month, "reason": "Prueba"}
    )
    assert response.status_code == 200, response.text


def test_mes_cerrado_no_crea_traspaso_ni_liquidacion(client):
    headers, caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    detail = _upload(client, headers, banco, [f"{_day()},Depósito,,,2000.00", f"{_day()},NETPAY,,,965.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    _close_month(client, headers)

    transfer = client.post(
        f"{url}/lines/{_line(detail, 'Depósito')['id']}/transfer",
        headers=headers,
        json={"counterpart_account_id": caja["id"]},
    )
    assert transfer.status_code == 400
    assert "cerrado" in transfer.json()["detail"]
    settlement = client.post(
        f"{url}/lines/{_line(detail, 'NETPAY')['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "35"},
    )
    assert settlement.status_code == 400
    assert _money(client, headers, caja, banco, netpay) == ["10000.00", "5000.00", "1000.00"]


def test_deshacer_con_mes_cerrado_exige_fecha_de_hoy(client):
    headers, caja, banco, _netpay, _ventas = _setup(client)
    detail = _upload(client, headers, banco, [f"{_day()},Depósito,,,2000.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Depósito")
    client.post(f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": caja["id"]})
    _close_month(client, headers)

    original = client.post(f"{url}/lines/{line['id']}/reset", headers=headers, json={"reversal_date": "original"})
    assert original.status_code == 400
    assert "cerrado" in original.json()["detail"]
    assert _line(client.get(url, headers=headers).json(), "Depósito")["status"] == "MATCHED"
    assert _money(client, headers, caja, banco) == ["8000.00", "7000.00"]

    today = client.post(f"{url}/lines/{line['id']}/reset", headers=headers, json={"reversal_date": "today"})
    assert today.status_code == 200, today.text
    assert _money(client, headers, caja, banco) == ["10000.00", "5000.00"]
    reversals = [m for m in _movements(client, headers, banco) if m["date"] != DAY.isoformat()]
    assert len(reversals) == 1 and reversals[0]["transaction_type"] == "REVERSAL_OUT"
    _balanced(client, headers)


def test_deshacer_un_traspaso_ya_revertido_por_otro_lado_solo_desliga(client):
    headers, caja, banco, _netpay, _ventas = _setup(client)
    detail = _upload(client, headers, banco, [f"{_day()},Depósito,,,2000.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Depósito")
    client.post(f"{url}/lines/{line['id']}/transfer", headers=headers, json={"counterpart_account_id": caja["id"]})
    # Se cerró y reabrió el mes: la operación sigue viva y deshacer funciona igual.
    _close_month(client, headers)
    _reopen_month(client, headers)
    first = client.post(f"{url}/lines/{line['id']}/reset", headers=headers)
    assert first.status_code == 200, first.text
    assert _money(client, headers, caja, banco) == ["10000.00", "5000.00"]


# --- Candidatos -------------------------------------------------------------------


def test_filtro_traspasos_en_candidatos(client):
    headers, caja, banco, _netpay, ventas = _setup(client)
    client.post(
        "/api/income",
        headers=headers,
        json={
            "date": DAY.isoformat(),
            "description": "Venta",
            "amount": "300",
            "category_id": ventas["id"],
            "financial_account_id": banco["id"],
            "status": "PAID",
        },
    )
    moved = client.post(
        "/api/transactions/transfer",
        headers=headers,
        json={"from_account_id": caja["id"], "to_account_id": banco["id"], "amount": "300", "date": DAY.isoformat()},
    )
    assert moved.status_code == 201, moved.text
    detail = _upload(client, headers, banco, [f"{_day()},Depósito,,,300.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "Depósito")

    every = client.get(f"{url}/lines/{line['id']}/candidates", headers=headers).json()
    only = client.get(f"{url}/lines/{line['id']}/candidates", headers=headers, params={"kind": "transfers"}).json()
    assert {t["transaction_type"] for t in every} >= {"INCOME", "TRANSFER_IN"}
    assert {t["transaction_type"] for t in only} == {"TRANSFER_IN"}
    bad = client.get(f"{url}/lines/{line['id']}/candidates", headers=headers, params={"kind": "otros"})
    assert bad.status_code == 422


def test_liquidacion_desde_el_renglon_con_iva_de_comision(client):
    """NP3b: el depósito neto se liga igual; la comisión con IVA se desglosa."""
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    before = _balances(client, headers)
    detail = _upload(client, headers, banco, [f"{_day()},NETPAY LIQ,NP-0002,,884.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "NETPAY LIQ")
    preview = client.get(
        f"{url}/lines/{line['id']}/settlement-preview",
        headers=headers,
        params={"processor_account_id": netpay["id"]},
    ).json()
    assert Decimal(preview["fee_tax_rate"]) == 0  # el procesador no trae desglose por omisión

    response = client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "116.00", "fee_tax_rate": "0.16"},
    )
    assert response.status_code == 200, response.text
    assert _money(client, headers, netpay, banco) == ["0.00", "5884.00"]
    after = _balances(client, headers)
    assert after["5910"] - before.get("5910", Decimal("0")) == Decimal("100")
    assert after["1190"] - before.get("1190", Decimal("0")) == Decimal("16")
    _balanced(client, headers)
