"""NP3b · IVA de la comisión del procesador según su comprobante.

«Sin desglose» deja todo en 5910, como antes. Con IVA (8 o 16 %) la comisión es
el total del comprobante: la base va a 5910 y el IVA al IVA acreditable, igual
que un gasto pagado. Corregirlo después no mueve dinero.
"""

from datetime import date, timedelta
from decimal import Decimal

from tests.helpers import auth_headers, register
from tests.test_transito import _account, _balances, _card_sale, _settle, _setup

LAST_MONTH_DAY = date.today().replace(day=1) - timedelta(days=1)


def _member_headers(client, headers, email, role):
    response = client.post(
        "/api/organizations/current/members",
        headers=headers,
        json={"email": email, "name": "Alguien", "role": role, "password": "supersegura123"},
    )
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "supersegura123"}).json()
    return {"Authorization": f"Bearer {login['access_token']}", "X-Organization-ID": headers["X-Organization-ID"]}


def _correct(client, headers, netpay, settlement, rate, reason="Comprobante con IVA"):
    return client.patch(
        f"/api/accounts/{netpay['id']}/settlements/{settlement['id']}/fee-tax",
        headers=headers,
        json={"fee_tax_rate": rate, "reason": reason},
    )


def _trial_ok(client, headers):
    trial = client.get("/api/accounting/trial-balance", headers=headers).json()
    assert Decimal(str(trial["total_debit"])) == Decimal(str(trial["total_credit"]))


def test_sin_desglose_igual_que_antes(client):
    headers, _caja, _banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, account_id=netpay["id"], amount="1000")
    before = _balances(client, headers)
    response = _settle(client, headers, netpay, gross="1000", fee="116")
    assert response.status_code == 201, response.text
    body = response.json()
    assert Decimal(body["fee_tax_rate"]) == 0
    assert Decimal(body["fee_tax_amount"]) == 0
    after = _balances(client, headers)
    assert after["5910"] - before.get("5910", Decimal("0")) == Decimal("116")
    assert after.get("1190", Decimal("0")) == before.get("1190", Decimal("0"))


def test_comision_con_iva_16_desglosado(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, account_id=netpay["id"], amount="1000")
    before = _balances(client, headers)
    response = _settle(client, headers, netpay, gross="1000", fee="116", fee_tax_rate="0.16")
    assert response.status_code == 201, response.text
    body = response.json()
    assert Decimal(body["fee_subtotal"]) == Decimal("100.00")
    assert Decimal(body["fee_tax_amount"]) == Decimal("16.00")
    assert Decimal(body["fee_subtotal"]) + Decimal(body["fee_tax_amount"]) == Decimal(body["fee_amount"])
    assert body["net_amount"] == "884.00"

    after = _balances(client, headers)
    assert after["5910"] - before.get("5910", Decimal("0")) == Decimal("100")
    assert after["1190"] - before.get("1190", Decimal("0")) == Decimal("16")
    # El dinero es el mismo con o sin desglose.
    assert _account(client, headers, netpay["id"])["current_balance"] == "0.00"
    assert _account(client, headers, banco["id"])["current_balance"] == "5884.00"
    _trial_ok(client, headers)

    # El IVA de la comisión aparece donde el IVA acreditable de los gastos pagados.
    today = date.today()
    start = today.replace(day=1).isoformat()
    report = client.get(f"/api/reports/iva?start={start}&end={today.isoformat()}", headers=headers).json()
    assert Decimal(str(report["vat_creditable"])) == Decimal("16")


def test_redondeo_y_8_por_ciento(client):
    headers, _caja, _banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, account_id=netpay["id"], amount="1000")
    body = _settle(client, headers, netpay, gross="500", fee="35.33", fee_tax_rate="0.16").json()
    assert Decimal(body["fee_subtotal"]) + Decimal(body["fee_tax_amount"]) == Decimal("35.33")
    body = _settle(client, headers, netpay, gross="500", fee="10.80", fee_tax_rate="0.08").json()
    assert Decimal(body["fee_subtotal"]) == Decimal("10.00")
    assert Decimal(body["fee_tax_amount"]) == Decimal("0.80")
    _trial_ok(client, headers)
    # Una tasa que no existe se rechaza.
    response = _settle(client, headers, netpay, gross="10", fee="1", fee_tax_rate="0.1")
    assert response.status_code == 422


