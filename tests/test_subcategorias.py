"""L3-5 (lote E1): subcategorías de un nivel con `categories.parent_id`."""

from datetime import date
from decimal import Decimal

from tests.helpers import auth_headers, register


def _company(client, email="dueno@example.com", business="Laboratorios La Fe"):
    body = register(client, email=email, business=business, initial_cash="100000")
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    return headers, account


def _create(client, headers, name, kind="EXPENSE", account_code=None, parent_id=None):
    payload = {"name": name, "kind": kind}
    if account_code is not None:
        payload["account_code"] = account_code
    if parent_id is not None:
        payload["parent_id"] = parent_id
    return client.post("/api/categories", headers=headers, json=payload)


def _expense(client, headers, category, account, amount, day=None):
    response = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": (day or date.today()).isoformat(),
            "description": f"Gasto {category['name']}",
            "amount": amount,
            "category_id": category["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _trial(client, headers):
    rows = client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]
    return {row["code"]: Decimal(str(row["debit"])) - Decimal(str(row["credit"])) for row in rows}


def _family(client, headers):
    """Laboratorio (5300) con dos hijas: una hereda la cuenta y otra elige 5400."""
    parent = _create(client, headers, "Laboratorio", account_code="5300").json()
    inherited = _create(client, headers, "Laboratorios de referencia", parent_id=parent["id"])
    assert inherited.status_code == 201, inherited.text
    own = _create(client, headers, "Reactivos", account_code="5400", parent_id=parent["id"])
    assert own.status_code == 201, own.text
    return parent, inherited.json(), own.json()


def test_child_inherits_the_parent_account_unless_another_is_chosen(client):
    headers, _ = _company(client)
    parent, inherited, own = _family(client, headers)

    assert inherited["parent_id"] == parent["id"]
    assert inherited["account_code"] == "5300"
    assert own["account_code"] == "5400"
    listed = {c["name"]: c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json()}
    assert listed["Laboratorios de referencia"]["parent_id"] == parent["id"]
    assert listed["Laboratorio"]["parent_id"] is None


def test_one_level_same_kind_and_not_itself(client):
    headers, _ = _company(client)
    parent, child, _ = _family(client, headers)

    grandchild = _create(client, headers, "Nieta", parent_id=child["id"])
    assert grandchild.status_code == 400
    assert "un solo nivel" in grandchild.json()["detail"]

    income_parent = _create(client, headers, "Estudios", kind="INCOME").json()
    mixed = _create(client, headers, "Mezcla", parent_id=income_parent["id"])
    assert mixed.status_code == 400
    assert "mismo tipo" in mixed.json()["detail"]

    itself = client.patch(f"/api/categories/{parent['id']}", headers=headers, json={"parent_id": parent["id"]})
    assert itself.status_code == 400
    assert "sí misma" in itself.json()["detail"]

    # Un padre con hijas no puede volverse hija.
    other = _create(client, headers, "Otro padre").json()
    nested = client.patch(f"/api/categories/{parent['id']}", headers=headers, json={"parent_id": other["id"]})
    assert nested.status_code == 400
    assert "tiene subcategorías" in nested.json()["detail"]

    # Moverla de padre y volverla de primer nivel.
    moved = client.patch(f"/api/categories/{child['id']}", headers=headers, json={"parent_id": other["id"]})
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_id"] == other["id"]
    top = client.patch(f"/api/categories/{child['id']}", headers=headers, json={"parent_id": None})
    assert top.json()["parent_id"] is None
    # Omitir parent_id no la mueve.
    renamed = client.patch(f"/api/categories/{own_id(client, headers)}", headers=headers, json={"name": "Reactivos y kits"})
    assert renamed.json()["parent_id"] == parent["id"]


def own_id(client, headers):
    items = client.get("/api/categories?kind=EXPENSE", headers=headers).json()
    return next(c["id"] for c in items if c["name"] == "Reactivos")


def test_parent_with_active_children_cannot_be_deactivated(client):
    headers, _ = _company(client)
    parent, inherited, own = _family(client, headers)

    refused = client.patch(f"/api/categories/{parent['id']}", headers=headers, json={"active": False})
    assert refused.status_code == 400
    detail = refused.json()["detail"]
    assert "subcategorías activas" in detail and "Laboratorios de referencia" in detail

    for child in (inherited, own):
        assert client.patch(f"/api/categories/{child['id']}", headers=headers, json={"active": False}).status_code == 200
    assert client.patch(f"/api/categories/{parent['id']}", headers=headers, json={"active": False}).status_code == 200

    # Con el padre desactivado, la hija no se reactiva ni se le agregan otras.
    back = client.patch(f"/api/categories/{own['id']}", headers=headers, json={"active": True})
    assert back.status_code == 400
    assert "actívala primero" in back.json()["detail"]
    new_child = _create(client, headers, "Otra", parent_id=parent["id"])
    assert new_child.status_code == 400


