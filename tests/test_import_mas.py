"""Importar por pagar, préstamos y cortes de caja (R3-07 y R3-08), y pendientes por fecha.

Lo anterior a la fecha de corte entra contra la apertura (3901), nunca a
resultados; confirmar crea todo o nada; los duplicados se detectan en el
archivo, contra lo ya importado y contra lo registrado a mano.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func

from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.cash_cut import CashCut
from app.models.loan import Loan
from app.models.payable import Payable
from app.models.transaction import FinancialTransaction
from tests.helpers import auth_headers, register
from tests.test_cortes import _sale

TODAY = date.today()
# Corte unos días atrás (nunca hoy) para tener «antes» y «después» del corte.
CUTOFF = TODAY - timedelta(days=10)
BEFORE = CUTOFF - timedelta(days=20)
AFTER = CUTOFF + timedelta(days=3)


# --- Utilidades -------------------------------------------------------------------


def _company(client, email="dueno@example.com", cutoff=CUTOFF, initial_cash="1000"):
    body = register(client, email=email, business="La Fe", initial_cash=initial_cash)
    headers = auth_headers(body)
    if cutoff is not None:
        response = client.patch("/api/opening", headers=headers, json={"opening_date": cutoff.isoformat()})
        assert response.status_code == 200, response.text
    accounts = client.get("/api/accounts", headers=headers).json()
    cats = {c["kind"] + ":" + c["name"]: c for c in client.get("/api/categories", headers=headers).json()}
    return {"headers": headers, "org_id": body["organization"]["id"], "caja": accounts[0], "cats": cats}


def _csv(header: list[str], *rows: list[str]) -> bytes:
    lines = [",".join(header), *(",".join(row) for row in rows)]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _upload(client, headers, kind, content):
    response = client.post(
        "/api/imports",
        headers=headers,
        files={"file": ("archivo.csv", content, "text/csv")},
        data={"kind": kind},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _map(client, headers, batch_id, mapping, defaults=None, expect=200):
    response = client.post(
        f"/api/imports/{batch_id}/map", headers=headers, json={"mapping": mapping, "defaults": defaults or {}}
    )
    assert response.status_code == expect, response.text
    return response.json()


def _confirm(client, headers, batch_id, expect=200):
    response = client.post(f"/api/imports/{batch_id}/confirm", headers=headers)
    assert response.status_code == expect, response.text
    return response.json()


def _rows(detail):
    return detail["rows"]["items"]


def _vendor(client, headers, **body):
    response = client.post("/api/vendors", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _lines(db, org_id, source_type, source_id):
    """(código, cargo, abono, fecha) de las pólizas de una operación."""
    rows = (
        db.query(Account.code, JournalEntryLine.debit, JournalEntryLine.credit, JournalEntry.date)
        .join(JournalEntryLine, JournalEntryLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .filter(
            JournalEntry.organization_id == org_id,
            JournalEntry.source_type == source_type,
            JournalEntry.source_id == source_id,
        )
        .all()
    )
    return [(code, Decimal(debit), Decimal(credit), when) for code, debit, credit, when in rows]


def _balanced(db, org_id) -> bool:
    debit, credit = (
        db.query(func.coalesce(func.sum(JournalEntryLine.debit), 0), func.coalesce(func.sum(JournalEntryLine.credit), 0))
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .filter(JournalEntry.organization_id == org_id)
        .one()
    )
    return Decimal(debit) == Decimal(credit)


def _balance(client, headers, account_id) -> Decimal:
    account = next(a for a in client.get("/api/accounts", headers=headers).json() if a["id"] == account_id)
    return Decimal(account["current_balance"])


# --- Registro ----------------------------------------------------------------------


def test_new_kinds_are_listed_with_their_fields(client):
    ctx = _company(client)
    kinds = {k["code"]: k for k in client.get("/api/imports/kinds", headers=ctx["headers"]).json()}
    assert kinds["PAYABLES"]["required"] == ["fecha", "proveedor", "concepto", "monto"]
    assert kinds["LOANS"]["required"] == ["acreedor", "fecha", "monto", "plazo"]
    assert kinds["CASH_CUTS"]["required"] == ["caja", "fecha", "contado"]
    assert [d["key"] for d in kinds["CASH_CUTS"]["defaults"]] == ["to_account_id"]
    assert all(f["label"] for k in kinds.values() for f in k["fields"])


def test_a_default_from_another_kind_is_rejected(client):
    ctx = _company(client)
    batch = _upload(client, ctx["headers"], "LOANS", _csv(["Acreedor", "Fecha", "Monto", "Plazo"]))
    detail = _map(
        client,
        ctx["headers"],
        batch["id"],
        {"acreedor": "Acreedor", "fecha": "Fecha", "monto": "Monto", "plazo": "Plazo"},
        {"category_id": "cualquiera"},
        expect=400,
    )
    assert detail["detail"] == "Valor por defecto desconocido: category_id."


# --- Por pagar ---------------------------------------------------------------------

PAYABLE_HEADER = ["Fecha", "Proveedor", "Concepto", "Total", "Factura", "Tasa", "Vence"]
PAYABLE_MAPPING = {
    "fecha": "Fecha",
    "proveedor": "Proveedor",
    "concepto": "Concepto",
    "monto": "Total",
    "referencia": "Factura",
    "tasa_iva": "Tasa",
    "vence": "Vence",
}


def _expense_category(ctx):
    return next(c for key, c in ctx["cats"].items() if key.startswith("EXPENSE:"))


def test_payables_after_and_before_the_cutoff(client, db):
    ctx = _company(client)
    headers = ctx["headers"]
    vnsa = _vendor(client, headers, name="Laboratorio Vanessa", aliases=["VNSA"])
    category = _expense_category(ctx)
    content = _csv(
        PAYABLE_HEADER,
        [AFTER.isoformat(), "VNSA", "Reactivos", "1160", "F-100", "16", (AFTER + timedelta(days=15)).isoformat()],
        [BEFORE.isoformat(), "Laboratorio Vanessa", "Reactivos de octubre", "580", "F-090", "16", ""],
    )
    batch = _upload(client, headers, "PAYABLES", content)
    detail = _map(client, headers, batch["id"], PAYABLE_MAPPING, {"category_id": category["id"]})
    assert [r["status"] for r in _rows(detail)] == ["OK", "OK"], _rows(detail)
    assert _rows(detail)[1]["payload"]["opening_date"] == CUTOFF.isoformat()

    done = _confirm(client, headers, batch["id"])
    assert done["status"] == "CONFIRMED" and done["summary"]["created"] == 2
    after_id, before_id = (r["result_id"] for r in _rows(done))

    after = db.get(Payable, after_id)
    assert after.vendor_id == vnsa["id"] and after.reference == "F-100"
    assert Decimal(after.amount) == Decimal("1160.00") and Decimal(after.tax_amount) == Decimal("160.00")
    assert after.due_date == AFTER + timedelta(days=15)
    lines = _lines(db, ctx["org_id"], "payable", after_id)
    assert {line[3] for line in lines} == {AFTER}
    assert (category["account_code"], Decimal("1000.00"), Decimal("0"), AFTER) in lines
    assert ("2100", Decimal("0"), Decimal("1160.00"), AFTER) in lines

    before = db.get(Payable, before_id)
    assert before.date == BEFORE and before.due_date == BEFORE + timedelta(days=30)
    lines = _lines(db, ctx["org_id"], "payable", before_id)
    # Anterior al corte: fechada en el corte, contra la apertura y sin gasto.
    assert {line[3] for line in lines} == {CUTOFF}
    assert ("3901", Decimal("500.00"), Decimal("0"), CUTOFF) in lines
    assert ("2100", Decimal("0"), Decimal("580.00"), CUTOFF) in lines
    assert not any(code == category["account_code"] for code, *_ in lines)
    assert _balanced(db, ctx["org_id"])


def test_payable_duplicates_in_file_imported_and_live(client):
    ctx = _company(client)
    headers = ctx["headers"]
    vendor = _vendor(client, headers, name="Papelería del Norte")
    category = _expense_category(ctx)
    response = client.post(
        "/api/payables",
        headers=headers,
        json={
            "vendor_id": vendor["id"],
            "description": "Hojas",
            "amount": "300",
            "date": AFTER.isoformat(),
            "due_date": TODAY.isoformat(),
            "category_id": category["id"],
        },
    )
    assert response.status_code == 201, response.text
    content = _csv(
        PAYABLE_HEADER,
        [AFTER.isoformat(), "Papelería del Norte", "Tóner", "900", "A-1", "0", ""],
        [AFTER.isoformat(), "Papelería del Norte", "Tóner otra vez", "900", "a-1", "0", ""],
        [AFTER.isoformat(), "Papelería del Norte", "Hojas", "300", "", "0", ""],
    )
    batch = _upload(client, headers, "PAYABLES", content)
    detail = _map(client, headers, batch["id"], PAYABLE_MAPPING, {"category_id": category["id"]})
    statuses = [(r["status"], r["message"]) for r in _rows(detail)]
    assert statuses[0] == ("OK", None)
    assert statuses[1] == ("DUPLICATE", "Repetida en el archivo.")
    assert statuses[2][0] == "DUPLICATE" and "misma fecha, monto y concepto" in statuses[2][1]
    _confirm(client, headers, batch["id"])

    again = _upload(client, headers, "PAYABLES", content)
    detail = _map(client, headers, again["id"], PAYABLE_MAPPING, {"category_id": category["id"]})
    assert _rows(detail)[0]["status"] == "DUPLICATE"
    assert _rows(detail)[0]["message"] == "Esta cuenta ya se importó antes."


def test_payable_vendor_of_another_company_does_not_resolve(client):
    other = _company(client, email="otra@example.com")
    _vendor(client, other["headers"], name="Proveedor Ajeno")
    ctx = _company(client)
    content = _csv(PAYABLE_HEADER, [AFTER.isoformat(), "Proveedor Ajeno", "Algo", "100", "Z-1", "0", ""])
    batch = _upload(client, ctx["headers"], "PAYABLES", content)
    detail = _map(client, ctx["headers"], batch["id"], PAYABLE_MAPPING, {"category_id": _expense_category(ctx)["id"]})
    [row] = _rows(detail)
    assert row["status"] == "ERROR" and row["message"].startswith("Proveedor desconocido")


def test_payable_future_date_and_due_before_date_are_errors(client):
    ctx = _company(client)
    _vendor(client, ctx["headers"], name="Gas Natural")
    content = _csv(
        PAYABLE_HEADER,
        [(TODAY + timedelta(days=2)).isoformat(), "Gas Natural", "Gas", "100", "G-1", "0", ""],
        [AFTER.isoformat(), "Gas Natural", "Gas", "100", "G-2", "0", (AFTER - timedelta(days=1)).isoformat()],
    )
    batch = _upload(client, ctx["headers"], "PAYABLES", content)
    detail = _map(client, ctx["headers"], batch["id"], PAYABLE_MAPPING, {"category_id": _expense_category(ctx)["id"]})
    first, second = _rows(detail)
    assert first["status"] == "ERROR" and first["message"].startswith("Fecha futura")
    assert second["status"] == "ERROR" and second["message"] == "El vencimiento no puede ser anterior a la fecha."


def test_payables_confirm_is_all_or_nothing(client, db, monkeypatch):
    ctx = _company(client)
    headers = ctx["headers"]
    _vendor(client, headers, name="Proveedor Uno")
    content = _csv(
        PAYABLE_HEADER,
        [AFTER.isoformat(), "Proveedor Uno", "Uno", "100", "U-1", "0", ""],
        [AFTER.isoformat(), "Proveedor Uno", "Dos", "200", "U-2", "0", ""],
    )
    batch = _upload(client, headers, "PAYABLES", content)
    _map(client, headers, batch["id"], PAYABLE_MAPPING, {"category_id": _expense_category(ctx)["id"]})

    from app.domains.imports.kinds import payables as kind_module

    real = kind_module.build_payable
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("La categoría de gasto no es válida.")
        return real(*args, **kwargs)

    monkeypatch.setattr(kind_module, "build_payable", flaky)
    detail = _confirm(client, headers, batch["id"], expect=400)
    assert detail["detail"] == "No se importó nada: La categoría de gasto no es válida."
    assert db.query(Payable).filter(Payable.organization_id == ctx["org_id"]).count() == 0
    assert _balanced(db, ctx["org_id"])


# --- Préstamos ---------------------------------------------------------------------

LOAN_HEADER = ["Acreedor", "Inicio", "Monto", "Plazo", "Tasa", "Saldo", "Cuenta", "Contrato"]
LOAN_MAPPING = {
    "acreedor": "Acreedor",
    "fecha": "Inicio",
    "monto": "Monto",
    "plazo": "Plazo",
    "tasa": "Tasa",
    "saldo": "Saldo",
    "cuenta": "Cuenta",
    "referencia": "Contrato",
}


def test_loans_before_the_cutoff_enter_against_the_opening(client, db):
    ctx = _company(client)
    headers, caja = ctx["headers"], ctx["caja"]
    balance_before = _balance(client, headers, caja["id"])
    content = _csv(
        LOAN_HEADER,
        ["BBVA", BEFORE.isoformat(), "100000", "24", "18", "80000", caja["name"], "C-77"],
        ["Banorte", AFTER.isoformat(), "5000", "12", "0.12", "", caja["name"], ""],
    )
    batch = _upload(client, headers, "LOANS", content)
    detail = _map(client, headers, batch["id"], LOAN_MAPPING)
    assert [r["status"] for r in _rows(detail)] == ["OK", "OK"], _rows(detail)
    done = _confirm(client, headers, batch["id"])
    old_id, new_id = (r["result_id"] for r in _rows(done))

    old = db.get(Loan, old_id)
    assert Decimal(old.principal) == Decimal("100000.00") and Decimal(old.outstanding) == Decimal("80000.00")
    assert Decimal(old.annual_rate) == Decimal("0.18") and old.payment_day == min(BEFORE.day, 28)
    assert old.notes == "Contrato: C-77"
    assert sorted(_lines(db, ctx["org_id"], "loan", old_id)) == sorted(
        [("3901", Decimal("80000.00"), Decimal("0"), CUTOFF), ("2300", Decimal("0"), Decimal("80000.00"), CUTOFF)]
    )
    # Ese dinero ya estaba en el saldo de apertura: no se registra otra entrada.
    assert db.query(FinancialTransaction).filter(FinancialTransaction.source_id == old_id).count() == 0

    new = db.get(Loan, new_id)
    assert Decimal(new.outstanding) == Decimal("5000.00") and Decimal(new.annual_rate) == Decimal("0.12")
    assert _balance(client, headers, caja["id"]) == balance_before + Decimal("5000")
    assert ("2300", Decimal("0"), Decimal("5000.00"), AFTER) in _lines(db, ctx["org_id"], "loan", new_id)
    assert _balanced(db, ctx["org_id"])

    # Lo que entró con la apertura ya no cambia de monto, tasa, plazo, fecha ni cuenta.
    response = client.patch(
        f"/api/loans/{old_id}", headers=headers, json={"principal": "90000", "reason": "Corrección"}
    )
    assert response.status_code == 400
    assert "entró con la apertura" in response.json()["detail"]


def test_loan_rows_with_problems(client):
    ctx = _company(client)
    headers = ctx["headers"]
    content = _csv(
        LOAN_HEADER,
        ["Santander", AFTER.isoformat(), "1000", "6", "0", "", "", ""],
        ["HSBC", AFTER.isoformat(), "1000", "6", "0", "800", ctx["caja"]["name"], ""],
        ["Afirme", BEFORE.isoformat(), "1000", "6", "0", "1200", "", ""],
        ["Afirme", BEFORE.isoformat(), "1000", "6", "0", "", "", ""],
        ["Afirme", BEFORE.isoformat(), "1000", "6", "0", "", "", ""],
        ["Inbursa", AFTER.isoformat(), "1000", "6.5", "0", "", ctx["caja"]["name"], ""],
    )
    batch = _upload(client, headers, "LOANS", content)
    rows = _rows(_map(client, headers, batch["id"], LOAN_MAPPING))
    assert rows[0]["status"] == "ERROR" and rows[0]["message"].startswith("Falta la cuenta")
    assert rows[1]["status"] == "ERROR" and "posterior al corte" in rows[1]["message"]
    assert rows[2]["status"] == "ERROR" and "no puede ser mayor" in rows[2]["message"]
    # Sin cuenta está bien antes del corte; repetida, no.
    assert rows[3]["status"] == "OK"
    assert rows[4]["status"] == "DUPLICATE"
    assert rows[5]["status"] == "ERROR" and "entero" in rows[5]["message"]


# --- Cortes de caja ---------------------------------------------------------------

CUT_HEADER = ["Caja", "Fecha", "Contado", "Entregado", "Explicacion"]
CUT_MAPPING = {
    "caja": "Caja",
    "fecha": "Fecha",
    "contado": "Contado",
    "entregado": "Entregado",
    "explicacion": "Explicacion",
}


def _cuts_company(client, email="dueno@example.com"):
    ctx = _company(client, email=email, cutoff=None)
    headers = ctx["headers"]
    central = client.post(
        "/api/accounts", headers=headers, json={"name": "Caja central", "type": "CASH", "opening_balance": "0"}
    ).json()
    unit = client.post("/api/business-units", headers=headers, json={"name": "Villas"}).json()
    response = client.patch(f"/api/accounts/{ctx['caja']['id']}", headers=headers, json={"business_unit_id": unit["id"]})
    assert response.status_code == 200, response.text
    return {**ctx, "central": central, "unit": unit}


def test_cash_cuts_in_batch_count_and_deliver_day_by_day(client, db):
    ctx = _cuts_company(client)
    headers, caja, central = ctx["headers"], ctx["caja"], ctx["central"]
    yesterday = TODAY - timedelta(days=1)
    _sale(client, headers, caja, ctx["cats"], "500", when=yesterday)
    _sale(client, headers, caja, ctx["cats"], "300", when=TODAY)

    content = _csv(
        CUT_HEADER,
        # Ayer había 1,000 + 500; se cuentan 1,490 (faltan 10) y se entregan 1,400.
        ["Villas", yesterday.isoformat(), "1490", "1400", "Cambio mal dado"],
        # Hoy: lo que quedó (90) + la venta de 300 = 390; se entrega todo.
        [caja["name"], TODAY.isoformat(), "390", "", ""],
    )
    batch = _upload(client, headers, "CASH_CUTS", content)
    detail = _map(client, headers, batch["id"], CUT_MAPPING)
    rows = _rows(detail)
    assert [r["status"] for r in rows] == ["OK", "OK"], rows
    assert rows[0]["payload"]["expected_closing"] == "1500.00" and rows[0]["payload"]["difference"] == "-10.00"
    assert rows[1]["payload"]["expected_closing"] == "390.00"
    assert rows[1]["payload"]["to_account_id"] == central["id"]

    done = _confirm(client, headers, batch["id"])
    assert done["summary"]["created"] == 2
    cuts = db.query(CashCut).filter(CashCut.organization_id == ctx["org_id"]).order_by(CashCut.date).all()
    assert [c.status for c in cuts] == ["DELIVERED", "DELIVERED"]
    assert [Decimal(c.delivered_amount) for c in cuts] == [Decimal("1400.00"), Decimal("390.00")]
    assert _balance(client, headers, caja["id"]) == Decimal("0")
    assert _balance(client, headers, central["id"]) == Decimal("1790")
    assert _balanced(db, ctx["org_id"])


def test_cash_cut_difference_needs_explanation_and_delivered_is_duplicate(client):
    ctx = _cuts_company(client)
    headers, caja = ctx["headers"], ctx["caja"]
    response = client.post(
        "/api/cash-cuts/hand-over", headers=headers, json={"financial_account_id": caja["id"], "counted_amount": "1000"}
    )
    assert response.status_code == 200, response.text
    yesterday = TODAY - timedelta(days=1)
    content = _csv(
        CUT_HEADER,
        [caja["name"], TODAY.isoformat(), "0", "", ""],
        [caja["name"], yesterday.isoformat(), "900", "", ""],
        ["Caja que no existe", yesterday.isoformat(), "1", "", ""],
        [caja["name"], (TODAY + timedelta(days=1)).isoformat(), "1", "", ""],
    )
    batch = _upload(client, headers, "CASH_CUTS", content)
    rows = _rows(_map(client, headers, batch["id"], CUT_MAPPING))
    assert rows[0]["status"] == "DUPLICATE" and rows[0]["message"] == "Esa caja ya entregó su corte de ese día."
    assert rows[1]["status"] == "ERROR" and "agrega la explicación" in rows[1]["message"]
    assert rows[2]["status"] == "ERROR" and rows[2]["message"] == "Caja desconocida: Caja que no existe."
    assert rows[3]["status"] == "ERROR"


def test_cash_cuts_confirm_is_all_or_nothing(client, db, monkeypatch):
    ctx = _cuts_company(client)
    headers, caja = ctx["headers"], ctx["caja"]
    yesterday = TODAY - timedelta(days=1)
    content = _csv(CUT_HEADER, [caja["name"], yesterday.isoformat(), "1000", "", ""], [caja["name"], TODAY.isoformat(), "0", "", ""])
    batch = _upload(client, headers, "CASH_CUTS", content)
    assert [r["status"] for r in _rows(_map(client, headers, batch["id"], CUT_MAPPING))] == ["OK", "OK"]

    from app.domains.imports.kinds import cash_cuts as kind_module

    real = kind_module.hand_over
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("Mes cerrado.")
        return real(*args, **kwargs)

    monkeypatch.setattr(kind_module, "hand_over", flaky)
    _confirm(client, headers, batch["id"], expect=400)
    assert db.query(CashCut).filter(CashCut.organization_id == ctx["org_id"]).count() == 0
    assert _balance(client, headers, caja["id"]) == Decimal("1000")


# --- Pendientes por fecha -------------------------------------------------------


def test_pending_for_a_past_day(client):
    ctx = _cuts_company(client)
    headers, caja = ctx["headers"], ctx["caja"]
    two_days_ago = TODAY - timedelta(days=2)
    yesterday = TODAY - timedelta(days=1)
    response = client.post(
        "/api/cash-cuts/hand-over",
        headers=headers,
        json={"financial_account_id": caja["id"], "counted_amount": "1000", "date": two_days_ago.isoformat()},
    )
    assert response.status_code == 200, response.text
    _sale(client, headers, caja, ctx["cats"], "250", when=yesterday)

    on_two_days_ago = client.get(f"/api/cash-cuts/pending?date={two_days_ago.isoformat()}", headers=headers).json()
    [row] = on_two_days_ago["items"]
    assert on_two_days_ago["date"] == two_days_ago.isoformat()
    assert row["pending"] is False and row["today_cut_status"] == "DELIVERED"

    on_yesterday = client.get(f"/api/cash-cuts/pending?date={yesterday.isoformat()}", headers=headers).json()
    [row] = on_yesterday["items"]
    assert row["pending"] is True and row["current_balance"] == "250.00"
    assert row["days_without_delivery"] == 1 and on_yesterday["pending_amount"] == "250.00"

    future = client.get(f"/api/cash-cuts/pending?date={(TODAY + timedelta(days=1)).isoformat()}", headers=headers)
    assert future.status_code == 400


@pytest.mark.parametrize("kind", ["PAYABLES", "LOANS", "CASH_CUTS"])
def test_unknown_mapping_field_is_rejected(client, kind):
    ctx = _company(client)
    batch = _upload(client, ctx["headers"], kind, _csv(["A"], ["1"]))
    detail = _map(client, ctx["headers"], batch["id"], {"ingreso": "A"}, expect=400)
    assert detail["detail"] == "Campo de mapeo desconocido: ingreso."
