"""Tratamiento de IVA de las ventas importadas de Toronja (R2·REQ-05.a).

Las ventas de Toronja se registran a tasa 0. Mientras contabilidad no decida,
quedan sin clasificar; el ajuste sólo aplica a lo que se importa después.
"""

from tests.test_importacion_toronja import _setup, _upload

SETTINGS_URL = "/api/organizations/current/import-settings"


def _confirm(client, headers):
    detail = _upload(client, headers)
    response = client.post(f"/api/imports/{detail['id']}/confirm", headers=headers)
    assert response.status_code == 200, response.text


def _incomes(client, headers):
    return client.get("/api/income?limit=100", headers=headers).json()["items"]


def _set_treatment(client, headers, value):
    return client.patch(SETTINGS_URL, headers=headers, json={"toronja": {"income_tax_treatment": value}})


def test_default_keeps_imported_sales_unclassified(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    assert client.get(SETTINGS_URL, headers=headers).json()["toronja"]["income_tax_treatment"] == "UNCLASSIFIED"
    _confirm(client, headers)
    incomes = _incomes(client, headers)
    assert incomes
    assert {income["tax_treatment"] for income in incomes} == {"UNCLASSIFIED"}


def test_exempt_setting_applies_to_imported_sales(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    response = _set_treatment(client, headers, "EXEMPT")
    assert response.status_code == 200, response.text
    assert response.json()["toronja"]["income_tax_treatment"] == "EXEMPT"
    # Cambiar el tratamiento no borra las cuentas ya configuradas.
    assert response.json()["toronja"]["bank_account_id"] == ctx["bank"]["id"]
    _confirm(client, headers)
    incomes = _incomes(client, headers)
    assert len(incomes) == 7
    assert {income["tax_treatment"] for income in incomes} == {"EXEMPT"}
    assert all(float(income["tax_amount"]) == 0 for income in incomes)


def test_invalid_treatment_is_rejected(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    for value in ("TAXED", "EXENTO", 16):
        response = _set_treatment(client, headers, value)
        assert response.status_code == 422, (value, response.text)
    assert client.get(SETTINGS_URL, headers=headers).json()["toronja"]["income_tax_treatment"] == "UNCLASSIFIED"


def test_null_goes_back_to_unclassified(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    assert _set_treatment(client, headers, "ZERO_RATED").status_code == 200
    response = _set_treatment(client, headers, None)
    assert response.status_code == 200
    assert response.json()["toronja"]["income_tax_treatment"] == "UNCLASSIFIED"


def test_setting_does_not_touch_existing_incomes(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    _confirm(client, headers)
    before = {income["id"]: income["tax_treatment"] for income in _incomes(client, headers)}
    assert set(before.values()) == {"UNCLASSIFIED"}

    assert _set_treatment(client, headers, "NOT_OBJECT").status_code == 200

    after = {income["id"]: income["tax_treatment"] for income in _incomes(client, headers)}
    assert after == before


def test_changing_the_treatment_is_logged(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    assert _set_treatment(client, headers, "EXEMPT").status_code == 200
    # Repetir el mismo valor no ensucia la bitácora.
    assert _set_treatment(client, headers, "EXEMPT").status_code == 200
    events = client.get("/api/history", headers=headers, params={"entity_type": "import_settings"}).json()["items"]
    assert len(events) == 1
    assert events[0]["entity_label"] == "Importación de ventas de Toronja"
    change = next(c for c in events[0]["changes"] if c["field"] == "income_tax_treatment")
    assert (change["old"], change["new"], change["kind"]) == ("UNCLASSIFIED", "EXEMPT", "treatment")
