"""Registro de kinds del importador, IVA, proveedor/proyecto/cliente y alias (R3-06)."""

from decimal import Decimal
from pathlib import Path

from sqlalchemy import func

from app.models.accounting import JournalEntry, JournalEntryLine
from app.models.expense import Expense
from tests.helpers import auth_headers, register

FIXTURES = Path(__file__).parent / "fixtures" / "imports"
GASTOS_CSV = (FIXTURES / "gastos_iva_proveedor.csv").read_bytes()
MAPPING = {
    "fecha": "Fecha",
    "concepto": "Concepto",
    "monto": "Total",
    "subtotal": "Subtotal",
    "iva": "IVA",
    "tasa_iva": "Tasa",
    "proveedor": "Proveedor",
    "proyecto": "Proyecto",
    "notas": "Notas",
}


def _setup(client, email="dueno@example.com"):
    body = register(client, email=email, initial_cash="50000")
    headers = auth_headers(body)
    caja = client.get("/api/accounts", headers=headers).json()[0]
    expense_cats = client.get("/api/categories?kind=EXPENSE", headers=headers).json()
    income_cats = client.get("/api/categories?kind=INCOME", headers=headers).json()
    return {
        "headers": headers,
        "org_id": body["organization"]["id"],
        "caja": caja,
        "gasto": expense_cats[0],
        "ventas": next(c for c in income_cats if c["name"] == "Ventas"),
    }


