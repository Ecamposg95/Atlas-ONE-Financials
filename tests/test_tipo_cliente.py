"""R2·HU-18.a: el cliente es Particular (persona física) o Empresa (persona
moral); el tipo se guarda, cuadra con el RFC y queda en la bitácora."""

import importlib.util
from pathlib import Path

from sqlalchemy import text

from tests.helpers import auth_headers, register

RFC_MORAL = "ABC010101AB1"  # 12 caracteres
RFC_FISICA = "ABCD010101AB1"  # 13 caracteres


def _headers(client, email="dueno@example.com"):
    return auth_headers(register(client, email=email))


def _customer(client, headers, **fields):
    return client.post("/api/customers", headers=headers, json={"name": "Cliente", **fields})


def test_type_is_saved_and_returned(client):
    headers = _headers(client)
    company = _customer(client, headers, name="Hospital Ángeles", person_type="COMPANY", tax_id=RFC_MORAL)
    assert company.status_code == 201, company.text
    assert company.json()["person_type"] == "COMPANY"
    person = _customer(client, headers, name="María", person_type="INDIVIDUAL")
    assert person.json()["person_type"] == "INDIVIDUAL"

    listed = {item["name"]: item["person_type"] for item in client.get("/api/customers", headers=headers).json()["items"]}
    assert listed == {"Hospital Ángeles": "COMPANY", "María": "INDIVIDUAL"}


def test_type_is_inferred_from_rfc_when_not_chosen(client):
    headers = _headers(client)
    assert _customer(client, headers, tax_id=RFC_MORAL).json()["person_type"] == "COMPANY"
    assert _customer(client, headers, tax_id=RFC_FISICA).json()["person_type"] == "INDIVIDUAL"
    assert _customer(client, headers, tax_id="XAXX010101000").json()["person_type"] == "INDIVIDUAL"
    assert _customer(client, headers).json()["person_type"] is None


def test_type_must_match_rfc(client):
    headers = _headers(client)
    wrong = _customer(client, headers, person_type="COMPANY", tax_id=RFC_FISICA)
    assert wrong.status_code == 400
    assert "persona física" in wrong.json()["detail"]
    wrong = _customer(client, headers, person_type="INDIVIDUAL", tax_id=RFC_MORAL)
    assert wrong.status_code == 400
    assert "persona moral" in wrong.json()["detail"]
    generic = _customer(client, headers, person_type="COMPANY", tax_id="XAXX010101000")
    assert generic.status_code == 400
    assert "particulares" in generic.json()["detail"]
    # Extranjero vale para ambos.
    assert _customer(client, headers, person_type="COMPANY", tax_id="XEXX010101000").status_code == 201
    invalid = _customer(client, headers, person_type="EMPRESA")
    assert invalid.status_code == 422


def test_changing_type_checks_the_saved_rfc(client):
    headers = _headers(client)
    customer = _customer(client, headers, person_type="COMPANY", tax_id=RFC_MORAL).json()
    switch = client.patch(f"/api/customers/{customer['id']}", headers=headers, json={"person_type": "INDIVIDUAL"})
    assert switch.status_code == 400
    # Cambiando ambos a la vez, sí.
    both = client.patch(
        f"/api/customers/{customer['id']}",
        headers=headers,
        json={"person_type": "INDIVIDUAL", "tax_id": RFC_FISICA},
    )
    assert both.status_code == 200, both.text
    assert both.json()["person_type"] == "INDIVIDUAL"
    # Un null no borra el tipo elegido.
    kept = client.patch(f"/api/customers/{customer['id']}", headers=headers, json={"person_type": None, "phone": "555"})
    assert kept.status_code == 200
    assert kept.json()["person_type"] == "INDIVIDUAL"


def test_regime_follows_type_without_rfc(client):
    headers = _headers(client)
    # 601 (General de Ley Personas Morales) no aplica a un particular.
    bad = _customer(client, headers, person_type="INDIVIDUAL", fiscal_regime="601")
    assert bad.status_code == 400
    ok = _customer(client, headers, person_type="COMPANY", fiscal_regime="601")
    assert ok.status_code == 201, ok.text


def test_type_change_is_in_history(client):
    headers = _headers(client)
    customer = _customer(client, headers, name="Sin tipo").json()
    assert client.patch(
        f"/api/customers/{customer['id']}", headers=headers, json={"person_type": "COMPANY"}
    ).status_code == 200
    history = client.get(
        "/api/history", headers=headers, params={"entity_type": "customer", "entity_id": customer["id"]}
    ).json()["items"]
    changes = [change for event in history for change in event["changes"] if change["field"] == "person_type"]
    assert changes
    assert changes[0]["label"] == "Tipo de cliente"
    assert changes[0]["new_display"] == "Empresa"


def test_type_is_tenant_scoped(client):
    headers_a = _headers(client, "a@example.com")
    headers_b = _headers(client, "b@example.com")
    customer = _customer(client, headers_a, person_type="COMPANY").json()
    response = client.patch(f"/api/customers/{customer['id']}", headers=headers_b, json={"person_type": "INDIVIDUAL"})
    assert response.status_code == 404
    assert client.get(f"/api/customers/{customer['id']}", headers=headers_a).json()["person_type"] == "COMPANY"


def test_migration_infers_type_from_rfc(client, db):
    """La migración clasifica a los clientes existentes por el largo del RFC;
    sin RFC quedan sin definir."""
    path = Path(__file__).resolve().parent.parent / "alembic/versions/20261130_03_tipo_cliente_grupo_proveedor.py"
    spec = importlib.util.spec_from_file_location("migracion_tipo_cliente", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    headers = _headers(client)
    ids = {
        name: _customer(client, headers, name=name, **fields).json()["id"]
        for name, fields in (
            ("moral", {"tax_id": RFC_MORAL}),
            ("fisica", {"tax_id": RFC_FISICA}),
            ("generico", {"tax_id": "XAXX010101000"}),
            ("sin_rfc", {}),
        )
    }
    db.execute(text("UPDATE customers SET person_type = NULL"))
    db.execute(text(migration.BACKFILL_SQL))
    rows = dict(db.execute(text("SELECT id, person_type FROM customers")).all())
    assert rows[ids["moral"]] == "COMPANY"
    assert rows[ids["fisica"]] == "INDIVIDUAL"
    assert rows[ids["generico"]] == "INDIVIDUAL"
    assert rows[ids["sin_rfc"]] is None
