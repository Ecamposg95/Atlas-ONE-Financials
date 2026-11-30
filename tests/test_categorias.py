"""HU-15.a: alta y edición de categorías desde la app, con bitácora."""

from decimal import Decimal

from tests.helpers import auth_headers, register


def _company(client, email="dueno@example.com", business="Laboratorios La Fe"):
    body = register(client, email=email, business=business, initial_cash="10000")
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    return headers, account


def _teammate(client, owner_headers, email, role):
    response = client.post(
        "/api/organizations/current/members",
        headers=owner_headers,
        json={"email": email, "name": "Equipo", "role": role, "password": "supersegura123"},
    )
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "supersegura123"}).json()
    return auth_headers(login)


def _create(client, headers, name, kind="EXPENSE", account_code=None):
    payload = {"name": name, "kind": kind}
    if account_code is not None:
        payload["account_code"] = account_code
    return client.post("/api/categories", headers=headers, json=payload)


def _by_name(client, headers, kind, name, include_inactive=False):
    params = {"kind": kind}
    if include_inactive:
        params["include_inactive"] = "true"
    items = client.get("/api/categories", headers=headers, params=params).json()
    return next((c for c in items if c["name"] == name), None)


def _expense(client, headers, category, account=None, status="PAID", amount="1160"):
    payload = {
        "date": "2026-11-02",
        "description": "Reactivos",
        "amount": amount,
        "category_id": category["id"],
        "status": status,
    }
    if account:
        payload["financial_account_id"] = account["id"]
    return client.post("/api/expenses", headers=headers, json=payload)


def _trial(client, headers):
    rows = client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]
    return {row["code"]: (str(row["debit"]), str(row["credit"])) for row in rows}


def test_create_expense_and_income_categories(client):
    headers, _ = _company(client)

    expense = _create(client, headers, "Reactivos", account_code="5100")
    assert expense.status_code == 201, expense.text
    body = expense.json()
    assert body["kind"] == "EXPENSE"
    assert body["account_code"] == "5100"
    assert body["active"] is True
    assert body["in_use"] is False

    income = _create(client, headers, "Estudios a domicilio", kind="INCOME", account_code="4200")
    assert income.status_code == 201, income.text

    # Aparece en la lista que alimenta la captura.
    assert _by_name(client, headers, "EXPENSE", "Reactivos") is not None
    assert _by_name(client, headers, "INCOME", "Estudios a domicilio") is not None


def test_without_account_uses_the_generic_account_of_its_kind(client):
    headers, _ = _company(client)
    assert _create(client, headers, "Papelería").json()["account_code"] == "5100"
    assert _create(client, headers, "Convenios", kind="INCOME").json()["account_code"] == "4100"


def test_account_must_match_the_kind(client):
    headers, _ = _company(client)
    # Un gasto no puede registrarse en una cuenta de ingresos, ni en la mayor,
    # ni en la depreciación (sólo llega desde activos fijos), ni en una que no existe.
    for code in ("4100", "5000", "5800", "1100", "9999"):
        response = _create(client, headers, f"Prueba {code}", account_code=code)
        assert response.status_code == 400, code
        assert "cuenta" in response.json()["detail"]
    assert _create(client, headers, "Ventas en línea", kind="INCOME", account_code="5100").status_code == 400

    accounts = client.get("/api/categories/accounts", headers=headers, params={"kind": "EXPENSE"}).json()
    codes = {account["code"] for account in accounts}
    assert "5300" in codes and "5100" in codes
    assert not codes & {"5000", "5800", "4100"}
    assert next(a for a in accounts if a["code"] == "5100")["default"] is True


def test_name_is_unique_per_kind_ignoring_case_and_accents(client):
    headers, _ = _company(client)
    duplicate = _create(client, headers, "  renta ")
    assert duplicate.status_code == 400
    assert "Ya existe" in duplicate.json()["detail"]
    assert _create(client, headers, "VIATICOS").status_code == 400  # existe "Viáticos"

    # El mismo nombre en la otra clase sí se permite ("Servicios" existe en ambas).
    assert _create(client, headers, "Renta", kind="INCOME").status_code == 201

    # Renombrar a un nombre tomado también se rechaza.
    papeleria = _create(client, headers, "Papelería").json()
    response = client.patch(f"/api/categories/{papeleria['id']}", headers=headers, json={"name": "MARKETING"})
    assert response.status_code == 400