def test_el_procesador_trae_su_tratamiento_por_omision(client):
    headers, _caja, _banco, netpay, ventas = _setup(client)
    response = client.patch(f"/api/accounts/{netpay['id']}", headers=headers, json={"fee_tax_rate": "0.16"})
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["fee_tax_rate"]) == Decimal("0.16")
    _card_sale(client, headers, ventas, account_id=netpay["id"], amount="1000")
    body = _settle(client, headers, netpay, gross="500", fee="11.60").json()
    assert Decimal(body["fee_tax_amount"]) == Decimal("1.60")
    # La liquidación puede llevar otro tratamiento que el del procesador.
    body = _settle(client, headers, netpay, gross="500", fee="11.60", fee_tax_rate="0").json()
    assert Decimal(body["fee_tax_amount"]) == 0
    # Una cuenta que no es procesador no guarda tratamiento de comisión.
    caja = client.get("/api/accounts", headers=headers).json()[0]
    response = client.patch(f"/api/accounts/{caja['id']}", headers=headers, json={"fee_tax_rate": "0.16"})
    assert Decimal(response.json()["fee_tax_rate"]) == 0


def test_corregir_el_iva_no_mueve_dinero(client):
    headers, _caja, banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, account_id=netpay["id"], amount="1000")
    settlement = _settle(client, headers, netpay, gross="1000", fee="116").json()
    before = _balances(client, headers)
    bank_before = _account(client, headers, banco["id"])["current_balance"]

    response = _correct(client, headers, netpay, settlement, "0.16")
    assert response.status_code == 200, response.text
    assert Decimal(response.json()["fee_tax_amount"]) == Decimal("16.00")
    after = _balances(client, headers)
    assert after["5910"] - before["5910"] == Decimal("-16")
    assert after["1190"] - before.get("1190", Decimal("0")) == Decimal("16")
    assert after["1100"] == before["1100"] and after["1110"] == before["1110"]
    assert _account(client, headers, banco["id"])["current_balance"] == bank_before
    _trial_ok(client, headers)

    # Y de regreso a «sin desglose».
    response = _correct(client, headers, netpay, settlement, "0", reason="Sin comprobante")
    assert response.status_code == 200, response.text
    final = _balances(client, headers)
    assert final["5910"] == before["5910"]
    assert final.get("1190", Decimal("0")) == before.get("1190", Decimal("0"))

    # Motivo obligatorio.
    response = _correct(client, headers, netpay, settlement, "0.16", reason="")
    assert response.status_code == 422


def test_mes_cerrado_no_se_corrige(client):
    headers, _caja, _banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, account_id=netpay["id"], amount="1000")
    settlement = client.post(
        f"/api/accounts/{netpay['id']}/settlements",
        headers=headers,
        json={"date": LAST_MONTH_DAY.isoformat(), "gross_amount": "500", "fee_amount": "11.60"},
    ).json()
    closed = client.post(
        "/api/periods/close", headers=headers, json={"year": LAST_MONTH_DAY.year, "month": LAST_MONTH_DAY.month}
    )
    assert closed.status_code in (200, 201), closed.text
    response = _correct(client, headers, netpay, settlement, "0.16")
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]


def test_roles_y_empresa_propia(client):
    headers, _caja, _banco, netpay, ventas = _setup(client)
    _card_sale(client, headers, ventas, account_id=netpay["id"], amount="1000")
    settlement = _settle(client, headers, netpay, gross="500", fee="11.60").json()

    member = _member_headers(client, headers, "capturista@example.com", "MEMBER")
    assert _correct(client, member, netpay, settlement, "0.16").status_code == 403
    accountant = _member_headers(client, headers, "contadora@example.com", "ACCOUNTANT")
    assert _correct(client, accountant, netpay, settlement, "0.16").status_code == 200

    other = auth_headers(register(client, email="otra@example.com", initial_cash="100"))
    assert _correct(client, other, netpay, settlement, "0").status_code == 404
