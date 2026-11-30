"""Estados de cuenta que se traslapan (R2·HU-12.a): un renglón que ya entró con
otro estado de la misma cuenta no se vuelve a cargar. Se compara por renglón,
no por archivo, y dos cargos idénticos el mismo día cuentan como dos."""

import json
from datetime import date
from decimal import Decimal

from tests.test_conciliacion import _csv, _expense, _income, _setup, _upload

SEPTIEMBRE = [
    "01/09/2026,Depósito cliente A,REF1,,1500.00",
    "10/09/2026,Renta local,,800.00,",
    "20/09/2026,Comisión,,10.00,",
    "20/09/2026,Comisión,,10.00,",
    "25/09/2026,Depósito cliente B,REF2,,700.00",
]
# Del 15 de septiembre al 15 de octubre: repite tres renglones de septiembre
# (con otro formato de texto) y trae una tercera comisión genuina del día 20.
QUINCENA = [
    "20/09/2026,COMISION,,10.00,",
    "20/09/2026,comisión ,,10.00,",
    "20/09/2026,Comisión,,10.00,",
    "25/09/2026,Deposito cliente  B,REF2,,700.00",
    "05/10/2026,Depósito cliente C,REF3,,300.00",
]


def _preview(client, headers, banco, content, name="quincena.csv"):
    response = client.post(
        "/api/bank-statements/preview",
        headers=headers,
        files={"file": (name, content, "text/csv")},
        data={"financial_account_id": banco["id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_vista_previa_marca_lo_ya_cargado_y_el_traslape(client):
    headers, banco, _cats = _setup(client)
    first = _upload(client, headers, banco, _csv(SEPTIEMBRE), name="septiembre.csv")
    assert first.status_code == 201, first.text
    first_id = first.json()["statement"]["id"]

    body = _preview(client, headers, banco, _csv(QUINCENA))
    assert body["total_rows"] == 5
    assert body["duplicates_count"] == 3
    assert body["new_count"] == 2
    marks = [row["duplicate_of"] for row in body["rows"]]
    # Dos comisiones del día 20 ya estaban; la tercera es nueva.
    assert [m is not None for m in marks] == [True, True, False, True, False]
    assert marks[0]["statement_id"] == first_id
    assert marks[0]["filename"] == "septiembre.csv"
    assert [d["row_number"] for d in body["duplicates"]] == [2, 3, 5]

    [overlap] = body["overlaps"]
    assert overlap["statement_id"] == first_id
    assert overlap["overlap_start"] == "2026-09-20"
    assert overlap["overlap_end"] == "2026-09-25"
    assert overlap["duplicates"] == 3

    # Sin cuenta, la vista previa funciona como antes.
    plain = client.post(
        "/api/bank-statements/preview",
        headers=headers,
        files={"file": ("q.csv", _csv(QUINCENA), "text/csv")},
    ).json()
    assert plain["duplicates_count"] == 0 and plain["overlaps"] == []


def test_importar_omite_repetidos_y_conserva_lo_nuevo(client):
    headers, banco, _cats = _setup(client)
    assert _upload(client, headers, banco, _csv(SEPTIEMBRE), name="septiembre.csv").status_code == 201

    response = _upload(client, headers, banco, _csv(QUINCENA), name="quincena.csv")
    assert response.status_code == 201, response.text
    detail = response.json()
    assert detail["duplicates_skipped"] == 3
    assert sorted((line["date"], line["description"]) for line in detail["lines"]) == [
        ("2026-09-20", "Comisión"),
        ("2026-10-05", "Depósito cliente C"),
    ]
    # El periodo es el del archivo completo: el saldo final es al 15 de octubre.
    assert detail["statement"]["period_start"] == "2026-09-20"
    assert detail["statement"]["period_end"] == "2026-10-05"

    # Entre los dos estados hay exactamente tres comisiones del día 20.
    statements = client.get("/api/bank-statements", headers=headers).json()["items"]
    comisiones = 0
    for item in statements:
        lines = client.get(f"/api/bank-statements/{item['id']}", headers=headers).json()["lines"]
        comisiones += sum(1 for line in lines if line["date"] == "2026-09-20")
    assert comisiones == 3


def test_mismo_dia_identicos_cuentan_por_ocurrencia(client):
    headers, banco, _cats = _setup(client)
    two = ["20/09/2026,Comisión,,10.00,", "20/09/2026,Comisión,,10.00,"]
    assert _upload(client, headers, banco, _csv(two), name="a.csv").status_code == 201
    # Mismo par en otro archivo (distinto por un renglón extra): los dos se omiten.
    again = _upload(client, headers, banco, _csv([*two, "21/09/2026,Renta,,5.00,"]), name="b.csv")
    assert again.status_code == 201, again.text
    assert again.json()["duplicates_skipped"] == 2
    assert len(again.json()["lines"]) == 1


def test_todo_repetido_no_crea_estado_y_se_puede_forzar(client):
    headers, banco, _cats = _setup(client)
    assert _upload(client, headers, banco, _csv(SEPTIEMBRE), name="septiembre.csv").status_code == 201
    copia = _csv(SEPTIEMBRE[:2], header="Fecha,Concepto,Referencia,Cargo,Abono ")
    response = _upload(client, headers, banco, copia, name="copia.csv")
    assert response.status_code == 409
    assert "ya estaban cargados" in response.json()["detail"]

    # La persona confirma que el renglón 3 (renta) sí es nuevo.
    forced = _upload(client, headers, banco, copia, name="copia.csv", include_rows=json.dumps([3]))
    assert forced.status_code == 201, forced.text
    assert forced.json()["duplicates_skipped"] == 1
    assert [line["description"] for line in forced.json()["lines"]] == ["Renta local"]

    bad = _upload(client, headers, banco, copia, name="copia.csv", include_rows="[\"x\"]")
    assert bad.status_code == 400


def test_otra_cuenta_y_estado_cancelado_no_cuentan(client):
    headers, banco, _cats = _setup(client)
    otro = client.post(
        "/api/accounts", headers=headers, json={"name": "Santander", "type": "BANK", "opening_balance": "0"}
    ).json()
    first = _upload(client, headers, banco, _csv(SEPTIEMBRE), name="septiembre.csv").json()

    # Mismos renglones en otra cuenta de la misma empresa: todo es nuevo.
    body = _preview(client, headers, otro, _csv(QUINCENA))
    assert body["duplicates_count"] == 0 and body["overlaps"] == []
    other = _upload(client, headers, otro, _csv(QUINCENA))
    assert other.status_code == 201 and other.json()["duplicates_skipped"] == 0

    # Cancelado el de septiembre, sus renglones ya no bloquean.
    client.post(f"/api/bank-statements/{first['statement']['id']}/cancel", headers=headers)
    body = _preview(client, headers, banco, _csv(QUINCENA))
    assert body["duplicates_count"] == 0 and body["overlaps"] == []


def test_otra_empresa_no_deduplica_ni_ve_estados_ajenos(client):
    headers, banco, _cats = _setup(client)
    assert _upload(client, headers, banco, _csv(SEPTIEMBRE), name="septiembre.csv").status_code == 201

    otros, otro_banco, _ = _setup(client, email="otro@example.com")
    body = _preview(client, otros, otro_banco, _csv(QUINCENA))
    assert body["duplicates_count"] == 0 and body["overlaps"] == []
    response = _upload(client, otros, otro_banco, _csv(QUINCENA))
    assert response.status_code == 201 and response.json()["duplicates_skipped"] == 0
    # Y no puede usar la cuenta de otra empresa para asomarse a sus estados.
    foreign = client.post(
        "/api/bank-statements/preview",
        headers=otros,
        files={"file": ("q.csv", _csv(QUINCENA), "text/csv")},
        data={"financial_account_id": banco["id"]},
    )
    assert foreign.status_code == 404


def test_conciliacion_sigue_funcionando_con_traslape(client):
    headers, banco, cats = _setup(client)
    _income(client, headers, banco, cats, "700", when=date(2026, 9, 25), reference="REF2")
    _expense(client, headers, banco, cats, "10", when=date(2026, 9, 20))
    _income(client, headers, banco, cats, "300", when=date(2026, 10, 5))

    first = _upload(client, headers, banco, _csv(SEPTIEMBRE), name="septiembre.csv").json()
    client.post(f"/api/bank-statements/{first['statement']['id']}/auto-match", headers=headers)

    second = _upload(client, headers, banco, _csv(QUINCENA), name="quincena.csv").json()
    second_id = second["statement"]["id"]
    deposito = next(line for line in second["lines"] if line["description"] == "Depósito cliente C")
    assert deposito["suggestions"][0]["kind"] == "EXACT"
    result = client.post(f"/api/bank-statements/{second_id}/auto-match", headers=headers).json()
    assert result["confirmed"] >= 1
    deposito = next(line for line in result["detail"]["lines"] if line["description"] == "Depósito cliente C")
    assert deposito["status"] == "MATCHED"
    assert Decimal(deposito["difference"]) == 0