def _vendor(client, headers, **body):
    response = client.post("/api/vendors", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _project(client, headers, **body):
    response = client.post("/api/projects", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, headers, kind, content, filename="archivo.csv"):
    response = client.post(
        "/api/imports",
        headers=headers,
        files={"file": (filename, content, "text/csv")},
        data={"kind": kind},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _map(client, headers, batch_id, mapping, defaults, expect=200):
    response = client.post(
        f"/api/imports/{batch_id}/map", headers=headers, json={"mapping": mapping, "defaults": defaults}
    )
    assert response.status_code == expect, response.text
    return response.json()


def _catalog(client, ctx):
    headers = ctx["headers"]
    vnsa = _vendor(client, headers, name="Laboratorio Vanessa", aliases=["VNSA", " vnsa ", ""])
    norte = _vendor(client, headers, name="Papelería del Norte", tax_id="PNO010101AB1")
    obra = _project(client, headers, name="Remodelación Norte", code="OBRA-1", aliases=["Remo Norte"])
    return vnsa, norte, obra


def _defaults(ctx):
    return {"category_id": ctx["gasto"]["id"], "financial_account_id": ctx["caja"]["id"]}


def _org_ledger_is_balanced(db, org_id) -> bool:
    debit, credit = (
        db.query(func.coalesce(func.sum(JournalEntryLine.debit), 0), func.coalesce(func.sum(JournalEntryLine.credit), 0))
        .join(JournalEntry, JournalEntry.id == JournalEntryLine.journal_entry_id)
        .filter(JournalEntry.organization_id == org_id)
        .one()
    )
    return Decimal(debit) == Decimal(credit)


# --- Registro ------------------------------------------------------------------


def test_kinds_endpoint_lists_fields_with_spanish_labels(client):
    ctx = _setup(client)
    response = client.get("/api/imports/kinds", headers=ctx["headers"])
    assert response.status_code == 200, response.text
    kinds = {kind["code"]: kind for kind in response.json()}
    assert set(kinds) == {"TORONJA", "INCOMES", "EXPENSES", "CASH", "PAYABLES", "LOANS", "CASH_CUTS"}
    assert kinds["TORONJA"]["mappable"] is False

    expenses = {f["key"]: f for f in kinds["EXPENSES"]["fields"]}
    assert {"iva", "tasa_iva", "subtotal", "notas", "proveedor", "proyecto"} <= set(expenses)
    assert "cliente" not in expenses
    assert expenses["proveedor"]["label"] == "Proveedor"
    assert expenses["fecha"]["required"] is True
    assert kinds["EXPENSES"]["required"] == ["fecha", "concepto", "monto"]

    incomes = {f["key"] for f in kinds["INCOMES"]["fields"]}
    assert "cliente" in incomes and "proveedor" not in incomes


def test_a_field_from_another_kind_is_rejected(client):
    ctx = _setup(client)
    batch = _upload(client, ctx["headers"], "INCOMES", GASTOS_CSV)
    detail = _map(client, ctx["headers"], batch["id"], {**MAPPING}, _defaults(ctx), expect=400)
    assert detail["detail"] == "Campo de mapeo desconocido: proveedor."


# --- Gastos con IVA, proveedor y proyecto ----------------------------------------


def test_expenses_with_vat_16_and_8_vendor_by_alias_and_project(client, db):
    ctx = _setup(client)
    headers = ctx["headers"]
    vnsa, norte, obra = _catalog(client, ctx)
    assert vnsa["aliases"] == ["VNSA"]  # sin vacíos ni repetidos

    batch = _upload(client, headers, "EXPENSES", GASTOS_CSV)
    mapped = _map(client, headers, batch["id"], MAPPING, _defaults(ctx))
    rows = mapped["rows"]["items"]
    assert [r["status"] for r in rows] == ["OK", "OK", "OK"], [r["message"] for r in rows]
    assert rows[0]["payload"]["tax_rate"] == "0.16"
    assert rows[0]["payload"]["vendor_id"] == vnsa["id"]  # por alias, sin importar mayúsculas
    assert rows[0]["payload"]["project_id"] == obra["id"]  # por clave
    assert rows[1]["payload"]["tax_rate"] == "0.08"
    assert rows[1]["payload"]["vendor_id"] == norte["id"]  # por RFC
    assert rows[1]["payload"]["project_id"] == obra["id"]  # por nombre
    assert rows[2]["payload"]["tax_rate"] == "0"

    confirmed = client.post(f"/api/imports/{batch['id']}/confirm", headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["summary"]["created"] == 3

    expenses = {e.description: e for e in db.query(Expense).filter(Expense.organization_id == ctx["org_id"]).all()}
    a = expenses["Reactivos lote A"]
    assert (a.amount, a.subtotal, a.tax_amount, a.tax_treatment) == (
        Decimal("1160.00"),
        Decimal("1000.00"),
        Decimal("160.00"),
        "TAXED",
    )
    assert (a.vendor_id, a.project_id, a.notes, a.status) == (vnsa["id"], obra["id"], "Factura A-1", "PAID")
    b = expenses["Papelería frontera"]
    assert (b.subtotal, b.tax_amount, b.tax_rate) == (Decimal("1000.00"), Decimal("80.00"), Decimal("0.0800"))
    c = expenses["Comida del equipo"]
    assert (c.tax_amount, c.tax_treatment, c.vendor_id, c.notes) == (Decimal("0"), "UNCLASSIFIED", None, "Sin factura")

    # El IVA acreditable cuadra y la partida doble también.
    assert _org_ledger_is_balanced(db, ctx["org_id"])
    caja = client.get(f"/api/accounts/{ctx['caja']['id']}", headers=headers).json()
    assert Decimal(caja["current_balance"]) == Decimal("50000") - Decimal("2740.00")


def test_vat_that_does_not_match_an_allowed_rate_is_an_error(client):
    ctx = _setup(client)
    csv = (
        "Fecha,Concepto,Total,IVA,Tasa\n"
        "2026-10-05,IVA raro,1100,100,\n"  # 10 %: no existe
        "2026-10-06,Tasa que no cuadra,1160,160,8\n"
        "2026-10-07,Tasa inventada,1000,,12\n"
        "2026-10-08,Casi 16,1159.99,159.99,16 %\n"
    ).encode()
    batch = _upload(client, ctx["headers"], "EXPENSES", csv)
    mapped = _map(
        client,
        ctx["headers"],
        batch["id"],
        {"fecha": "Fecha", "concepto": "Concepto", "monto": "Total", "iva": "IVA", "tasa_iva": "Tasa"},
        _defaults(ctx),
    )
    rows = mapped["rows"]["items"]
    assert [r["status"] for r in rows] == ["ERROR", "ERROR", "ERROR", "OK"]
    assert "no es 16 %, 8 % ni 0 %" in rows[0]["message"]
    assert rows[1]["message"] == "La tasa de IVA (8 %) no cuadra con el IVA del archivo (16 %)."
    assert rows[2]["message"] == "Tasa de IVA no válida: 12. Usa 16, 8 o 0."
    assert rows[3]["payload"]["tax_rate"] == "0.16"


def test_ambiguous_vendor_and_unknown_project_are_errors(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    _vendor(client, headers, name="Farmacia Centro", aliases=["FC"])
    _vendor(client, headers, name="Ferretería Castillo", aliases=["fc"])
    csv = (
        "Fecha,Concepto,Total,Proveedor,Proyecto\n"
        "2026-10-05,Compra,100,FC,\n"
        "2026-10-06,Otra compra,200,Farmacia Centro,Obra fantasma\n"
        "2026-10-07,Sin proveedor,300,Nadie,\n"
    ).encode()
    batch = _upload(client, headers, "EXPENSES", csv)
    mapped = _map(
        client,
        headers,
        batch["id"],
        {"fecha": "Fecha", "concepto": "Concepto", "monto": "Total", "proveedor": "Proveedor", "proyecto": "Proyecto"},
        _defaults(ctx),
    )
    rows = mapped["rows"]["items"]
    assert [r["status"] for r in rows] == ["ERROR", "ERROR", "ERROR"]
    assert rows[0]["message"].startswith("Proveedor ambiguo: «FC» coincide con «Farmacia Centro» y «Ferretería Castillo»")
    assert rows[1]["message"].startswith("Proyecto desconocido: «Obra fantasma».")
    assert "otro nombre" in rows[2]["message"]


def test_income_resolves_customer_by_rfc_and_project_alias(client, db):
    ctx = _setup(client)
    headers = ctx["headers"]
    customer = client.post(
        "/api/customers", headers=headers, json={"name": "Hospital Ángeles", "tax_id": "HAN010101AB1"}
    ).json()
    obra = _project(client, headers, name="Remodelación Norte", aliases=["Remo Norte"])
    csv = "Fecha,Concepto,Total,Tasa,Cliente,Proyecto\n2026-10-05,Estudios,1160,16,han010101ab1,REMO NORTE\n".encode()
    batch = _upload(client, headers, "INCOMES", csv)
    mapped = _map(
        client,
        headers,
        batch["id"],
        {"fecha": "Fecha", "concepto": "Concepto", "monto": "Total", "tasa_iva": "Tasa", "cliente": "Cliente", "proyecto": "Proyecto"},
        {"category_id": ctx["ventas"]["id"], "financial_account_id": ctx["caja"]["id"]},
    )
    row = mapped["rows"]["items"][0]
    assert row["status"] == "OK", row["message"]
    assert (row["payload"]["customer_id"], row["payload"]["project_id"]) == (customer["id"], obra["id"])
    assert client.post(f"/api/imports/{batch['id']}/confirm", headers=headers).status_code == 200
    detail = client.get(f"/api/imports/{batch['id']}", headers=headers).json()["rows"]["items"][0]
    income = client.get(f"/api/income/{detail['result_id']}", headers=headers).json()
    assert (income["customer_id"], income["project_id"], Decimal(income["tax_amount"])) == (
        customer["id"],
        obra["id"],
        Decimal("160.00"),
    )
    assert _org_ledger_is_balanced(db, ctx["org_id"])


# --- Duplicados contra lo vivo -------------------------------------------------------


def test_duplicate_against_a_live_expense(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    live = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": "2026-10-07",
            "description": "comida  del EQUIPO",
            "amount": "500.00",
            "category_id": ctx["gasto"]["id"],
            "financial_account_id": ctx["caja"]["id"],
            "status": "PAID",
        },
    )
    assert live.status_code == 201, live.text
    batch = _upload(client, headers, "EXPENSES", GASTOS_CSV)
    mapped = _map(
        client, headers, batch["id"], {"fecha": "Fecha", "concepto": "Concepto", "monto": "Total"}, _defaults(ctx)
    )
    statuses = {r["payload"]["description"]: (r["status"], r["message"]) for r in mapped["rows"]["items"]}
    assert statuses["Comida del equipo"] == ("DUPLICATE", "Ya existe un gasto con la misma fecha, monto y concepto.")
    assert statuses["Reactivos lote A"][0] == "OK"

    # Cancelado ya no cuenta como duplicado.
    cancel = client.post(
        f"/api/expenses/{live.json()['id']}/cancel", headers=headers, json={"reason": "capturado dos veces"}
    )
    assert cancel.status_code == 200, cancel.text
    remapped = _map(
        client, headers, batch["id"], {"fecha": "Fecha", "concepto": "Concepto", "monto": "Total"}, _defaults(ctx)
    )
    assert [r["status"] for r in remapped["rows"]["items"]] == ["OK", "OK", "OK"]


# --- Todo o nada ------------------------------------------------------------------------


def test_a_row_that_fails_on_confirm_creates_nothing(client, db):
    ctx = _setup(client)
    headers = ctx["headers"]
    vnsa, _norte, _obra = _catalog(client, ctx)
    batch = _upload(client, headers, "EXPENSES", GASTOS_CSV)
    mapped = _map(client, headers, batch["id"], MAPPING, _defaults(ctx))
    assert mapped["summary"]["ok"] == 3
    before = client.get(f"/api/accounts/{ctx['caja']['id']}", headers=headers).json()["current_balance"]

    # Entre la vista previa y la confirmación, alguien da de baja al proveedor.
    assert client.delete(f"/api/vendors/{vnsa['id']}", headers=headers).status_code == 204
    response = client.post(f"/api/imports/{batch['id']}/confirm", headers=headers)
    assert response.status_code == 400
    assert response.json()["detail"].startswith("No se importó nada")

    assert db.query(Expense).filter(Expense.organization_id == ctx["org_id"]).count() == 0
    assert client.get(f"/api/accounts/{ctx['caja']['id']}", headers=headers).json()["current_balance"] == before
    assert client.get(f"/api/imports/{batch['id']}", headers=headers).json()["status"] == "PREVIEW"


# --- Tenant isolation -------------------------------------------------------------------


def test_names_from_another_company_never_resolve(client):
    other = _setup(client, email="otra@example.com")
    _vendor(client, other["headers"], name="Laboratorio Vanessa", aliases=["VNSA"])
    _project(client, other["headers"], name="Remodelación Norte", code="OBRA-1")

    ctx = _setup(client)
    batch = _upload(client, ctx["headers"], "EXPENSES", GASTOS_CSV)
    mapped = _map(client, ctx["headers"], batch["id"], MAPPING, _defaults(ctx))
    rows = mapped["rows"]["items"]
    assert rows[0]["status"] == "ERROR"
    assert rows[0]["message"].startswith("Proyecto desconocido: «obra-1».")
    assert rows[1]["status"] == "ERROR"
    # Y la otra empresa no ve el lote.
    assert client.get(f"/api/imports/{batch['id']}", headers=other["headers"]).status_code == 404


# --- Alias en proveedores y proyectos --------------------------------------------------


def test_aliases_are_edited_with_patch_and_logged(client, db):
    ctx = _setup(client)
    headers = ctx["headers"]
    vendor = _vendor(client, headers, name="Laboratorio Vanessa")
    assert vendor["aliases"] == []
    patched = client.patch(f"/api/vendors/{vendor['id']}", headers=headers, json={"aliases": ["VNSA", "Vnsa Móvil"]})
    assert patched.status_code == 200, patched.text
    assert patched.json()["aliases"] == ["VNSA", "Vnsa Móvil"]

    project = _project(client, headers, name="Remodelación Norte")
    patched = client.patch(f"/api/projects/{project['id']}", headers=headers, json={"aliases": ["RN", "rn"]})
    assert patched.status_code == 200, patched.text
    assert patched.json()["aliases"] == ["RN"]
    cleared = client.patch(f"/api/projects/{project['id']}", headers=headers, json={"aliases": None})
    assert cleared.json()["aliases"] == []

    from app.models.change_log import ChangeLog

    events = (
        db.query(ChangeLog)
        .filter(ChangeLog.organization_id == ctx["org_id"], ChangeLog.action == "UPDATE")
        .order_by(ChangeLog.created_at)
        .all()
    )
    changes = [event.changes for event in events]
    assert {"aliases": {"old": None, "new": "VNSA, Vnsa Móvil"}} in changes
    assert {"aliases": {"old": None, "new": "RN"}} in changes
    assert {"aliases": {"old": "RN", "new": None}} in changes