def test_names_reserved_by_modules_are_not_taken(client):
    headers, _ = _company(client)
    response = _create(client, headers, "comisiones de terminal")
    assert response.status_code == 400
    assert "Atlas Financials" in response.json()["detail"]


def test_rename_and_deactivate_and_reactivate(client):
    headers, _ = _company(client)
    created = _create(client, headers, "Papeleria").json()

    renamed = client.patch(f"/api/categories/{created['id']}", headers=headers, json={"name": "Papelería"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Papelería"

    off = client.patch(f"/api/categories/{created['id']}", headers=headers, json={"active": False})
    assert off.status_code == 200
    assert off.json()["active"] is False
    # No se ofrece al capturar, pero sigue en la lista completa (historial y filtros).
    assert _by_name(client, headers, "EXPENSE", "Papelería") is None
    assert _by_name(client, headers, "EXPENSE", "Papelería", include_inactive=True)["active"] is False

    on = client.patch(f"/api/categories/{created['id']}", headers=headers, json={"active": True})
    assert on.json()["active"] is True
    assert _by_name(client, headers, "EXPENSE", "Papelería") is not None


def test_deactivated_category_is_not_accepted_for_capture_but_keeps_history(client):
    headers, account = _company(client)
    category = _create(client, headers, "Reactivos").json()
    paid = _expense(client, headers, category, account)
    assert paid.status_code == 201, paid.text
    pending = _expense(client, headers, category, status="PENDING", amount="500")
    assert pending.status_code == 201, pending.text

    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"active": False})

    rejected = _expense(client, headers, category, account)
    assert rejected.status_code == 400
    # Lo ya registrado sigue igual y conserva su categoría.
    listed = client.get(f"/api/expenses/{paid.json()['id']}", headers=headers).json()
    assert listed["category_id"] == category["id"]
    # Y lo pendiente se puede pagar: la categoría era válida al capturarlo.
    pay = client.post(
        f"/api/expenses/{pending.json()['id']}/pay",
        headers=headers,
        json={"financial_account_id": account["id"], "date": "2026-11-03"},
    )
    assert pay.status_code == 200, pay.text
    assert pay.json()["status"] == "PAID"


def test_account_changes_only_while_the_category_has_no_operations(client):
    headers, account = _company(client)
    category = _create(client, headers, "Reactivos").json()

    moved = client.patch(f"/api/categories/{category['id']}", headers=headers, json={"account_code": "5700"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["account_code"] == "5700"

    assert _expense(client, headers, category, account).status_code == 201
    before = _trial(client, headers)

    blocked = client.patch(f"/api/categories/{category['id']}", headers=headers, json={"account_code": "5100"})
    assert blocked.status_code == 400
    assert "operaciones" in blocked.json()["detail"]
    # Renombrar y desactivar no tocan el libro.
    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"name": "Insumos de laboratorio"})
    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"active": False})
    assert _trial(client, headers) == before
    assert Decimal(before["5700"][0]) == Decimal("1160")

    listed = _by_name(client, headers, "EXPENSE", "Insumos de laboratorio", include_inactive=True)
    assert listed["in_use"] is True
    assert listed["account_code"] == "5700"


def test_module_categories_cannot_be_renamed_or_deactivated(client, db):
    headers, _ = _company(client)
    from app.services.categories import ensure_system_category

    org_id = headers["X-Organization-ID"]
    category = ensure_system_category(db, org_id, "Comisiones de terminal", "EXPENSE", "5700")
    db.commit()

    rename = client.patch(f"/api/categories/{category.id}", headers=headers, json={"name": "Comisiones"})
    assert rename.status_code == 400
    off = client.patch(f"/api/categories/{category.id}", headers=headers, json={"active": False})
    assert off.status_code == 400
    listed = _by_name(client, headers, "EXPENSE", "Comisiones de terminal", include_inactive=True)
    assert listed["module"] is True


def test_module_constants_match_the_modules():
    from app.domains.cash_cuts.service import SHORTAGE_CATEGORY, SURPLUS_CATEGORY
    from app.domains.financial_accounts.settlements import FEE_CATEGORY
    from app.services.categories import MODULE_CATEGORIES

    expected = {(kind, name) for name, kind, _code in (SHORTAGE_CATEGORY, SURPLUS_CATEGORY, FEE_CATEGORY)}
    assert set(MODULE_CATEGORIES) == expected


