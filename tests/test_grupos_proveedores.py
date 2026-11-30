"""R2·HU-08: varios proveedores a la vez, grupos de proveedores y la vista de
"Laboratorios de referencia" (totales por laboratorio, periodo y sucursal)."""

import io
from decimal import Decimal

from openpyxl import load_workbook

from tests.helpers import auth_headers, register

LABS = "Laboratorios de referencia"


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="50000"))
    category = next(
        c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json() if c["name"] == "Renta"
    )
    return headers, category


def _vendor(client, headers, name, group=None):
    payload = {"name": name}
    if group is not None:
        payload["group_name"] = group
    response = client.post("/api/vendors", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _expense(client, headers, category, vendor, amount, day="2026-11-10", unit=None, status="PENDING"):
    payload = {
        "date": day,
        "description": f"Estudios {vendor['name']}",
        "amount": amount,
        "category_id": category["id"],
        "vendor_id": vendor["id"],
        "status": status,
    }
    if unit:
        payload["business_unit_id"] = unit
    response = client.post("/api/expenses", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _payable(client, headers, category, vendor, amount, day="2026-11-12", unit=None):
    payload = {
        "vendor_id": vendor["id"],
        "description": f"Factura {vendor['name']}",
        "amount": amount,
        "date": day,
        "due_date": "2026-12-31",
        "category_id": category["id"],
    }
    if unit:
        payload["business_unit_id"] = unit
    response = client.post("/api/payables", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------ HU-08.a


def test_expenses_filter_by_several_vendors(client):
    headers, category = _setup(client)
    a, b, c = (_vendor(client, headers, name) for name in ("Ana", "Beto", "Caro"))
    _expense(client, headers, category, a, "100")
    _expense(client, headers, category, b, "200")
    _expense(client, headers, category, c, "400")

    page = client.get(
        "/api/expenses", headers=headers, params=[("vendor_id", a["id"]), ("vendor_id", b["id"])]
    ).json()
    assert page["total"] == 2
    assert {item["vendor_id"] for item in page["items"]} == {a["id"], b["id"]}
    assert Decimal(str(page["total_amount"])) == Decimal("300")

    # Uno solo sigue funcionando, por `vendor_id` y por el `contact` de siempre.
    assert client.get("/api/expenses", headers=headers, params={"vendor_id": c["id"]}).json()["total"] == 1
    assert client.get("/api/expenses", headers=headers, params={"contact": c["id"]}).json()["total"] == 1
    # `contact` y `vendor_id` se suman.
    both = client.get(
        "/api/expenses", headers=headers, params=[("contact", c["id"]), ("vendor_id", a["id"])]
    ).json()
    assert both["total"] == 2


def test_expense_export_honors_several_vendors(client):
    headers, category = _setup(client)
    a, b, c = (_vendor(client, headers, name) for name in ("Ana", "Beto", "Caro"))
    _expense(client, headers, category, a, "100")
    _expense(client, headers, category, b, "200")
    _expense(client, headers, category, c, "400")

    response = client.get(
        "/api/expenses/export",
        headers=headers,
        params=[("vendor_id", a["id"]), ("vendor_id", b["id"]), ("format", "xlsx")],
    )
    assert response.status_code == 200, response.text
    sheet = load_workbook(io.BytesIO(response.content)).active
    vendors = {row[6] for row in sheet.iter_rows(min_row=2, values_only=True) if row[0] not in ("Total",)}
    assert vendors == {"Ana", "Beto"}
    total_row = [row for row in sheet.iter_rows(min_row=2, values_only=True) if row[0] == "Total"][0]
    assert Decimal(str(total_row[14])) == Decimal("300")


def test_payables_filter_by_several_vendors(client):
    headers, category = _setup(client)
    a, b, c = (_vendor(client, headers, name) for name in ("Ana", "Beto", "Caro"))
    _payable(client, headers, category, a, "100")
    _payable(client, headers, category, b, "200")
    _payable(client, headers, category, c, "400")

    page = client.get(
        "/api/payables", headers=headers, params=[("vendor_id", a["id"]), ("vendor_id", b["id"])]
    ).json()
    assert page["total"] == 2
    assert Decimal(str(page["total_amount"])) == Decimal("300")
    single = client.get("/api/payables", headers=headers, params={"vendor_id": c["id"]}).json()
    assert single["total"] == 1


def test_too_many_vendors_is_rejected_in_spanish(client):
    headers, _ = _setup(client)
    params = [("vendor_id", f"id-{n}") for n in range(101)]
    response = client.get("/api/expenses", headers=headers, params=params)
    assert response.status_code == 400
    assert "máximo" in response.json()["detail"]


# ------------------------------------------------------------ HU-08.b


def test_group_is_saved_normalized_and_listed(client):
    headers, _ = _setup(client)
    first = _vendor(client, headers, "Biomédica", LABS)
    assert first["group_name"] == LABS
    # Otra escritura del mismo grupo se une al existente.
    second = _vendor(client, headers, "Chopo", "  laboratorios   DE referencia ")
    assert second["group_name"] == LABS
    _vendor(client, headers, "Papelería")

    groups = client.get("/api/vendor-groups", headers=headers).json()
    assert groups == [{"name": LABS, "vendor_count": 2}]

    # Vaciarlo lo saca del grupo, y queda en la bitácora.
    cleared = client.patch(f"/api/vendors/{second['id']}", headers=headers, json={"group_name": ""})
    assert cleared.status_code == 200
    assert cleared.json()["group_name"] is None
    history = client.get(
        "/api/history", headers=headers, params={"entity_type": "vendor", "entity_id": second["id"]}
    )
    assert history.status_code == 200, history.text
    events = history.json()["items"]
    fields = {change["field"] for event in events for change in event["changes"]}
    assert "group_name" in fields


def test_filter_expenses_and_payables_by_group(client):
    headers, category = _setup(client)
    lab1 = _vendor(client, headers, "Biomédica", LABS)
    lab2 = _vendor(client, headers, "Chopo", LABS)
    other = _vendor(client, headers, "Papelería")
    _expense(client, headers, category, lab1, "1000")
    _expense(client, headers, category, lab2, "500")
    _expense(client, headers, category, other, "50")
    _payable(client, headers, category, lab1, "300")
    _payable(client, headers, category, other, "70")

    expenses = client.get("/api/expenses", headers=headers, params={"vendor_group": LABS}).json()
    assert expenses["total"] == 2
    assert Decimal(str(expenses["total_amount"])) == Decimal("1500")
    # Insensible a mayúsculas.
    assert client.get("/api/expenses", headers=headers, params={"vendor_group": LABS.upper()}).json()["total"] == 2

    payables = client.get("/api/payables", headers=headers, params={"vendor_group": LABS}).json()
    assert payables["total"] == 1

    export = client.get(
        "/api/expenses/export", headers=headers, params={"vendor_group": LABS, "format": "csv"}
    )
    assert export.status_code == 200
    assert "Biomédica" in export.text and "Papelería" not in export.text


def test_reference_labs_summary_counts_each_purchase_once(client):
    headers, category = _setup(client)
    unit = client.post("/api/business-units", headers=headers, json={"name": "Morelos"}).json()
    other_unit = client.post("/api/business-units", headers=headers, json={"name": "Villas"}).json()
    lab1 = _vendor(client, headers, "Biomédica", LABS)
    lab2 = _vendor(client, headers, "Chopo", LABS)
    idle = _vendor(client, headers, "Olarte", LABS)
    other = _vendor(client, headers, "Papelería")
    account = client.get("/api/accounts", headers=headers).json()[0]

    _expense(client, headers, category, lab1, "1000", unit=unit["id"])
    _expense(client, headers, category, lab1, "250", unit=unit["id"])
    _expense(client, headers, category, lab2, "500", unit=other_unit["id"])
    _expense(client, headers, category, other, "50", unit=unit["id"])
    _expense(client, headers, category, lab1, "999", day="2026-10-31", unit=unit["id"])  # fuera del periodo
    cancelled = _expense(client, headers, category, lab1, "777", unit=unit["id"])
    assert client.post(
        f"/api/expenses/{cancelled['id']}/cancel", headers=headers, json={"reason": "duplicado"}
    ).status_code == 200
    payable = _payable(client, headers, category, lab1, "300", unit=unit["id"])
    # Pagar una cuenta por pagar no la vuelve a sumar.
    paid = client.post(
        f"/api/payables/{payable['id']}/pay",
        headers=headers,
        json={"amount": "100", "financial_account_id": account["id"], "date": "2026-11-15"},
    )
    assert paid.status_code == 200, paid.text

    params = {"group": LABS, "start": "2026-11-01", "end": "2026-11-30"}
    summary = client.get("/api/vendor-groups/summary", headers=headers, params=params).json()
    lines = {line["name"]: line for line in summary["items"]}
    assert set(lines) == {"Biomédica", "Chopo", "Olarte"}
    assert Decimal(lines["Biomédica"]["expenses_total"]) == Decimal("1250")
    assert lines["Biomédica"]["expenses_count"] == 2
    assert Decimal(lines["Biomédica"]["payables_total"]) == Decimal("300")
    assert Decimal(lines["Biomédica"]["payables_balance"]) == Decimal("200")
    assert Decimal(lines["Biomédica"]["total"]) == Decimal("1550")
    assert Decimal(lines["Olarte"]["total"]) == Decimal("0")
    assert lines["Olarte"]["vendor_id"] == idle["id"]
    assert Decimal(summary["totals"]["total"]) == Decimal("2050")
    # Primero el que más se llevó.
    assert summary["items"][0]["name"] == "Biomédica"

    by_unit = client.get(
        "/api/vendor-groups/summary", headers=headers, params={**params, "business_unit_id": unit["id"]}
    ).json()
    assert by_unit["business_unit_name"] == "Morelos"
    assert Decimal(by_unit["totals"]["total"]) == Decimal("1550")
    assert Decimal({line["name"]: line for line in by_unit["items"]}["Chopo"]["total"]) == Decimal("0")

    # Lo mismo que la lista filtrada: la vista y la lista cuadran.
    listed = client.get(
        "/api/expenses",
        headers=headers,
        params={"vendor_group": LABS, "start": "2026-11-01", "end": "2026-11-30"},
    ).json()
    assert Decimal(str(listed["total_amount"])) == Decimal(summary["totals"]["expenses_total"])


def test_summary_validates_period(client):
    headers, _ = _setup(client)
    bad = client.get(
        "/api/vendor-groups/summary",
        headers=headers,
        params={"group": LABS, "start": "2026-11-30", "end": "2026-11-01"},
    )
    assert bad.status_code == 400
    default = client.get("/api/vendor-groups/summary", headers=headers, params={"group": LABS})
    assert default.status_code == 200
    body = default.json()
    assert body["start"].endswith("-01")
    assert body["items"] == []


def test_groups_and_filters_are_tenant_scoped(client):
    headers_a, category_a = _setup(client, "a@example.com")
    headers_b, category_b = _setup(client, "b@example.com")
    lab_a = _vendor(client, headers_a, "Biomédica A", LABS)
    lab_b = _vendor(client, headers_b, "Biomédica B", LABS)
    _expense(client, headers_a, category_a, lab_a, "1000")
    _expense(client, headers_b, category_b, lab_b, "5")
    _payable(client, headers_b, category_b, lab_b, "7")

    assert client.get("/api/vendor-groups", headers=headers_a).json() == [{"name": LABS, "vendor_count": 1}]
    summary = client.get(
        "/api/vendor-groups/summary",
        headers=headers_a,
        params={"group": LABS, "start": "2026-11-01", "end": "2026-11-30"},
    ).json()
    assert [line["name"] for line in summary["items"]] == ["Biomédica A"]
    assert Decimal(summary["totals"]["total"]) == Decimal("1000")

    # El grupo de la otra empresa no trae sus gastos; su proveedor tampoco.
    assert client.get("/api/expenses", headers=headers_a, params={"vendor_group": LABS}).json()["total"] == 1
    assert client.get("/api/expenses", headers=headers_a, params={"vendor_id": lab_b["id"]}).json()["total"] == 0
    assert client.get("/api/payables", headers=headers_a, params={"vendor_id": lab_b["id"]}).json()["total"] == 0
    assert client.get("/api/payables", headers=headers_a, params={"vendor_group": LABS}).json()["total"] == 0
    # La sucursal de otra empresa no existe aquí.
    foreign_unit = client.post("/api/business-units", headers=headers_b, json={"name": "Ajena"}).json()
    response = client.get(
        "/api/vendor-groups/summary",
        headers=headers_a,
        params={"group": LABS, "business_unit_id": foreign_unit["id"]},
    )
    assert response.status_code == 404
