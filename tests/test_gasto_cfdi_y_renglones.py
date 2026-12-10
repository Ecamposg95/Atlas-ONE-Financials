"""Puntos 3 y 4 de La Fe: el gasto repartido en renglones y la factura (CFDI)
recibida dentro del gasto.

Los XML de `tests/fixtures/cfdi_recibido/` son sintéticos (RFC y UUID ficticios).
"""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.organization import Organization
from app.services.cfdi.recibido import CfdiReadError, parse
from app.services.reversals import live_source_entries
from tests.helpers import auth_headers, register

FIXTURES = Path(__file__).parent / "fixtures" / "cfdi_recibido"
TODAY = date.today()
LAST_MONTH = TODAY.replace(day=1) - timedelta(days=1)


def _xml(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="50000"))
    cats = {c["kind"] + ":" + c["name"]: c for c in client.get("/api/categories", headers=headers).json()}
    cash = client.get("/api/accounts", headers=headers).json()[0]
    return headers, cats, cash


def _unit(client, headers, name):
    response = client.post("/api/business-units", headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _expense(client, headers, cats, cash, status="PAID", when=TODAY, amount="1160", **extra):
    body = {
        "date": when.isoformat(),
        "description": "Reactivos",
        "amount": amount,
        "tax_rate": "0.16",
        "category_id": cats["EXPENSE:Renta"]["id"],
        "financial_account_id": cash["id"],
        "status": status,
        **extra,
    }
    return client.post("/api/expenses", headers=headers, json=body)


def _entries(db, org_id, source_id):
    return (
        db.query(JournalEntry)
        .filter(
            JournalEntry.organization_id == org_id,
            JournalEntry.source_type == "expense",
            JournalEntry.source_id == source_id,
        )
        .order_by(JournalEntry.created_at, JournalEntry.folio)
        .all()
    )


def _lines(db, entry):
    rows = (
        db.query(Account.code, JournalEntryLine.debit, JournalEntryLine.credit)
        .join(Account, Account.id == JournalEntryLine.account_id)
        .filter(JournalEntryLine.journal_entry_id == entry.id)
        .all()
    )
    return sorted((code, Decimal(debit), Decimal(credit)) for code, debit, credit in rows)


def _upload(client, headers, url, name):
    return client.post(url, headers=headers, files={"file": (name, _xml(name), "application/xml")})


def _set_org_rfc(db, org_id, rfc="EMP010101BBB"):
    db.get(Organization, org_id).tax_id = rfc
    db.commit()


# --- Lector del CFDI -------------------------------------------------------


def test_lee_cfdi_un_concepto():
    cfdi = parse(_xml("un_concepto.xml"))
    assert cfdi.version == "4.0"
    assert cfdi.uuid == "11111111-2222-4333-8444-555555555555"
    assert cfdi.issuer_rfc == "PRU010101AAA"
    assert (cfdi.series, cfdi.folio) == ("A", "1001")
    assert cfdi.subtotal == Decimal("1000.00") and cfdi.total == Decimal("1160.00")
    assert cfdi.vat_transferred == Decimal("160.00")
    assert len(cfdi.concepts) == 1 and cfdi.concepts[0].vat == Decimal("160.00")


def test_lee_cfdi_con_retenciones():
    cfdi = parse(_xml("honorarios_retenciones.xml"))
    assert cfdi.retention_isr == Decimal("1000.00")
    assert cfdi.retention_iva == Decimal("1066.67")
    assert cfdi.total == Decimal("10533.33")


def test_xml_con_entidad_externa_se_rechaza():
    malicious = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" Version="4.0" Fecha="2026-12-01T00:00:00">
  <cfdi:Emisor Rfc="&xxe;"/><cfdi:Receptor Rfc="X"/>
</cfdi:Comprobante>"""
    with pytest.raises(CfdiReadError):
        parse(malicious)


def test_xml_que_no_es_cfdi_se_rechaza():
    with pytest.raises(CfdiReadError):
        parse(b"<factura><total>10</total></factura>")


# --- Propuesta y liga de la factura ----------------------------------------


def test_propuesta_un_concepto_sugiere_proveedor_nuevo(client, db):
    headers, _, _ = _setup(client)
    _set_org_rfc(db, headers["X-Organization-ID"])
    response = _upload(client, headers, "/api/expenses/cfdi-proposal", "un_concepto.xml")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["uuid"] == "11111111-2222-4333-8444-555555555555"
    assert Decimal(body["amount"]) == Decimal("1160.00")
    assert Decimal(body["tax_rate"]) == Decimal("0.16")
    assert body["vendor_is_new"] is True and body["vendor_id"] is None
    assert body["lines"] == []
    assert body["warnings"] == []


def test_propuesta_varios_conceptos_propone_renglones(client, db):
    headers, _, _ = _setup(client)
    _set_org_rfc(db, headers["X-Organization-ID"])
    body = _upload(client, headers, "/api/expenses/cfdi-proposal", "varios_conceptos.xml").json()
    assert [Decimal(line["amount"]) for line in body["lines"]] == [Decimal("1160.00"), Decimal("580.00")]
    assert Decimal(body["amount"]) == Decimal("1740.00")


def test_propuesta_con_retenciones(client, db):
    headers, _, _ = _setup(client)
    _set_org_rfc(db, headers["X-Organization-ID"])
    body = _upload(client, headers, "/api/expenses/cfdi-proposal", "honorarios_retenciones.xml").json()
    # El gasto es antes de retenciones: subtotal + IVA.
    assert Decimal(body["amount"]) == Decimal("11600.00")
    assert Decimal(body["retention_isr"]) == Decimal("1000.00")
    assert Decimal(body["retention_iva"]) == Decimal("1066.67")


def test_receptor_ajeno_avisa_sin_bloquear(client, db):
    headers, cats, cash = _setup(client)
    _set_org_rfc(db, headers["X-Organization-ID"], "OTR990101ZZZ")
    body = _upload(client, headers, "/api/expenses/cfdi-proposal", "un_concepto.xml").json()
    assert any("EMP010101BBB" in warning for warning in body["warnings"])
    expense = _expense(client, headers, cats, cash).json()
    attached = _upload(client, headers, f"/api/expenses/{expense['id']}/cfdi", "un_concepto.xml")
    assert attached.status_code == 200, attached.text
    assert any("EMP010101BBB" in warning for warning in attached.json()["warnings"])


def test_ligar_xml_guarda_datos_adjunto_y_proveedor(client, db):
    headers, cats, cash = _setup(client)
    _set_org_rfc(db, headers["X-Organization-ID"])
    expense = _expense(client, headers, cats, cash).json()
    response = _upload(client, headers, f"/api/expenses/{expense['id']}/cfdi", "un_concepto.xml")
    assert response.status_code == 200, response.text
    saved = response.json()["expense"]
    assert saved["cfdi_uuid"] == "11111111-2222-4333-8444-555555555555"
    assert saved["cfdi_issuer_rfc"] == "PRU010101AAA"
    assert (saved["cfdi_series"], saved["cfdi_folio"]) == ("A", "1001")
    assert saved["vendor_id"] is not None
    assert saved["attachments_count"] == 1
    # Búsqueda por UUID (q).
    found = client.get("/api/expenses?q=11111111-2222", headers=headers).json()
    assert [item["id"] for item in found["items"]] == [expense["id"]]


def test_uuid_duplicado_409_con_el_gasto_existente(client, db):
    headers, cats, cash = _setup(client)
    _set_org_rfc(db, headers["X-Organization-ID"])
    first = _expense(client, headers, cats, cash).json()
    second = _expense(client, headers, cats, cash).json()
    assert _upload(client, headers, f"/api/expenses/{first['id']}/cfdi", "un_concepto.xml").status_code == 200
    again = _upload(client, headers, f"/api/expenses/{second['id']}/cfdi", "un_concepto.xml")
    assert again.status_code == 409
    assert again.json()["expense_id"] == first["id"]
    proposal = _upload(client, headers, "/api/expenses/cfdi-proposal", "un_concepto.xml")
    assert proposal.status_code == 409
    # Cancelado el primero, el UUID queda libre.
    cancel = client.post(f"/api/expenses/{first['id']}/cancel", headers=headers, json={"reason": "Duplicado"})
    assert cancel.status_code == 200, cancel.text
    assert _upload(client, headers, f"/api/expenses/{second['id']}/cfdi", "un_concepto.xml").status_code == 200


def test_cfdi_aislado_por_empresa(client, db):
    headers, cats, cash = _setup(client)
    expense = _expense(client, headers, cats, cash).json()
    assert _upload(client, headers, f"/api/expenses/{expense['id']}/cfdi", "un_concepto.xml").status_code == 200
    other, other_cats, other_cash = _setup(client, email="otra@example.com")
    # Otra empresa no ve ni toca el gasto, y su propio UUID no choca.
    assert _upload(client, other, f"/api/expenses/{expense['id']}/cfdi", "un_concepto.xml").status_code == 404
    assert _upload(client, other, "/api/expenses/cfdi-proposal", "un_concepto.xml").status_code == 200
    assert client.get("/api/expenses?q=11111111", headers=other).json()["total"] == 0


# --- Renglones --------------------------------------------------------------


def _split_body(cats, centro, morelos, amounts=("696", "464")):
    return [
        {"description": "Centro", "amount": amounts[0], "category_id": cats["EXPENSE:Renta"]["id"],
         "business_unit_id": centro["id"]},
        {"description": "Morelos", "amount": amounts[1], "category_id": cats["EXPENSE:Software"]["id"],
         "business_unit_id": morelos["id"]},
    ]


def test_sin_renglones_la_poliza_no_cambia(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    expense = _expense(client, headers, cats, cash).json()
    assert expense["lines"] == []
    [entry] = _entries(db, org_id, expense["id"])
    cash_code = next(code for code, _, credit in _lines(db, entry) if credit > 0)
    assert _lines(db, entry) == sorted(
        [("5300", Decimal("1000.00"), Decimal("0")), ("1190", Decimal("160.00"), Decimal("0")),
         (cash_code, Decimal("0"), Decimal("1160.00"))]
    )


def test_gasto_repartido_una_poliza_por_unidad(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    response = _expense(client, headers, cats, cash, lines=_split_body(cats, centro, morelos))
    assert response.status_code == 201, response.text
    expense = response.json()
    assert [Decimal(line["subtotal"]) for line in expense["lines"]] == [Decimal("600.00"), Decimal("400.00")]
    assert expense["business_unit_id"] is None  # repartido
    entries = _entries(db, org_id, expense["id"])
    by_unit = {entry.business_unit_id: _lines(db, entry) for entry in entries}
    assert set(by_unit) == {centro["id"], morelos["id"]}
    cash_code = next(code for code, _, credit in by_unit[centro["id"]] if credit > 0)
    assert by_unit[centro["id"]] == sorted(
        [("5300", Decimal("600.00"), Decimal("0")), ("1190", Decimal("96.00"), Decimal("0")),
         (cash_code, Decimal("0"), Decimal("696.00"))]
    )
    assert by_unit[morelos["id"]] == sorted(
        [("5400", Decimal("400.00"), Decimal("0")), ("1190", Decimal("64.00"), Decimal("0")),
         (cash_code, Decimal("0"), Decimal("464.00"))]
    )


def test_renglones_que_no_suman_400(client, db):
    headers, cats, cash = _setup(client)
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    response = _expense(client, headers, cats, cash, lines=_split_body(cats, centro, morelos, ("700", "460.01")))
    assert response.status_code == 400
    assert "sobran" in response.json()["detail"]


def test_estado_de_resultados_por_unidad_reparte(client, db):
    headers, cats, cash = _setup(client)
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    _expense(client, headers, cats, cash, lines=_split_body(cats, centro, morelos))
    for unit, expected in ((centro, "600"), (morelos, "400")):
        report = client.get(f"/api/reports/profit-loss?business_unit_id={unit['id']}", headers=headers).json()
        assert Decimal(str(report["total_expenses"])) == Decimal(expected)
    # Los reportes que leen la tabla de gastos también reparten.
    series = client.get(
        f"/api/reports/category-series?business_unit_id={morelos['id']}&months=2", headers=headers
    ).json()
    assert series["categories"] == ["Software"]
    assert Decimal(str(series["points"][-1]["Software"])) == Decimal("400")
    # El listado filtrado por unidad incluye el gasto repartido.
    listed = client.get(f"/api/expenses?business_unit_id={morelos['id']}", headers=headers).json()
    assert listed["total"] == 1


def test_retenciones_se_prorratean_por_unidad(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    response = _expense(
        client, headers, cats, cash, amount="11600", retention_isr="1000", retention_iva="1066.67",
        lines=_split_body(cats, centro, morelos, ("5800", "5800")),
    )
    assert response.status_code == 201, response.text
    entries = _entries(db, org_id, response.json()["id"])
    isr = sum(credit for entry in entries for code, _, credit in _lines(db, entry) if code == "2400")
    iva = sum(credit for entry in entries for code, _, credit in _lines(db, entry) if code == "2410")
    assert (isr, iva) == (Decimal("1000.00"), Decimal("1066.67"))
    for entry in entries:
        rows = _lines(db, entry)
        assert sum(d for _, d, _ in rows) == sum(c for _, _, c in rows)


def test_corregir_pagado_con_renglones_revierte_y_reemite(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    expense = _expense(client, headers, cats, cash).json()
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"lines": _split_body(cats, centro, morelos), "reason": "Se reparte entre sucursales"},
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["lines"]) == 2
    live = live_source_entries(db, org_id, "expense", expense["id"])
    assert {entry.business_unit_id for entry in live} == {centro["id"], morelos["id"]}
    # Cambiar sólo el monto de un gasto repartido sin re-repartir: 400.
    bad = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"amount": "2000", "reason": "Monto"}
    )
    assert bad.status_code == 400
    # Quitar el reparto vuelve a una sola póliza.
    back = client.patch(
        f"/api/expenses/{expense['id']}", headers=headers, json={"lines": [], "reason": "Sin reparto"}
    )
    assert back.status_code == 200, back.text
    assert back.json()["lines"] == []
    assert len(live_source_entries(db, org_id, "expense", expense["id"])) == 1


def test_pendiente_con_renglones_se_paga_repartido(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    expense = _expense(client, headers, cats, cash, status="PENDING", lines=_split_body(cats, centro, morelos)).json()
    assert _entries(db, org_id, expense["id"]) == []
    paid = client.post(
        f"/api/expenses/{expense['id']}/pay", headers=headers,
        json={"financial_account_id": cash["id"], "date": TODAY.isoformat()},
    )
    assert paid.status_code == 200, paid.text
    assert len(_entries(db, org_id, expense["id"])) == 2


def test_renglon_con_unidad_ajena_se_rechaza(client, db):
    headers, cats, cash = _setup(client)
    other, _, _ = _setup(client, email="otra@example.com")
    ajena = _unit(client, other, "Ajena")
    centro = _unit(client, headers, "Centro")
    response = _expense(client, headers, cats, cash, lines=_split_body(cats, centro, ajena))
    assert response.status_code == 404


def test_mes_cerrado_no_acepta_renglones(client, db):
    headers, cats, cash = _setup(client)
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    expense = _expense(client, headers, cats, cash, when=LAST_MONTH).json()
    closed = client.post("/api/periods/close", headers=headers, json={"year": LAST_MONTH.year, "month": LAST_MONTH.month})
    assert closed.status_code in (200, 201), closed.text
    response = client.patch(
        f"/api/expenses/{expense['id']}",
        headers=headers,
        json={"lines": _split_body(cats, centro, morelos), "reason": "Reparto"},
    )
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]


def test_cancelar_gasto_repartido_revierte_todas_sus_polizas(client, db):
    headers, cats, cash = _setup(client)
    org_id = headers["X-Organization-ID"]
    centro, morelos = _unit(client, headers, "Centro"), _unit(client, headers, "Morelos")
    expense = _expense(client, headers, cats, cash, lines=_split_body(cats, centro, morelos)).json()
    preview = client.post(
        f"/api/expenses/{expense['id']}/correction-preview",
        headers=headers,
        json={"lines": _split_body(cats, centro, morelos, ("580", "580")), "reason": "Mitad y mitad"},
    )
    assert preview.status_code == 200, preview.text
    assert len(live_source_entries(db, org_id, "expense", expense["id"])) == 2  # nada se guardó
    cancel = client.post(f"/api/expenses/{expense['id']}/cancel", headers=headers, json={"reason": "Error"})
    assert cancel.status_code == 200, cancel.text
    assert live_source_entries(db, org_id, "expense", expense["id"]) == []
