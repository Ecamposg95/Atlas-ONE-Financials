"""Lista 4 · 6: importar gastos e ingresos como pendientes (por lote o por fila)."""

from decimal import Decimal

from app.models.expense import Expense
from app.models.accounting import JournalEntry
from tests.test_importacion_generico import _balance, _map, _setup, _upload

MIXED_CSV = (
    "Fecha,Concepto,Monto,Categoría,Cuenta,Estado\n"
    "2026-10-03,Renta octubre,1000,Nómina,Caja,Pagado\n"
    "2026-10-04,Luz octubre,300,Nómina,,PENDIENTE\n"
    "2026-10-05,Agua octubre,200,Nómina,,por pagar\n"
    "2026-10-06,Gas octubre,100,Nómina,,quién sabe\n"
).encode("utf-8")
MIXED_MAPPING = {
    "fecha": "Fecha",
    "concepto": "Concepto",
    "monto": "Monto",
    "categoria": "Categoría",
    "cuenta": "Cuenta",
    "estado": "Estado",
}


def _entries(db, org_id) -> int:
    return db.query(JournalEntry).filter(JournalEntry.organization_id == org_id).count()


def test_mixed_batch_creates_paid_and_pending_expenses(client, db):
    ctx = _setup(client)
    headers = ctx["headers"]
    detail = _upload(client, headers, "EXPENSES", "gastos.csv", MIXED_CSV)
    mapped = _map(client, headers, detail["id"], MIXED_MAPPING)
    rows = mapped["rows"]["items"]
    assert [r["status"] for r in rows] == ["OK", "OK", "OK", "ERROR"]
    assert [r["payload"].get("status") for r in rows[:3]] == ["PAID", "PENDING", "PENDING"]
    # Un pendiente no necesita cuenta de dinero.
    assert "financial_account_id" not in rows[1]["payload"]
    assert rows[3]["message"].startswith("Estado no válido: quién sabe")

    entries_before = _entries(db, ctx["org_id"])
    confirmed = client.post(f"/api/imports/{detail['id']}/confirm", headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["summary"]["created"] == 3

    expenses = {e["description"]: e for e in client.get("/api/expenses?limit=50", headers=headers).json()["items"]}
    assert expenses["Renta octubre"]["status"] == "PAID"
    assert expenses["Luz octubre"]["status"] == "PENDING"
    assert expenses["Agua octubre"]["status"] == "PENDING"
    # Sólo el pagado mueve la caja y genera póliza.
    assert _balance(client, headers, ctx["caja"]["id"]) == Decimal("4000.00")
    assert _entries(db, ctx["org_id"]) == entries_before + 1


def test_batch_default_imports_everything_as_pending_without_account(client, db):
    ctx = _setup(client)
    headers = ctx["headers"]
    csv = "Fecha,Concepto,Monto\n2026-10-05,Venta a crédito,2500\n2026-10-06,Otra venta,1000\n".encode("utf-8")
    detail = _upload(client, headers, "INCOMES", "ingresos.csv", csv)
    mapped = _map(
        client,
        headers,
        detail["id"],
        {"fecha": "Fecha", "concepto": "Concepto", "monto": "Monto"},
        {"category_id": ctx["ventas"]["id"], "status": "PENDING"},
    )
    assert [r["status"] for r in mapped["rows"]["items"]] == ["OK", "OK"]
    assert mapped["options"]["defaults"]["status"] == "PENDING"
    entries_before = _entries(db, ctx["org_id"])
    confirmed = client.post(f"/api/imports/{detail['id']}/confirm", headers=headers)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["summary"]["created"] == 2
    statuses = [row["result_type"] for row in confirmed.json()["rows"]["items"]]
    assert statuses == ["income", "income"]
    assert _balance(client, headers, ctx["caja"]["id"]) == Decimal("5000.00")
    assert _entries(db, ctx["org_id"]) == entries_before


def test_paid_by_default_still_requires_an_account(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    csv = "Fecha,Concepto,Monto\n2026-10-05,Papelería,250\n".encode("utf-8")
    detail = _upload(client, headers, "EXPENSES", "gastos.csv", csv)
    mapped = _map(
        client,
        headers,
        detail["id"],
        {"fecha": "Fecha", "concepto": "Concepto", "monto": "Monto"},
        {"category_id": ctx["nomina"]["id"]},
    )
    row = mapped["rows"]["items"][0]
    assert row["status"] == "ERROR"
    assert row["message"].startswith("Falta la cuenta de dinero")


def test_cash_kind_rejects_pending(client):
    ctx = _setup(client)
    headers = ctx["headers"]
    csv = "Fecha,Concepto,Monto\n2026-10-05,Venta,250\n".encode("utf-8")
    detail = _upload(client, headers, "CASH", "caja.csv", csv)
    error = _map(
        client,
        headers,
        detail["id"],
        {"fecha": "Fecha", "concepto": "Concepto", "monto": "Monto"},
        {"status": "PENDING"},
        expect=400,
    )
    assert "pagados" in error["detail"]


def test_pending_confirm_is_all_or_nothing(client, db, monkeypatch):
    ctx = _setup(client)
    headers = ctx["headers"]
    detail = _upload(client, headers, "EXPENSES", "gastos.csv", MIXED_CSV)
    _map(client, headers, detail["id"], MIXED_MAPPING)

    from app.domains.imports.kinds import generic as kind_module

    real = kind_module.build_expense
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise ValueError("La categoría de gasto no es válida.")
        return real(*args, **kwargs)

    monkeypatch.setattr(kind_module, "build_expense", flaky)
    response = client.post(f"/api/imports/{detail['id']}/confirm", headers=headers)
    assert response.status_code == 400, response.text
    assert response.json()["detail"].startswith("No se importó nada")
    db.expire_all()
    assert db.query(Expense).filter(Expense.organization_id == ctx["org_id"]).count() == 0
    assert _balance(client, headers, ctx["caja"]["id"]) == Decimal("5000.00")