def test_cannot_deactivate_while_an_active_recurring_rule_uses_it(client):
    headers, _ = _company(client)
    category = _create(client, headers, "Mantenimiento").json()
    rule = client.post(
        "/api/recurring",
        headers=headers,
        json={
            "kind": "EXPENSE",
            "description": "Mantenimiento mensual",
            "amount": "1000",
            "category_id": category["id"],
            "day_of_month": 5,
        },
    )
    assert rule.status_code == 201, rule.text
    response = client.patch(f"/api/categories/{category['id']}", headers=headers, json={"active": False})
    assert response.status_code == 400
    assert "recurrentes" in response.json()["detail"]


def test_roles(client):
    owner, _ = _company(client)
    accountant = _teammate(client, owner, "contador@example.com", "ACCOUNTANT")
    admin = _teammate(client, owner, "admin@example.com", "ADMIN")
    member = _teammate(client, owner, "captura@example.com", "MEMBER")
    viewer = _teammate(client, owner, "mira@example.com", "VIEWER")

    assert _create(client, accountant, "Reactivos").status_code == 201
    assert _create(client, admin, "Papelería").status_code == 201
    assert _create(client, member, "Limpieza").status_code == 403
    assert _create(client, viewer, "Limpieza").status_code == 403

    renta = _by_name(client, member, "EXPENSE", "Renta")
    assert client.patch(f"/api/categories/{renta['id']}", headers=member, json={"name": "Alquiler"}).status_code == 403
    # Todos pueden leer la lista.
    assert client.get("/api/categories", headers=viewer).status_code == 200


def test_tenant_isolation(client):
    headers_a, _ = _company(client)
    headers_b, _ = _company(client, email="otro@example.com", business="Otra Empresa")
    mine = _create(client, headers_a, "Reactivos").json()

    response = client.patch(f"/api/categories/{mine['id']}", headers=headers_b, json={"name": "Robada"})
    assert response.status_code == 404
    assert _by_name(client, headers_b, "EXPENSE", "Reactivos", include_inactive=True) is None
    # El nombre es único por empresa, no global.
    assert _create(client, headers_b, "Reactivos").status_code == 201
    # El historial de B no ve la categoría de A.
    page = client.get("/api/history", headers=headers_b, params={"entity_id": mine["id"]}).json()
    assert page["total"] == 0


def test_every_change_is_in_the_audit_log(client):
    headers, _ = _company(client)
    category = _create(client, headers, "Reactivos").json()
    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"name": "Insumos"})
    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"account_code": "5700"})
    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"active": False})
    # Un PATCH sin cambios reales no deja rastro.
    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"active": False})

    page = client.get(
        "/api/history", headers=headers, params={"entity_type": "category", "entity_id": category["id"]}
    ).json()
    assert page["total"] == 4
    events = list(reversed(page["items"]))
    assert events[0]["action"] == "CREATE"
    assert events[0]["entity_label"] == "Insumos"
    changes = [{c["field"]: c for c in event["changes"]} for event in events]
    assert changes[0]["name"]["new"] == "Reactivos"
    assert changes[1]["name"]["old"] == "Reactivos" and changes[1]["name"]["new"] == "Insumos"
    assert changes[1]["name"]["label"] == "Nombre"
    assert changes[2]["account_code"]["old"] == "5100" and changes[2]["account_code"]["new"] == "5700"
    assert changes[3]["active"]["old"] is True and changes[3]["active"]["new"] is False


def test_editing_an_operation_keeps_its_deactivated_category(client):
    headers, _ = _company(client)
    category = _create(client, headers, "Reactivos").json()
    other = _create(client, headers, "Papelería").json()
    pending = _expense(client, headers, category, status="PENDING").json()
    client.patch(f"/api/categories/{category['id']}", headers=headers, json={"active": False})

    # Reenviar la misma categoría (desactivada) con otro cambio no se rechaza…
    same = client.patch(
        f"/api/expenses/{pending['id']}",
        headers=headers,
        json={"category_id": category["id"], "notes": "Pedido de noviembre"},
    )
    assert same.status_code == 200, same.text
    # …pero pasarse a otra desactivada sí.
    client.patch(f"/api/categories/{other['id']}", headers=headers, json={"active": False})
    moved = client.patch(f"/api/expenses/{pending['id']}", headers=headers, json={"category_id": other["id"]})
    assert moved.status_code == 400
