"""NP4 · «Registrar liquidación» sin obligar a crear el depósito.

Cuando el depósito ya está en el banco, la liquidación se liga a él:

- Traspaso que ya viene del procesador: sólo se asienta la comisión.
- Venta capturada en el banco que en realidad es el depósito (duplicada): se
  cancela con su reverso y se registra el traspaso en su lugar.
- Cualquier otro movimiento: no se liga.
"""

from decimal import Decimal

from tests.test_conciliacion_resuelve import (
    DAY,
    _balanced,
    _card_sale,
    _close_month,
    _day,
    _line,
    _money,
    _reopen_month,
    _setup,
    _upload,
)
from tests.test_transito import _balances


def _movements(client, headers, account, kind=None):
    items = client.get(
        f"/api/transactions?account_id={account['id']}&limit=200", headers=headers
    ).json()["items"]
    return [item for item in items if kind is None or item["transaction_type"] == kind]


def _transfer(client, headers, source, target, amount, when=DAY):
    response = client.post(
        "/api/transactions/transfer",
        headers=headers,
        json={"from_account_id": source["id"], "to_account_id": target["id"], "amount": amount, "date": when.isoformat()},
    )
    assert response.status_code == 201, response.text
    incoming = [m for m in _movements(client, headers, target, "TRANSFER_IN") if m["amount"] == f"{Decimal(amount):.2f}"]
    return incoming[0]


def _bank_sale(client, headers, ventas, banco, amount, when=DAY):
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Depósito NetPay capturado como venta",
            "amount": amount,
            "category_id": ventas["id"],
            "financial_account_id": banco["id"],
            "status": "PAID",
        },
    )
    assert response.status_code == 201, response.text
    income = response.json()
    movement = next(m for m in _movements(client, headers, banco, "INCOME") if m["amount"] == f"{Decimal(amount):.2f}")
    return income, movement


def _link(client, headers, netpay, transaction_id, fee="35.00", **extra):
    return client.post(
        f"/api/accounts/{netpay['id']}/settlements/linked",
        headers=headers,
        json={"transaction_id": transaction_id, "fee_amount": fee, **extra},
    )


def _preview(client, headers, netpay, transaction_id, fee="35.00", **extra):
    return client.post(
        f"/api/accounts/{netpay['id']}/settlements/linked/preview",
        headers=headers,
        json={"transaction_id": transaction_id, "fee_amount": fee, **extra},
    )


# --- Caso 1: el traspaso ya existe ------------------------------------------------


def test_caso_1_traspaso_existente_solo_asienta_la_comision(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "965")
    assert _money(client, headers, netpay, banco) == ["35.00", "5965.00"]
    before = _balances(client, headers)

    preview = _preview(client, headers, netpay, moved["id"])
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["kind"] == "TRANSFER"
    assert body["gross_amount"] == "1000.00" and body["net_amount"] == "965.00"
    assert body["bank_balance_after"] == body["bank_balance_before"] == "5965.00"
    assert body["processor_balance_after"] == "0.00"
    assert body["cancels"] == [] and len(body["entries"]) == 1
    codes = {line["code"] for line in body["entries"][0]["lines"]}
    assert codes == {"5910", "1110"}
    # La vista previa no guarda nada.
    assert _money(client, headers, netpay, banco) == ["35.00", "5965.00"]

    response = _link(client, headers, netpay, moved["id"], reference="NP-1")
    assert response.status_code == 201, response.text
    settlement = response.json()
    assert settlement["link_kind"] == "TRANSFER"
    assert settlement["linked_transaction_id"] == moved["id"]
    assert settlement["gross_amount"] == "1000.00"

    assert _money(client, headers, netpay, banco) == ["0.00", "5965.00"]
    after = _balances(client, headers)
    assert after["5910"] - before.get("5910", Decimal("0")) == Decimal("35")
    assert after["4100"] == before["4100"]
    # Sólo un traspaso en el banco: no se duplicó el depósito.
    assert len(_movements(client, headers, banco, "TRANSFER_IN")) == 1
    _balanced(client, headers)


