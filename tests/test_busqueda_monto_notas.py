"""R3-05: el buscador de Gastos e Ingresos encuentra por notas y por monto.

El texto se busca también en las notas; si se lee como cantidad («1250»,
«1,250.00», «$1,250.5»), además encuentra el importe exacto. Es un OR: el
texto sigue buscando en concepto, referencia y contacto.
"""

import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.services.listing import parse_amount
from tests.helpers import auth_headers, register


def _company(client, email="dueno@example.com", business="Mi Changarro"):
    headers = auth_headers(register(client, email=email, business=business, initial_cash="100000"))
    account = client.get("/api/accounts", headers=headers).json()[0]
    expense_cat = next(
        c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json() if c["name"] == "Renta"
    )
    income_cat = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas"
    )
    return headers, account, expense_cat, income_cat


def _expense(client, headers, account, category, amount, description, notes=None):
    payload = {
        "date": "2026-10-05",
        "description": description,
        "amount": amount,
        "category_id": category["id"],
        "financial_account_id": account["id"],
        "status": "PAID",
    }
    if notes:
        payload["notes"] = notes
    response = client.post("/api/expenses", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _income(client, headers, account, category, amount, description, notes=None):
    payload = {
        "date": "2026-10-05",
        "description": description,
        "amount": amount,
        "category_id": category["id"],
        "financial_account_id": account["id"],
        "status": "PAID",
    }
    if notes:
        payload["notes"] = notes
    response = client.post("/api/income", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _found(client, headers, path, q):
    response = client.get(path, headers=headers, params={"q": q})
    assert response.status_code == 200, response.text
    return sorted(item["description"] for item in response.json()["items"])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1250", Decimal("1250")),
        ("1,250.00", Decimal("1250.00")),
        ("$1,250.5", Decimal("1250.5")),
        (" $ 1250 ", Decimal("1250")),
        ("renta", None),
        ("12.345", None),
        ("1250abc", None),
    ],
)
def test_parse_amount_reads_common_formats(text, expected):
    assert parse_amount(text) == expected


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("1250", ["Renta de bodega"]),
        ("1,250.00", ["Renta de bodega"]),
        ("$1,250.5", ["Pintura del local"]),
        ("$1,250.50", ["Pintura del local"]),
    ],
)
def test_expenses_search_by_amount_in_several_formats(client, q, expected):
    headers, account, renta, _ventas = _company(client)
    _expense(client, headers, account, renta, "1250.50", "Pintura del local")
    _expense(client, headers, account, renta, "1250", "Renta de bodega")
    _expense(client, headers, account, renta, "999", "Otra cosa")

    assert _found(client, headers, "/api/expenses", q) == expected


def test_amount_search_is_an_or_with_the_text(client):
    """«1250» encuentra el importe y también el concepto que lo menciona."""
    headers, account, renta, _ventas = _company(client)
    _expense(client, headers, account, renta, "1250", "Renta de bodega")
    _expense(client, headers, account, renta, "300", "Factura 1250 de papelería")
    _expense(client, headers, account, renta, "999", "Otra cosa")

    assert _found(client, headers, "/api/expenses", "1250") == ["Factura 1250 de papelería", "Renta de bodega"]


def test_income_search_by_amount(client):
    headers, account, _renta, ventas = _company(client)
    _income(client, headers, account, ventas, "4500", "Venta de mostrador")
    _income(client, headers, account, ventas, "800", "Venta en línea")

    assert _found(client, headers, "/api/income", "$4,500.00") == ["Venta de mostrador"]


def test_search_finds_text_that_only_lives_in_notes(client):
    headers, account, renta, ventas = _company(client)
    _expense(client, headers, account, renta, "500", "Compra varia", notes="Pagado por Lupita en efectivo")
    _expense(client, headers, account, renta, "600", "Otra compra")
    _income(client, headers, account, ventas, "700", "Venta", notes="Evento de Lupita en el jardín")
    _income(client, headers, account, ventas, "900", "Venta sin nota")

    assert _found(client, headers, "/api/expenses", "lupita") == ["Compra varia"]
    assert _found(client, headers, "/api/income", "lupita") == ["Venta"]


def test_search_does_not_cross_companies(client):
    headers_a, account_a, renta_a, ventas_a = _company(client)
    _expense(client, headers_a, account_a, renta_a, "1250", "Renta A", notes="secreto compartido")
    _income(client, headers_a, account_a, ventas_a, "1250", "Venta A", notes="secreto compartido")

    headers_b, account_b, renta_b, _ventas_b = _company(client, email="otra@example.com", business="Otra Empresa")
    _expense(client, headers_b, account_b, renta_b, "77", "Renta B")

    for q in ("1250", "secreto"):
        assert _found(client, headers_b, "/api/expenses", q) == []
        assert _found(client, headers_b, "/api/income", q) == []
        assert client.get("/api/expenses/export", headers=headers_b, params={"q": q, "format": "csv"}).text.count(
            "Renta A"
        ) == 0


def _sheet(response):
    assert response.status_code == 200, response.text
    workbook = load_workbook(io.BytesIO(response.content))
    return list(workbook.active.iter_rows(values_only=True))


def test_export_honors_q_by_notes_and_amount(client):
    headers, account, renta, ventas = _company(client)
    _expense(client, headers, account, renta, "1250", "Renta de bodega")
    _expense(client, headers, account, renta, "500", "Compra varia", notes="para Lupita")
    _expense(client, headers, account, renta, "999", "Otra cosa")
    _income(client, headers, account, ventas, "4500", "Venta de mostrador")
    _income(client, headers, account, ventas, "800", "Venta en línea", notes="pedido de Lupita")

    def concepts(path, q):
        rows = _sheet(client.get(path, headers=headers, params={"q": q}))
        # Encabezado arriba y renglón de totales abajo.
        return sorted(row[1] for row in rows[1:-1])

    assert concepts("/api/expenses/export", "$1,250.00") == ["Renta de bodega"]
    assert concepts("/api/expenses/export", "lupita") == ["Compra varia"]
    assert concepts("/api/income/export", "4500") == ["Venta de mostrador"]
    assert concepts("/api/income/export", "lupita") == ["Venta en línea"]
