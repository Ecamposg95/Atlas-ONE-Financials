"""R2·HU-02.d y R2·HU-04.b: corregir un ingreso cobrado con motivo, uno por uno
o en lote, sin romper la contabilidad ni el mes cerrado."""

from datetime import date, timedelta
from decimal import Decimal

from tests.helpers import auth_headers, register

THIS_MONTH = date.today().replace(day=1)
LAST_MONTH = THIS_MONTH - timedelta(days=1)


def _setup(client):
    headers = auth_headers(register(client, initial_cash="50000"))
    categories = {c["name"]: c for c in client.get("/api/categories?kind=INCOME", headers=headers).json()}
    account = client.get("/api/accounts", headers=headers).json()[0]
    return headers, categories, account


def _income(client, headers, category, account, when=THIS_MONTH, status="PAID", amount="1160", tax_rate="0.16"):
    response = client.post(
        "/api/income",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": "Estudios de laboratorio",
            "amount": amount,
            "tax_rate": tax_rate,
            "category_id": category["id"],
            "financial_account_id": account["id"],
            "status": status,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _close_last_month(client, headers):
    response = client.post(
        "/api/periods/close", headers=headers, json={"year": LAST_MONTH.year, "month": LAST_MONTH.month}
    )
    assert response.status_code == 200, response.text


def _trial(client, headers):
    rows = client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]
    return {row["code"]: Decimal(str(row["balance"])) for row in rows}


def _bulk(client, headers, ids, changes, dry_run, reason="Clasificación de contabilidad"):
    return client.post(
        "/api/income/bulk-update",
        headers=headers,
        json={"ids": ids, "changes": changes, "reason": reason, "dry_run": dry_run},
    )


# --- R2·HU-02.d: corrección individual ---------------------------------------


def test_paid_income_reclassification_moves_the_base_and_cancel_undoes_it(client):
    headers, categories, account = _setup(client)
    income = _income(client, headers, categories["Ventas"], account)
    trial = _trial(client, headers)
    assert trial["4100"] == Decimal("1000.00")

    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"category_id": categories["Servicios"]["id"], "notes": "Era servicio", "reason": "Mal clasificado"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["category_id"] == categories["Servicios"]["id"]
    after = _trial(client, headers)
    # Sólo la base cambia de cuenta: el banco y el IVA quedan igual.
    assert after.get("4100", Decimal("0")) == Decimal("0")
    assert after["4200"] == trial.get("4200", Decimal("0")) + Decimal("1000.00")
    assert {code: value for code, value in after.items() if code not in ("4100", "4200")} == {
        code: value for code, value in trial.items() if code not in ("4100", "4200")
    }
    event = client.get(f"/api/income/{income['id']}/history", headers=headers).json()["items"][0]
    assert event["reason"] == "Mal clasificado"

    cancelled = client.post(f"/api/income/{income['id']}/cancel", headers=headers, json={"reason": "Duplicado"})
    assert cancelled.status_code == 200, cancelled.text
    final = _trial(client, headers)
    assert final.get("4100", Decimal("0")) == Decimal("0")
    assert final.get("4200", Decimal("0")) == trial.get("4200", Decimal("0"))


def test_paid_income_correction_requires_reason(client):
    headers, categories, account = _setup(client)
    income = _income(client, headers, categories["Ventas"], account, tax_rate="0", amount="800")
    for body in ({"tax_treatment": "EXEMPT"}, {"notes": "x"}, {"category_id": categories["Servicios"]["id"]}):
        response = client.patch(f"/api/income/{income['id']}", headers=headers, json=body)
        assert response.status_code == 400
        assert "motivo" in response.json()["detail"]
    ok = client.patch(
        f"/api/income/{income['id']}", headers=headers, json={"tax_treatment": "EXEMPT", "reason": "Exento"}
    )
    assert ok.status_code == 200 and ok.json()["tax_treatment"] == "EXEMPT"
    # El proyecto es analítico: no pide motivo.
    project = client.post("/api/projects", headers=headers, json={"name": "Etiqueta"}).json()
    tagged = client.patch(f"/api/income/{income['id']}", headers=headers, json={"project_id": project["id"]})
    assert tagged.status_code == 200


def test_paid_income_customer_can_be_corrected(client):
    headers, categories, account = _setup(client)
    income = _income(client, headers, categories["Ventas"], account)
    customer = client.post("/api/customers", headers=headers, json={"name": "Hospital Ángeles"})
    assert customer.status_code == 201, customer.text
    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"customer_id": customer.json()["id"], "reason": "Cliente correcto"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["customer_id"] == customer.json()["id"]


def test_paid_income_money_fields_stay_locked(client):
    headers, categories, account = _setup(client)
    income = _income(client, headers, categories["Ventas"], account)
    for body in (
        {"amount": "2000"},
        {"date": (THIS_MONTH + timedelta(days=1)).isoformat()},
        {"description": "Otro"},
        {"financial_account_id": account["id"]},
        {"tax_rate": "0"},
    ):
        response = client.patch(f"/api/income/{income['id']}", headers=headers, json={**body, "reason": "Intento"})
        assert response.status_code == 400
        assert "cancélalo" in response.json()["detail"]


def test_paid_income_in_closed_month_is_rejected(client):
    headers, categories, account = _setup(client)
    income = _income(client, headers, categories["Ventas"], account, when=LAST_MONTH)
    _close_last_month(client, headers)
    trial = _trial(client, headers)
    response = client.patch(
        f"/api/income/{income['id']}",
        headers=headers,
        json={"category_id": categories["Servicios"]["id"], "reason": "Mal clasificado"},
    )
    assert response.status_code == 400
    assert "está cerrado" in response.json()["detail"]
    assert _trial(client, headers) == trial


