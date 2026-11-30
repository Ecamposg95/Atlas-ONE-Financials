"""R2·HU-13.b: el detalle de una operación dice de qué archivo y fila salió."""

from datetime import datetime

from tests.helpers import auth_headers, register
from tests.test_importacion_generico import EXPENSES_CSV
from tests.test_importacion_generico import _map as map_generic
from tests.test_importacion_generico import _setup as setup_generic
from tests.test_importacion_generico import _upload as upload_generic
from tests.test_importacion_toronja import _setup as setup_toronja
from tests.test_importacion_toronja import _upload as upload_toronja

MAPPING = {
    "fecha": "Fecha",
    "concepto": "Concepto",
    "monto": "Monto",
    "categoria": "Categoría",
    "cuenta": "Cuenta",
    "referencia": "Referencia",
}


def _provenance(client, headers, source_type, source_id, expect=200):
    response = client.get(
        "/api/imports/provenance", headers=headers, params={"source_type": source_type, "source_id": source_id}
    )
    assert response.status_code == expect, response.text
    return response.json()


def _import_expenses(client, ctx):
    headers = ctx["headers"]
    detail = upload_generic(client, headers, "EXPENSES", "gastos.csv", EXPENSES_CSV)
    map_generic(client, headers, detail["id"], MAPPING)
    confirmed = client.post(f"/api/imports/{detail['id']}/confirm", headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def test_imported_expense_shows_file_row_and_who(client):
    ctx = setup_generic(client)
    batch = _import_expenses(client, ctx)
    expenses = client.get("/api/expenses?limit=50", headers=ctx["headers"]).json()["items"]
    maria = next(e for e in expenses if e["description"] == "Sueldo María")

    prov = _provenance(client, ctx["headers"], "expense", maria["id"])
    assert prov["origin"] == "import"
    assert prov["source_label"] == "CSV"
    assert prov["filename"] == "gastos.csv"
    assert prov["batch_id"] == batch["id"]
    assert prov["row_numbers"] == [3]  # la fila 1 es el encabezado
    assert prov["row_count"] == 1
    # PostgreSQL serializa con "Z" y SQLite con "+00:00": se compara el instante.
    def _instant(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    assert _instant(prov["imported_at"]) == _instant(batch["confirmed_at"])
    assert prov["imported_by"] == "Dueño"


def test_manual_expense_is_captured_by_hand(client):
    headers = auth_headers(register(client, initial_cash="1000"))
    category = client.get("/api/categories?kind=EXPENSE", headers=headers).json()[0]
    created = client.post(
        "/api/expenses",
        headers=headers,
        json={"date": "2026-10-01", "description": "Papelería", "amount": "100", "category_id": category["id"]},
    )
    assert created.status_code == 201, created.text

    prov = _provenance(client, headers, "expense", created.json()["id"])
    assert prov["origin"] == "web"
    assert prov["filename"] is None
    assert prov["row_numbers"] == []
    assert prov["created_by"] == "Dueño"


def test_toronja_income_and_receivable_list_their_rows(client):
    ctx = setup_toronja(client)
    headers = ctx["headers"]
    detail = upload_toronja(client, headers)
    confirmed = client.post(f"/api/imports/{detail['id']}/confirm", headers=headers).json()
    rows = {row["payload"]["folio"]: row for row in confirmed["rows"]["items"]}

    morelos_cash_id = rows["1510260001"]["result_id"]
    prov = _provenance(client, headers, "income", morelos_cash_id)
    assert prov["origin"] == "import"
    assert prov["source_label"] == "Toronja"
    assert prov["filename"] == "ventas.xls"
    expected = sorted(r["row_number"] for r in rows.values() if r["result_id"] == morelos_cash_id)
    assert prov["row_numbers"] == expected
    assert prov["row_count"] == 2  # la venta agrupa dos tickets

    # El adeudo de una fila que también cobró algo sólo vive en payload["results"].
    mixed = rows["1510260007"]
    receivable_id = next(r["id"] for r in mixed["payload"]["results"] if r["type"] == "receivable")
    prov = _provenance(client, headers, "receivable", receivable_id)
    assert prov["origin"] == "import"
    assert mixed["row_number"] in prov["row_numbers"]


def test_provenance_is_tenant_isolated(client):
    ctx = setup_generic(client)
    _import_expenses(client, ctx)
    expense_id = client.get("/api/expenses?limit=1", headers=ctx["headers"]).json()["items"][0]["id"]

    other = auth_headers(register(client, email="otro@example.com", business="Otro"))
    error = _provenance(client, other, "expense", expense_id, expect=404)
    assert error["detail"] == "No encontramos esa operación."


def test_provenance_rejects_unknown_types(client):
    headers = auth_headers(register(client))
    _provenance(client, headers, "transfer", "x", expect=422)