def test_comision_con_iva_en_la_liga(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "884")
    preview = _preview(client, headers, netpay, moved["id"], fee="116.00", fee_tax_rate="0.16").json()
    lines = {line["code"]: line for line in preview["entries"][0]["lines"]}
    assert lines["5910"]["debit"] == "100.00" and lines["1190"]["debit"] == "16.00"
    assert lines["1110"]["credit"] == "116.00"
    response = _link(client, headers, netpay, moved["id"], fee="116.00", fee_tax_rate="0.16")
    assert response.status_code == 201, response.text
    assert response.json()["fee_tax_amount"] == "16.00"
    _balanced(client, headers)


# --- Caso 2: venta duplicada en el banco ---------------------------------------


def test_caso_2_venta_duplicada_se_cancela_y_se_vuelve_traspaso(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    income, movement = _bank_sale(client, headers, ventas, banco, "965")
    assert _money(client, headers, netpay, banco) == ["1000.00", "5965.00"]
    before = _balances(client, headers)

    preview = _preview(client, headers, netpay, movement["id"])
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["kind"] == "DUPLICATE_INCOME" and body["requires_confirmation"] is True
    assert body["cancels"][0]["id"] == income["id"]
    assert [entry["action"] for entry in body["entries"]] == ["REVERSE", "CREATE", "CREATE"]
    assert body["bank_balance_after"] == "5965.00"
    assert body["processor_balance_after"] == "0.00"

    # Sin confirmación no hace nada.
    refused = _link(client, headers, netpay, movement["id"])
    assert refused.status_code == 409
    no_reason = _link(client, headers, netpay, movement["id"], confirm_duplicate_income=True, reason="corto")
    assert no_reason.status_code == 400
    assert _money(client, headers, netpay, banco) == ["1000.00", "5965.00"]

    response = _link(
        client,
        headers,
        netpay,
        movement["id"],
        confirm_duplicate_income=True,
        reason="El depósito de NetPay se capturó como venta en el banco",
    )
    assert response.status_code == 201, response.text
    settlement = response.json()
    assert settlement["link_kind"] == "DUPLICATE_INCOME"
    assert settlement["cancelled_income_id"] == income["id"]

    # El banco queda igual, NetPay baja el bruto, la venta deja de contar dos veces.
    assert _money(client, headers, netpay, banco) == ["0.00", "5965.00"]
    after = _balances(client, headers)
    assert before["4100"] - after["4100"] == Decimal("965")
    assert after["5910"] - before.get("5910", Decimal("0")) == Decimal("35")
    cancelled = client.get(f"/api/income/{income['id']}", headers=headers).json()
    assert cancelled["status"] == "CANCELLED"
    _balanced(client, headers)

    # Ligar el mismo movimiento otra vez: 409.
    again = _link(client, headers, netpay, movement["id"], confirm_duplicate_income=True, reason="x" * 20)
    assert again.status_code == 409, again.text


def test_cancelar_liquidacion_ligada_caso_2_reemite_la_venta(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    income, movement = _bank_sale(client, headers, ventas, banco, "965")
    before = _balances(client, headers)
    settlement = _link(
        client, headers, netpay, movement["id"], confirm_duplicate_income=True, reason="Depósito capturado como venta"
    ).json()

    response = client.delete(f"/api/accounts/{netpay['id']}/settlements/{settlement['id']}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "CANCELLED" and body["restored_income_id"]
    # Todo como antes de ligar: la venta vive otra vez (como copia nueva).
    assert _money(client, headers, netpay, banco) == ["1000.00", "5965.00"]
    after = _balances(client, headers)
    assert after["4100"] == before["4100"]
    assert after.get("5910", Decimal("0")) == before.get("5910", Decimal("0"))
    restored = client.get(f"/api/income/{body['restored_income_id']}", headers=headers).json()
    assert restored["status"] == "PAID" and restored["amount"] == income["amount"]
    assert restored["date"] == income["date"]
    _balanced(client, headers)


def test_cancelar_liquidacion_ligada_caso_1_deja_el_traspaso(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "965")
    settlement = _link(client, headers, netpay, moved["id"]).json()
    response = client.delete(f"/api/accounts/{netpay['id']}/settlements/{settlement['id']}", headers=headers)
    assert response.status_code == 200, response.text
    # Sólo se deshizo la comisión; el traspaso que ya existía sigue.
    assert _money(client, headers, netpay, banco) == ["35.00", "5965.00"]
    _balanced(client, headers)
    # Y se puede ligar otra vez.
    again = _link(client, headers, netpay, moved["id"])
    assert again.status_code == 201, again.text


# --- Doble liga, otros movimientos ---------------------------------------------


def test_doble_liga_409(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "2000")
    moved = _transfer(client, headers, netpay, banco, "965")
    assert _link(client, headers, netpay, moved["id"]).status_code == 201
    second = _link(client, headers, netpay, moved["id"])
    assert second.status_code == 409, second.text
    assert _preview(client, headers, netpay, moved["id"]).status_code == 409


def test_traspaso_de_una_liquidacion_normal_ya_esta_ligado(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    response = client.post(
        f"/api/accounts/{netpay['id']}/settlements",
        headers=headers,
        json={"date": DAY.isoformat(), "gross_amount": "1000", "fee_amount": "35"},
    )
    assert response.status_code == 201, response.text
    incoming = _movements(client, headers, banco, "TRANSFER_IN")[0]
    assert _link(client, headers, netpay, incoming["id"]).status_code == 409


def test_otros_movimientos_no_se_ligan(client):
    headers, caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    from_cash = _transfer(client, headers, caja, banco, "965")
    response = _link(client, headers, netpay, from_cash["id"])
    assert response.status_code == 400
    assert "Traspaso desde" in response.json()["detail"]
    # Una salida del banco tampoco.
    out = _movements(client, headers, caja, "TRANSFER_OUT")[0]
    assert _link(client, headers, netpay, out["id"]).status_code == 400


def test_comision_sin_saldo_suficiente(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "1000")
    response = _link(client, headers, netpay, moved["id"], fee="35.00")
    assert response.status_code == 400
    assert _money(client, headers, netpay, banco) == ["0.00", "6000.00"]


# --- Cruce de candidatos -----------------------------------------------------------


def test_candidatos_clasifica_y_filtra(client):
    headers, caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "3000")
    t1 = _transfer(client, headers, netpay, banco, "965")
    t2 = _transfer(client, headers, netpay, banco, "500")
    _income, sale = _bank_sale(client, headers, ventas, banco, "700")
    other = _transfer(client, headers, caja, banco, "100")
    _link(client, headers, netpay, t2["id"], fee="0")

    params = {"start": DAY.isoformat(), "end": DAY.isoformat(), "bank_account_id": banco["id"]}
    response = client.get(f"/api/accounts/{netpay['id']}/settlement-candidates", headers=headers, params=params)
    assert response.status_code == 200, response.text
    items = {item["transaction_id"]: item for item in response.json()["items"]}
    assert items[t1["id"]]["kind"] == "PROCESSOR_TRANSFER" and items[t1["id"]]["linkable"] is True
    assert items[t2["id"]]["linked_settlement_id"] and items[t2["id"]]["linkable"] is False
    assert items[sale["id"]]["kind"] == "INCOME" and items[sale["id"]]["linkable"] is True
    assert items[other["id"]]["kind"] == "OTHER" and items[other["id"]]["linkable"] is False
    # Ni NetPay ni Caja: sólo entradas del banco.
    assert all(item["amount"] != "3000.00" for item in items.values())

    near = client.get(
        f"/api/accounts/{netpay['id']}/settlement-candidates",
        headers=headers,
        params={**params, "amount": "965.50"},
    ).json()["items"]
    assert [item["transaction_id"] for item in near] == [t1["id"]]

    outside = client.get(
        f"/api/accounts/{netpay['id']}/settlement-candidates",
        headers=headers,
        params={**params, "start": "2020-01-01", "end": "2020-01-31"},
    ).json()["items"]
    assert outside == []

    backwards = client.get(
        f"/api/accounts/{netpay['id']}/settlement-candidates",
        headers=headers,
        params={**params, "start": DAY.isoformat(), "end": "2020-01-01"},
    )
    assert backwards.status_code == 400


# --- Mes cerrado, tenant, roles ------------------------------------------------------


def test_mes_cerrado_no_liga(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "965")
    _income, sale = _bank_sale(client, headers, ventas, banco, "500")
    _close_month(client, headers)
    first = _link(client, headers, netpay, moved["id"])
    assert first.status_code == 400 and "cerrado" in first.json()["detail"]
    second = _link(client, headers, netpay, sale["id"], fee="0", confirm_duplicate_income=True, reason="Depósito duplicado")
    assert second.status_code == 400
    assert _money(client, headers, netpay, banco) == ["35.00", "6465.00"]
    _reopen_month(client, headers)
    assert _link(client, headers, netpay, moved["id"]).status_code == 201


def test_otra_empresa_no_ve_ni_liga(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "965")

    other_headers, _c, other_bank, other_netpay, _v = _setup(client, email="otra@example.com")
    # El procesador ajeno no existe para la otra empresa.
    assert _link(client, other_headers, netpay, moved["id"]).status_code == 404
    # El movimiento ajeno tampoco.
    assert _link(client, other_headers, other_netpay, moved["id"]).status_code == 404
    response = client.get(
        f"/api/accounts/{other_netpay['id']}/settlement-candidates",
        headers=other_headers,
        params={"start": DAY.isoformat(), "end": DAY.isoformat(), "bank_account_id": banco["id"]},
    )
    assert response.status_code == 404
    assert _money(client, headers, netpay, banco) == ["35.00", "5965.00"]


def test_solo_quien_liquida_puede_ligar(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "965")
    client.post(
        "/api/organizations/current/members",
        headers=headers,
        json={"email": "capturista@example.com", "name": "Cap", "role": "ACCOUNTANT", "password": "supersegura123"},
    )
    login = client.post("/api/auth/login", json={"email": "capturista@example.com", "password": "supersegura123"})
    assert login.status_code == 200, login.text
    capturist = {"Authorization": f"Bearer {login.json()['access_token']}", "X-Organization-ID": headers["X-Organization-ID"]}
    assert _link(client, capturist, netpay, moved["id"]).status_code == 403


# --- Desde la conciliación ---------------------------------------------------------


def test_conciliacion_liga_el_traspaso_existente(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    moved = _transfer(client, headers, netpay, banco, "965")
    detail = _upload(client, headers, banco, [f"{_day()},NETPAY LIQ,NP-9,,965.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "NETPAY LIQ")

    preview = client.get(
        f"{url}/lines/{line['id']}/settlement-preview", headers=headers, params={"processor_account_id": netpay["id"]}
    ).json()
    assert [c["transaction_id"] for c in preview["existing_candidates"]] == [moved["id"]]

    response = client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={"processor_account_id": netpay["id"], "fee_amount": "35.00", "existing_transaction_id": moved["id"]},
    )
    assert response.status_code == 200, response.text
    resolved = _line(response.json(), "NETPAY LIQ")
    assert resolved["status"] == "MATCHED" and resolved["resolution"] == "SETTLEMENT"
    assert _money(client, headers, netpay, banco) == ["0.00", "5965.00"]
    _balanced(client, headers)

    # Deshacer el renglón cancela sólo la comisión: el traspaso sigue.
    undone = client.post(f"{url}/lines/{line['id']}/reset", headers=headers)
    assert undone.status_code == 200, undone.text
    assert _money(client, headers, netpay, banco) == ["35.00", "5965.00"]
    _balanced(client, headers)


def test_conciliacion_venta_duplicada_pide_confirmacion(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    _income, sale = _bank_sale(client, headers, ventas, banco, "965")
    detail = _upload(client, headers, banco, [f"{_day()},NETPAY LIQ,NP-10,,965.00"])
    url = f"/api/bank-statements/{detail['statement']['id']}"
    line = _line(detail, "NETPAY LIQ")
    payload = {"processor_account_id": netpay["id"], "fee_amount": "35.00", "existing_transaction_id": sale["id"]}
    refused = client.post(f"{url}/lines/{line['id']}/settlement", headers=headers, json=payload)
    assert refused.status_code == 409
    response = client.post(
        f"{url}/lines/{line['id']}/settlement",
        headers=headers,
        json={**payload, "confirm_duplicate_income": True, "reason": "Depósito capturado como venta"},
    )
    assert response.status_code == 200, response.text
    assert _money(client, headers, netpay, banco) == ["0.00", "5965.00"]
    _balanced(client, headers)


def test_liquidacion_normal_sin_cambios(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, netpay, "1000")
    response = client.post(
        f"/api/accounts/{netpay['id']}/settlements",
        headers=headers,
        json={"date": DAY.isoformat(), "gross_amount": "1000", "fee_amount": "35"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["link_kind"] is None and body["linked_transaction_id"] is None
    assert _money(client, headers, netpay, banco) == ["0.00", "5965.00"]
    cancel = client.delete(f"/api/accounts/{netpay['id']}/settlements/{body['id']}", headers=headers)
    assert cancel.status_code == 200
    assert _money(client, headers, netpay, banco) == ["1000.00", "5000.00"]