def test_cancelled_income_only_takes_a_project(client):
    headers, categories, account = _setup(client)
    income = _income(client, headers, categories["Ventas"], account, tax_rate="0", amount="800")
    client.post(f"/api/income/{income['id']}/cancel", headers=headers, json={"reason": "Duplicado"})
    response = client.patch(
        f"/api/income/{income['id']}", headers=headers, json={"tax_treatment": "EXEMPT", "reason": "Exento"}
    )
    assert response.status_code == 400


# --- R2·HU-04.b: corrección en lote ------------------------------------------


def test_bulk_preview_changes_nothing_and_apply_matches_it(client):
    headers, categories, account = _setup(client)
    ids = [
        _income(client, headers, categories["Ventas"], account, amount="500", tax_rate="0")["id"] for _ in range(3)
    ]
    trial = _trial(client, headers)
    changes = {"category_id": categories["Servicios"]["id"], "tax_treatment": "EXEMPT"}

    preview = _bulk(client, headers, ids, changes, dry_run=True)
    assert preview.status_code == 200, preview.text
    assert (preview.json()["updated"], preview.json()["rejected"]) == (3, 0)
    assert _trial(client, headers) == trial
    assert all(
        client.get(f"/api/income/{income_id}", headers=headers).json()["tax_treatment"] == "UNCLASSIFIED"
        for income_id in ids
    )
    assert client.get(f"/api/income/{ids[0]}/history", headers=headers).json()["total"] == 1

    applied = _bulk(client, headers, ids, changes, dry_run=False).json()
    assert applied["updated"] == 3
    after = _trial(client, headers)
    assert after["4200"] == trial.get("4200", Decimal("0")) + Decimal("1500.00")
    assert after.get("4100", Decimal("0")) == trial["4100"] - Decimal("1500.00")
    income = client.get(f"/api/income/{ids[0]}", headers=headers).json()
    assert (income["category_id"], income["tax_treatment"]) == (categories["Servicios"]["id"], "EXEMPT")
    event = client.get(f"/api/income/{ids[0]}/history", headers=headers).json()["items"][0]
    assert event["reason"] == "Clasificación de contabilidad"


def test_bulk_judges_each_income_on_its_own(client):
    headers, categories, account = _setup(client)
    ventas = categories["Ventas"]
    closed = _income(client, headers, ventas, account, when=LAST_MONTH, tax_rate="0")
    _close_last_month(client, headers)
    taxed = _income(client, headers, ventas, account)
    cancelled = _income(client, headers, ventas, account, tax_rate="0")
    client.post(f"/api/income/{cancelled['id']}/cancel", headers=headers, json={"reason": "Duplicado"})
    pending = _income(client, headers, ventas, account, tax_rate="0", status="PENDING")
    ok = _income(client, headers, ventas, account, tax_rate="0")
    already = _income(client, headers, ventas, account, tax_rate="0")
    client.patch(
        f"/api/income/{already['id']}", headers=headers, json={"tax_treatment": "EXEMPT", "reason": "Ya revisado"}
    )

    ids = [closed["id"], taxed["id"], cancelled["id"], pending["id"], ok["id"], already["id"], "no-existe"]
    result = _bulk(client, headers, ids, {"tax_treatment": "EXEMPT"}, dry_run=False).json()
    outcome = {item["id"]: item for item in result["items"]}
    assert outcome[ok["id"]]["outcome"] == "updated"
    assert outcome[pending["id"]]["outcome"] == "updated"
    assert outcome[already["id"]]["outcome"] == "unchanged"
    assert outcome[closed["id"]]["outcome"] == "rejected"
    assert "está cerrado" in outcome[closed["id"]]["detail"]
    assert outcome[taxed["id"]]["outcome"] == "rejected"
    assert "IVA" in outcome[taxed["id"]]["detail"]
    assert outcome[cancelled["id"]]["outcome"] == "rejected"
    assert outcome["no-existe"]["detail"] == "El ingreso no existe."
    assert (result["updated"], result["unchanged"], result["rejected"]) == (2, 1, 4)


def test_bulk_refuses_money_fields_missing_reason_and_other_companies(client):
    headers, categories, account = _setup(client)
    income = _income(client, headers, categories["Ventas"], account, tax_rate="0")
    assert _bulk(client, headers, [income["id"]], {"amount": "1"}, dry_run=True).status_code == 422
    assert _bulk(client, headers, [income["id"]], {"vendor_id": None}, dry_run=True).status_code == 422
    no_reason = _bulk(client, headers, [income["id"]], {"tax_treatment": "EXEMPT"}, dry_run=True, reason="")
    assert no_reason.status_code == 422
    assert _bulk(client, headers, [income["id"]], {}, dry_run=True).status_code == 400

    other = auth_headers(register(client, email="ajena@example.com", business="Otra"))
    foreign = _bulk(client, other, [income["id"]], {"tax_treatment": "EXEMPT"}, dry_run=False).json()
    assert foreign["rejected"] == 1
    assert client.get(f"/api/income/{income['id']}", headers=headers).json()["tax_treatment"] == "UNCLASSIFIED"


def test_viewer_cannot_bulk_update_income(client):
    body = register(client, initial_cash="1000")
    owner = auth_headers(body)
    client.post(
        "/api/organizations/current/members",
        headers=owner,
        json={"email": "consulta@lafe.mx", "name": "Consulta", "role": "VIEWER", "password": "supersegura123"},
    )
    viewer = auth_headers(client.post("/api/auth/login", json={"email": "consulta@lafe.mx", "password": "supersegura123"}).json())
    assert _bulk(client, viewer, ["x"], {"tax_treatment": "EXEMPT"}, dry_run=True).status_code == 403
