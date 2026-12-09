"""Corte y entrega en un paso, y recordatorio de cajas sin entregar (R2·HU-16.b).

La entrega en un paso encadena abrir, contar y entregar con las mismas reglas
del flujo paso a paso: la diferencia se explica y se registra, el traspaso va
a la caja central y, si algo falla, no queda nada a medias.
"""

from datetime import date, timedelta

from tests.helpers import auth_headers, register
from tests.test_cortes import _cut, _sale, _setup
from tests.test_liquidaciones import _member_headers
from tests.test_transito import _account


def _branch_setup(client, email="dueno@example.com"):
    headers, caja, central, cats = _setup(client, email=email)
    unit = client.post("/api/business-units", headers=headers, json={"name": "Villas"}).json()
    response = client.patch(f"/api/accounts/{caja['id']}", headers=headers, json={"business_unit_id": unit["id"]})
    assert response.status_code == 200, response.text
    return headers, caja, central, cats


def _pending(client, headers):
    response = client.get("/api/cash-cuts/pending", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _hand_over(client, headers, caja, counted, **extra):
    return client.post(
        "/api/cash-cuts/hand-over",
        headers=headers,
        json={"financial_account_id": caja["id"], "counted_amount": counted, **extra},
    )


def test_pending_lists_branch_boxes_without_delivery(client):
    headers, caja, central, cats = _branch_setup(client)
    summary = _pending(client, headers)
    assert summary["central_account_id"] == central["id"]
    assert summary["central_account_name"] == "Caja central"
    # La caja central no es de sucursal: no se le recuerda el corte.
    assert [row["account_id"] for row in summary["items"]] == [caja["id"]]
    row = summary["items"][0]
    assert row["pending"] is True
    assert row["business_unit_name"] == "Villas"
    assert row["current_balance"] == "1000.00"
    assert row["expected_today"] == "1000.00"
    assert row["today_cut_id"] is None
    assert row["last_delivered_on"] is None and row["days_without_delivery"] is None
    assert summary["pending_count"] == 1
    assert summary["pending_amount"] == "1000.00"


def test_pending_counts_days_since_last_delivery(client):
    headers, caja, central, cats = _branch_setup(client)
    today = date.fromisoformat(_pending(client, headers)["date"])
    three_days_ago = today - timedelta(days=3)
    assert _hand_over(client, headers, caja, "1000", date=three_days_ago.isoformat()).status_code == 200
    _sale(client, headers, caja, cats, "700", when=today)

    row = _pending(client, headers)["items"][0]
    assert row["last_delivered_on"] == three_days_ago.isoformat()
    assert row["days_without_delivery"] == 3
    assert row["pending"] is True
    assert row["current_balance"] == "700.00"
    assert row["expected_today"] == "700.00"


def test_hand_over_cuts_and_delivers_to_central_in_one_step(client):
    headers, caja, central, cats = _branch_setup(client)
    response = _hand_over(client, headers, caja, "1000")
    assert response.status_code == 200, response.text
    cut = response.json()
    assert cut["status"] == "DELIVERED"
    assert cut["expected_closing"] == "1000.00"
    assert cut["counted_amount"] == "1000.00"
    assert cut["difference"] == "0.00"
    assert cut["delivered_amount"] == "1000.00"
    assert cut["delivered_to_account_name"] == "Caja central"
    assert _account(client, headers, caja["id"])["current_balance"] == "0.00"
    assert _account(client, headers, central["id"])["current_balance"] == "1000.00"

    summary = _pending(client, headers)
    assert summary["pending_count"] == 0
    row = summary["items"][0]
    assert row["pending"] is False
    assert row["today_cut_status"] == "DELIVERED"
    assert row["days_without_delivery"] == 0

    # Ya entregado: no se entrega dos veces el mismo día.
    assert _hand_over(client, headers, caja, "0").status_code == 409


def test_hand_over_difference_needs_explanation_and_nothing_stays_half_done(client):
    headers, caja, central, cats = _branch_setup(client)
    response = _hand_over(client, headers, caja, "950")
    assert response.status_code == 400
    assert "Explica" in response.json()["detail"]
    # Ni corte abierto ni movimientos.
    assert client.get("/api/cash-cuts", headers=headers).json()["total"] == 0
    assert _account(client, headers, caja["id"])["current_balance"] == "1000.00"

    response = _hand_over(client, headers, caja, "950", explanation="Cambio mal dado")
    assert response.status_code == 200, response.text
    cut = response.json()
    assert cut["difference"] == "-50.00"
    assert cut["explanation"] == "Cambio mal dado"
    assert cut["adjustment_transaction_id"]
    assert cut["delivered_amount"] == "950.00"
    assert _account(client, headers, caja["id"])["current_balance"] == "0.00"
    assert _account(client, headers, central["id"])["current_balance"] == "950.00"


def test_hand_over_partial_to_a_chosen_bank(client):
    headers, caja, central, cats = _branch_setup(client)
    banco = client.post("/api/accounts", headers=headers, json={"name": "BBVA", "type": "BANK"}).json()
    response = _hand_over(
        client, headers, caja, "1000", delivered_amount="600", delivered_to_account_id=banco["id"]
    )
    assert response.status_code == 200, response.text
    assert response.json()["delivered_to_account_name"] == "BBVA"
    assert _account(client, headers, caja["id"])["current_balance"] == "400.00"
    assert _account(client, headers, banco["id"])["current_balance"] == "600.00"
    assert _account(client, headers, central["id"])["current_balance"] == "0.00"
    # No se entrega más de lo contado.
    other = _branch_setup(client, email="otro@example.com")
    response = _hand_over(client, other[0], other[1], "1000", delivered_amount="1200")
    assert response.status_code == 400
    assert "contado" in response.json()["detail"]


def test_hand_over_resumes_an_open_cut_and_counts_without_cash(client):
    headers, caja, central, cats = _branch_setup(client)
    opened = _cut(client, headers, caja).json()
    response = _hand_over(client, headers, caja, "1000")
    assert response.status_code == 200, response.text
    assert response.json()["id"] == opened["id"]
    assert response.json()["status"] == "DELIVERED"

    # Una caja vacía se corta pero no se entrega: no hay qué.
    empty = client.post(
        "/api/accounts", headers=headers, json={"name": "Caja Haciendas", "type": "CASH", "opening_balance": "0"}
    ).json()
    response = _hand_over(client, headers, empty, "0")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "COUNTED"
    assert response.json()["delivered_amount"] is None


def test_hand_over_without_central_needs_a_destination(client):
    body = register(client, email="solo@example.com", initial_cash="500")
    headers = auth_headers(body)
    caja = client.get("/api/accounts", headers=headers).json()[0]
    unit = client.post("/api/business-units", headers=headers, json={"name": "Morelos"}).json()
    client.patch(f"/api/accounts/{caja['id']}", headers=headers, json={"business_unit_id": unit["id"]})
    assert _pending(client, headers)["central_account_id"] is None

    response = _hand_over(client, headers, caja, "500")
    assert response.status_code == 400
    assert "caja central" in response.json()["detail"]
    assert client.get("/api/cash-cuts", headers=headers).json()["total"] == 0


def test_hand_over_respects_closed_periods_and_future_dates(client):
    headers, caja, central, cats = _branch_setup(client)
    today = date.fromisoformat(_pending(client, headers)["date"])
    assert _hand_over(client, headers, caja, "1000", date=(today + timedelta(days=1)).isoformat()).status_code == 400

    end = today.replace(day=1) - timedelta(days=1)
    close = client.post("/api/periods/close", headers=headers, json={"year": end.year, "month": end.month})
    assert close.status_code in (200, 201), close.text
    response = _hand_over(client, headers, caja, "1000", date=end.replace(day=15).isoformat())
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"].lower()
    assert client.get("/api/cash-cuts", headers=headers).json()["total"] == 0
    assert _account(client, headers, caja["id"])["current_balance"] == "1000.00"


def test_pending_and_hand_over_respect_tenant_and_roles(client):
    headers, caja, central, cats = _branch_setup(client)
    other = auth_headers(register(client, email="otra@example.com", initial_cash="0"))
    assert _pending(client, other)["items"] == []
    assert _hand_over(client, other, caja, "1000").status_code == 404
    assert _account(client, headers, caja["id"])["current_balance"] == "1000.00"
    # Un destino de otra empresa no existe.
    other_central = client.post(
        "/api/accounts", headers=other, json={"name": "Caja central", "type": "CASH", "opening_balance": "0"}
    ).json()
    response = _hand_over(client, headers, caja, "1000", delivered_to_account_id=other_central["id"])
    assert response.status_code == 400
    assert client.get("/api/cash-cuts", headers=headers).json()["total"] == 0

    viewer = _member_headers(client, headers, email="mira@example.com", role="VIEWER")
    assert _pending(client, viewer)["pending_count"] == 1
    assert _hand_over(client, viewer, caja, "1000").status_code == 403
    cajero = _member_headers(client, headers, email="cajero@example.com", role="MEMBER")
    assert _hand_over(client, cajero, caja, "1000").status_code == 200


def test_cuenta_de_control_no_es_caja_por_entregar(client):
    """L3-4: la cuenta puente de efectivo no es una caja física; no se corta ni se recuerda."""
    headers, caja, central, cats = _branch_setup(client)
    unit_id = client.get(f"/api/accounts/{caja['id']}", headers=headers).json()["business_unit_id"]
    puente = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Por identificar", "type": "CASH", "business_unit_id": unit_id, "counts_as_available": False},
    )
    assert puente.status_code == 201, puente.text
    summary = _pending(client, headers)
    assert [row["account_id"] for row in summary["items"]] == [caja["id"]]
    assert summary["central_account_id"] == central["id"]
    overview = client.get("/api/cash-cuts/today", headers=headers)
    assert overview.status_code == 200, overview.text
    body = overview.json()
    rows = body["items"] if isinstance(body, dict) else body
    assert puente.json()["id"] not in [row["account_id"] for row in rows]
