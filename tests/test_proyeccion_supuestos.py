"""R1·HU-22.a · Proyección de flujo: lo registrado, aparte de los supuestos.

Registrado = saldos disponibles + cuentas por cobrar y por pagar abiertas. Eso
y sólo eso mueve la línea, el saldo proyectado y la alerta de faltante.
Supuesto = lo que aún no es una operación (las reglas recurrentes de los meses
sin borrador aprobado): viaja aparte, con su propio total.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from tests.helpers import auth_headers, register

TODAY = datetime.now(ZoneInfo("America/Mexico_City")).date()


def _setup(client, email="dueno@example.com", cash="50000"):
    headers = auth_headers(register(client, email=email, initial_cash=cash))
    renta = next(c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json() if c["name"] == "Renta")
    vendor = client.post("/api/vendors", headers=headers, json={"name": "Proveedor"}).json()
    return headers, renta, vendor


def _projection(client, headers):
    response = client.get("/api/reports/cash-projection?days=90", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _rule(client, headers, renta, amount="5000", day=1):
    response = client.post(
        "/api/recurring",
        headers=headers,
        json={"kind": "EXPENSE", "description": "Renta local", "amount": amount, "tax_rate": "0", "category_id": renta["id"], "day_of_month": day},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_cada_punto_dice_su_base_y_los_totales_van_separados(client):
    headers, renta, vendor = _setup(client)
    client.post(
        "/api/payables",
        headers=headers,
        json={
            "vendor_id": vendor["id"],
            "description": "Factura proveedor",
            "amount": "12000",
            "due_date": (TODAY + timedelta(days=20)).isoformat(),
            "category_id": renta["id"],
        },
    )
    report = _projection(client, headers)
    assert all(point["basis"] == "registered" for point in report["points"])
    assert report["points"][0]["source"] == "opening"
    assert report["points"][1]["source"] == "payable" and report["points"][1]["source_id"]
    registered = report["registered"]
    assert Decimal(str(registered["projected_cash"])) == Decimal(str(report["projected_cash"])) == Decimal("38000")
    assert Decimal(str(registered["outflows"])) == Decimal("12000")
    # Sin reglas recurrentes, no hay supuestos.
    assert report["assumptions"]["items"] == [] and Decimal(str(report["assumptions"]["net"])) == 0


def test_recurrentes_son_supuestos_y_no_mueven_lo_registrado(client):
    headers, renta, _vendor = _setup(client)
    before = _projection(client, headers)
    _rule(client, headers, renta, amount="60000")
    report = _projection(client, headers)

    # Lo registrado (y la alerta) no cambia por una regla.
    assert report["projected_cash"] == before["projected_cash"]
    assert report["shortfall_date"] is None and report["points"] == before["points"]

    items = report["assumptions"]["items"]
    assert items and all(item["basis"] == "assumption" and item["source"] == "recurring" for item in items)
    assert all(Decimal(str(item["change"])) == Decimal("-60000") for item in items)
    # El mes en curso sin borrador se asume para hoy; luego, el día 1 de cada mes.
    assert items[0]["date"] == TODAY.isoformat()
    total = Decimal("60000") * len(items)
    assert Decimal(str(report["assumptions"]["outflows"])) == total
    with_assumptions = Decimal(str(report["assumptions"]["projected_cash_with_assumptions"]))
    assert with_assumptions == Decimal(str(report["projected_cash"])) - total
    # El escenario con supuestos sí avisa su propio faltante, aparte.
    assert report["assumptions"]["shortfall_date_with_assumptions"] == TODAY.isoformat()
    assert report["assumptions"]["points"][0]["balance"] == report["points"][0]["balance"]


def test_mes_con_borrador_aprobado_deja_de_ser_supuesto(client):
    headers, renta, _vendor = _setup(client)
    _rule(client, headers, renta)
    count = len(_projection(client, headers)["assumptions"]["items"])

    generated = client.post("/api/recurring/generate", headers=headers, json={"year": TODAY.year, "month": TODAY.month})
    assert generated.status_code in (200, 201), generated.text
    # Un borrador que espera aprobación sigue siendo supuesto.
    assert len(_projection(client, headers)["assumptions"]["items"]) == count

    draft = client.get("/api/proposals?status=PROPOSED", headers=headers).json()["items"][0]
    assert client.post(f"/api/proposals/{draft['id']}/approve", headers=headers).status_code == 200
    report = _projection(client, headers)
    assert len(report["assumptions"]["items"]) == count - 1
    assert all(item["date"] != TODAY.isoformat() for item in report["assumptions"]["items"])


def test_supuestos_aislados_por_empresa(client):
    headers_a, renta, _vendor = _setup(client)
    _rule(client, headers_a, renta)
    headers_b, _renta_b, _vendor_b = _setup(client, email="otra@example.com")
    assert _projection(client, headers_b)["assumptions"]["items"] == []