def test_filters_by_parent_include_children(client):
    headers, account = _company(client)
    parent, inherited, own = _family(client, headers)
    loose = _create(client, headers, "Papelería").json()
    _expense(client, headers, parent, account, "100")
    _expense(client, headers, inherited, account, "200")
    _expense(client, headers, own, account, "300")
    _expense(client, headers, loose, account, "999")

    by_parent = client.get(f"/api/expenses?category_id={parent['id']}", headers=headers).json()
    assert by_parent["total"] == 3
    assert sorted(Decimal(str(item["amount"])) for item in by_parent["items"]) == [
        Decimal("100"),
        Decimal("200"),
        Decimal("300"),
    ]
    # La hija sola sigue filtrando sólo lo suyo.
    by_child = client.get(f"/api/expenses?category_id={own['id']}", headers=headers).json()
    assert by_child["total"] == 1

    moves = client.get(f"/api/transactions?category_id={parent['id']}", headers=headers).json()
    assert moves["total"] == 3


def test_category_series_groups_by_parent_and_matches_the_trial_balance(client):
    headers, account = _company(client)
    parent, inherited, own = _family(client, headers)
    loose = _create(client, headers, "Papelería", account_code="5100").json()
    _expense(client, headers, parent, account, "100")
    _expense(client, headers, inherited, account, "200")
    _expense(client, headers, own, account, "300")
    _expense(client, headers, loose, account, "50")
    month = date.today().strftime("%Y-%m")

    body = client.get("/api/reports/category-series?months=2", headers=headers).json()
    assert "Laboratorios de referencia" not in body["categories"]
    current = next(p for p in body["points"] if p["month"] == month)
    lab = Decimal(str(current["Laboratorio"]))

    # Cuadra con la balanza: 5300 (padre y la hija que hereda) más 5400 (la que eligió otra).
    trial = _trial(client, headers)
    assert lab == trial["5300"] + trial["5400"] == Decimal("600")
    assert Decimal(str(current["Papelería"])) == Decimal("50")

    detail = client.get(f"/api/reports/category-series?months=2&parent_id={parent['id']}", headers=headers).json()
    assert sorted(detail["categories"]) == ["Laboratorio", "Laboratorios de referencia", "Reactivos"]
    point = next(p for p in detail["points"] if p["month"] == month)
    assert Decimal(str(point["Reactivos"])) == trial["5400"]
    assert sum(Decimal(str(point[name])) for name in detail["categories"]) == lab


def test_tenant_isolation(client):
    headers_a, _ = _company(client)
    parent_a, _, _ = _family(client, headers_a)
    headers_b, account_b = _company(client, email="otra@example.com", business="Otra")

    stolen = _create(client, headers_b, "Ajena", parent_id=parent_a["id"])
    assert stolen.status_code == 400
    assert "no existe" in stolen.json()["detail"]

    mine = _create(client, headers_b, "Mía").json()
    moved = client.patch(f"/api/categories/{mine['id']}", headers=headers_b, json={"parent_id": parent_a["id"]})
    assert moved.status_code == 400

    _expense(client, headers_b, mine, account_b, "10")
    leaked = client.get(f"/api/expenses?category_id={parent_a['id']}", headers=headers_b).json()
    assert leaked["total"] == 0
    series = client.get(f"/api/reports/category-series?months=2&parent_id={parent_a['id']}", headers=headers_b).json()
    assert series["categories"] == []


def test_moving_parent_is_in_the_history(client):
    headers, _ = _company(client)
    parent, child, _ = _family(client, headers)
    client.patch(f"/api/categories/{child['id']}", headers=headers, json={"parent_id": None})
    history = client.get(
        "/api/history", headers=headers, params={"entity_type": "category", "entity_id": child["id"]}
    )
    assert history.status_code == 200, history.text
    assert "Categoría padre" in history.text and "Laboratorio" in history.text


def test_inicio_suma_las_subcategorias_en_su_categoria(client):
    headers, account = _company(client)
    parent, inherited, own = _family(client, headers)
    _expense(client, headers, parent, account, "100.00")
    _expense(client, headers, inherited, account, "200.00")
    _expense(client, headers, own, account, "300.00")

    summary = client.get("/api/dashboard/summary", headers=headers).json()
    by_category = {row["category"]: Decimal(str(row["amount"])) for row in summary["expense_categories"]}
    assert "Laboratorios de referencia" not in by_category and "Reactivos" not in by_category
    # Sin IVA, igual que el estado de resultados: 600 / 1.16.
    total = sum(
        Decimal(client.get(f"/api/expenses/{e['id']}", headers=headers).json()["subtotal"])
        for e in client.get("/api/expenses", headers=headers).json()["items"]
    )
    assert by_category["Laboratorio"] == total

    flow = client.get("/api/dashboard/cash-flow", headers=headers).json()
    top = {row["category"]: Decimal(str(row["amount"])) for row in flow["points"][-1]["top_expense_categories"]}
    assert top["Laboratorio"] == total
