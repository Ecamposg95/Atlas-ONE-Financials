"""R2·HU-02.a: revertir UN pago de una cuenta por pagar o UN cobro de una por
cobrar, sin cancelar la cuenta completa. Deshacer es revertir, nunca borrar."""

from datetime import date, timedelta
from decimal import Decimal

from app.models.payable import Payable
from app.models.period import PeriodLock
from app.models.receivable import Receivable
from tests.helpers import auth_headers, register


def _setup(client, email="dueno@example.com"):
    body = register(client, email=email, initial_cash="100000")
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    renta = next(
        c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json() if c["name"] == "Renta"
    )
    ventas = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas"
    )
    return headers, account, renta, ventas


def _balance(client, headers) -> Decimal:
    return Decimal(str(client.get("/api/accounts", headers=headers).json()[0]["current_balance"]))


def _ledger_balanced(client, headers) -> bool:
    b = client.get("/api/accounting/trial-balance", headers=headers).json()
    return Decimal(str(b["total_debit"])) == Decimal(str(b["total_credit"]))


def _payable(client, headers, renta, amount="11600", tax_rate="0.16", due=None, issued=None):
    vendor = client.post("/api/vendors", headers=headers, json={"name": "Laboratorio"}).json()
    payload = {
        "vendor_id": vendor["id"],
        "description": "Reactivos",
        "amount": amount,
        "tax_rate": tax_rate,
        "due_date": (due or date.today() + timedelta(days=30)).isoformat(),
        "category_id": renta["id"],
    }
    if issued:
        payload["date"] = issued.isoformat()
    response = client.post("/api/payables", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _pay(client, headers, payable, account, amount, when=None):
    payload = {"amount": amount, "financial_account_id": account["id"]}
    if when:
        payload["date"] = when.isoformat()
    response = client.post(f"/api/payables/{payable['id']}/pay", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _payments(client, headers, payable):
    response = client.get(f"/api/payables/{payable['id']}/payments", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _reverse(client, headers, payable_id, payment_id, reason="Se capturó dos veces"):
    return client.post(
        f"/api/payables/{payable_id}/payments/{payment_id}/reverse",
        headers=headers,
        json={"reason": reason},
    )


def test_reversing_one_payment_returns_the_money_and_reopens_the_balance(client, db):
    headers, account, renta, _ventas = _setup(client)
    start = _balance(client, headers)
    payable = _payable(client, headers, renta)
    _pay(client, headers, payable, account, "5800")
    _pay(client, headers, payable, account, "2320")
    assert _balance(client, headers) == start - Decimal("8120")

    first, second = _payments(client, headers, payable)
    response = _reverse(client, headers, payable["id"], second["id"])
    assert response.status_code == 200, response.text
    body = response.json()

    # Sólo el segundo pago vuelve; el primero y la cuenta siguen vivos.
    assert _balance(client, headers) == start - Decimal("5800")
    assert Decimal(body["amount_paid"]) == Decimal("5800")
    assert Decimal(body["balance"]) == Decimal("5800")
    assert body["status"] == "PARTIAL"
    assert _ledger_balanced(client, headers)

    # El IVA acreditable de ese pago regresa a "pendiente de pago".
    stored = db.get(Payable, payable["id"])
    db.refresh(stored)
    assert Decimal(stored.tax_paid) == Decimal("800.00")

    rows = {p["id"]: p for p in _payments(client, headers, payable)}
    assert rows[second["id"]]["reversed"] is True
    assert rows[second["id"]]["reversal_date"] is not None
    assert rows[first["id"]]["reversed"] is False


def test_the_payment_entry_gets_a_mirror_and_nothing_is_deleted(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta, tax_rate="0")
    _pay(client, headers, payable, account, "1000")
    (payment,) = _payments(client, headers, payable)
    assert _reverse(client, headers, payable["id"], payment["id"]).status_code == 200

    entries = client.get(
        f"/api/accounting/journal-entries?source_type=payable&source_id={payable['id']}",
        headers=headers,
    ).json()["items"]
    # Registro, pago y el espejo del pago: el registro sigue sin revertir.
    assert len(entries) == 3
    mirrors = [e for e in entries if e["reversal_of"]]
    assert len(mirrors) == 1
    paid_entry = next(e for e in entries if e["id"] == mirrors[0]["reversal_of"])
    assert paid_entry["kind"] == "EGRESO"
    assert "Se capturó dos veces" in mirrors[0]["description"]
    assert sum(1 for e in entries if e["reversed"]) == 1


def test_reversing_the_only_payment_of_a_paid_payable_reopens_it(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta, amount="3000", tax_rate="0")
    assert _pay(client, headers, payable, account, "3000")["status"] == "PAID"
    (payment,) = _payments(client, headers, payable)

    body = _reverse(client, headers, payable["id"], payment["id"]).json()
    assert body["status"] == "OPEN"
    assert Decimal(body["amount_paid"]) == Decimal("0")
    assert Decimal(body["balance"]) == Decimal("3000")


def test_a_reopened_payable_past_due_shows_as_overdue(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(
        client,
        headers,
        renta,
        amount="3000",
        tax_rate="0",
        issued=date.today() - timedelta(days=20),
        due=date.today() - timedelta(days=5),
    )
    _pay(client, headers, payable, account, "3000")
    (payment,) = _payments(client, headers, payable)

    body = _reverse(client, headers, payable["id"], payment["id"]).json()
    assert body["status"] == "OPEN"
    assert body["display_status"] == "OVERDUE"


def test_a_payment_cannot_be_reversed_twice(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta)
    _pay(client, headers, payable, account, "1000")
    (payment,) = _payments(client, headers, payable)
    assert _reverse(client, headers, payable["id"], payment["id"]).status_code == 200
    before = _balance(client, headers)

    again = _reverse(client, headers, payable["id"], payment["id"])
    assert again.status_code == 400
    assert "ya fue revertido" in again.json()["detail"]
    assert _balance(client, headers) == before


def test_a_cancelled_payable_does_not_accept_payment_reversals(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta)
    _pay(client, headers, payable, account, "1000")
    (payment,) = _payments(client, headers, payable)
    client.post(f"/api/payables/{payable['id']}/cancel", headers=headers, json={"reason": "Factura equivocada"})
    before = _balance(client, headers)

    response = _reverse(client, headers, payable["id"], payment["id"])
    assert response.status_code == 400
    assert _balance(client, headers) == before


def test_cancelling_after_reversing_one_payment_does_not_return_it_twice(client):
    headers, account, renta, _ventas = _setup(client)
    start = _balance(client, headers)
    payable = _payable(client, headers, renta)
    _pay(client, headers, payable, account, "4000")
    _pay(client, headers, payable, account, "2000")
    first, _second = _payments(client, headers, payable)
    assert _reverse(client, headers, payable["id"], first["id"]).status_code == 200

    response = client.post(
        f"/api/payables/{payable['id']}/cancel", headers=headers, json={"reason": "Ya no se compró"}
    )
    assert response.status_code == 200, response.text
    # Cada peso vuelve una sola vez.
    assert _balance(client, headers) == start
    assert _ledger_balanced(client, headers)
    trial = client.get("/api/accounting/trial-balance", headers=headers).json()
    payables_row = next((r for r in trial["rows"] if r["code"] == "2100"), None)
    if payables_row is not None:
        assert Decimal(str(payables_row["debit"])) == Decimal(str(payables_row["credit"]))


def test_reversal_is_dated_today_even_if_the_payment_month_is_closed(client):
    headers, account, renta, _ventas = _setup(client)
    last_month_end = date.today().replace(day=1) - timedelta(days=1)
    payable = _payable(client, headers, renta, tax_rate="0", issued=last_month_end)
    _pay(client, headers, payable, account, "1000", when=last_month_end)
    closed = client.post(
        "/api/periods/close",
        headers=headers,
        json={"year": last_month_end.year, "month": last_month_end.month},
    )
    assert closed.status_code == 200, closed.text
    (payment,) = _payments(client, headers, payable)

    response = _reverse(client, headers, payable["id"], payment["id"])
    assert response.status_code == 200, response.text
    entries = client.get(
        f"/api/accounting/journal-entries?source_type=payable&source_id={payable['id']}",
        headers=headers,
    ).json()["items"]
    mirror = next(e for e in entries if e["reversal_of"])
    # El mes cerrado no se toca: la corrección entra al mes en curso.
    assert mirror["date"] >= date.today().replace(day=1).isoformat()
    assert _ledger_balanced(client, headers)


def test_a_closed_current_month_blocks_the_reversal(client, db):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta, tax_rate="0")
    _pay(client, headers, payable, account, "1000")
    (payment,) = _payments(client, headers, payable)
    before = _balance(client, headers)

    # El API no deja cerrar el mes en curso; el candado se pone directo para
    # probar que el reverso respeta el de `post_journal_entry`.
    stored = db.get(Payable, payable["id"])
    today = date.today()
    db.add(PeriodLock(organization_id=stored.organization_id, year=today.year, month=today.month))
    db.commit()

    response = _reverse(client, headers, payable["id"], payment["id"])
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]
    assert _balance(client, headers) == before
    db.refresh(stored)
    assert Decimal(stored.amount_paid) == Decimal("1000")


def test_reversal_needs_a_reason_and_leaves_history(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta)
    _pay(client, headers, payable, account, "1000")
    (payment,) = _payments(client, headers, payable)

    assert _reverse(client, headers, payable["id"], payment["id"], reason="").status_code == 422
    assert _reverse(client, headers, payable["id"], payment["id"], reason="Pago a otra factura").status_code == 200

    history = client.get(f"/api/payables/{payable['id']}/history", headers=headers).json()["items"]
    event = next(e for e in history if e["action"] == "REVERSE")
    assert event["reason"] == "Pago a otra factura"
    assert event["user_name"]


def test_other_tenant_cannot_reverse_or_see_payments(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta)
    _pay(client, headers, payable, account, "1000")
    (payment,) = _payments(client, headers, payable)
    before = _balance(client, headers)

    other = auth_headers(register(client, email="otra@example.com", business="Otra"))
    assert _reverse(client, other, payable["id"], payment["id"]).status_code == 404
    assert client.get(f"/api/payables/{payable['id']}/payments", headers=other).status_code == 404
    assert _balance(client, headers) == before


def test_a_payment_of_another_payable_is_not_found(client):
    headers, account, renta, _ventas = _setup(client)
    one = _payable(client, headers, renta)
    two = _payable(client, headers, renta)
    _pay(client, headers, one, account, "1000")
    (payment,) = _payments(client, headers, one)
    assert _reverse(client, headers, two["id"], payment["id"]).status_code == 404


def test_viewer_cannot_reverse(client):
    headers, account, renta, _ventas = _setup(client)
    payable = _payable(client, headers, renta)
    _pay(client, headers, payable, account, "1000")
    (payment,) = _payments(client, headers, payable)
    client.post(
        "/api/organizations/current/members",
        headers=headers,
        json={"email": "consulta@lafe.mx", "name": "Consulta", "role": "VIEWER", "password": "supersegura123"},
    )
    viewer = auth_headers(
        client.post("/api/auth/login", json={"email": "consulta@lafe.mx", "password": "supersegura123"}).json()
    )
    assert _reverse(client, viewer, payable["id"], payment["id"]).status_code == 403
    # Consultar los pagos sí puede.
    assert client.get(f"/api/payables/{payable['id']}/payments", headers=viewer).status_code == 200


def test_identical_payments_reverse_one_at_a_time(client):
    headers, account, renta, _ventas = _setup(client)
    start = _balance(client, headers)
    payable = _payable(client, headers, renta, amount="3000", tax_rate="0")
    for _ in range(3):
        _pay(client, headers, payable, account, "1000")
    payments = _payments(client, headers, payable)
    for i, payment in enumerate(payments[:2], start=1):
        assert _reverse(client, headers, payable["id"], payment["id"]).status_code == 200
        assert _balance(client, headers) == start - Decimal("3000") + Decimal(1000 * i)
    body = client.get(f"/api/payables/{payable['id']}", headers=headers).json()
    assert Decimal(body["amount_paid"]) == Decimal("1000")
    assert body["status"] == "PARTIAL"
    assert _ledger_balanced(client, headers)


# --- Cuentas por cobrar ---


def _receivable(client, headers, ventas, amount="23200", tax_rate="0.16"):
    customer = client.post("/api/customers", headers=headers, json={"name": "Cliente"}).json()
    response = client.post(
        "/api/receivables",
        headers=headers,
        json={
            "customer_id": customer["id"],
            "description": "Estudios de laboratorio",
            "amount": amount,
            "tax_rate": tax_rate,
            "due_date": (date.today() + timedelta(days=30)).isoformat(),
            "category_id": ventas["id"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _collect(client, headers, receivable, account, amount):
    response = client.post(
        f"/api/receivables/{receivable['id']}/collect",
        headers=headers,
        json={"amount": amount, "financial_account_id": account["id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_reversing_one_collection_takes_the_money_back_out(client, db):
    headers, account, _renta, ventas = _setup(client)
    start = _balance(client, headers)
    receivable = _receivable(client, headers, ventas)
    _collect(client, headers, receivable, account, "11600")
    _collect(client, headers, receivable, account, "11600")
    collections = client.get(f"/api/receivables/{receivable['id']}/collections", headers=headers).json()
    assert len(collections) == 2

    response = client.post(
        f"/api/receivables/{receivable['id']}/collections/{collections[0]['id']}/reverse",
        headers=headers,
        json={"reason": "El cliente lo pagó con otra factura"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PARTIAL"
    assert Decimal(body["amount_paid"]) == Decimal("11600")
    assert _balance(client, headers) == start + Decimal("11600")
    assert _ledger_balanced(client, headers)
    stored = db.get(Receivable, receivable["id"])
    db.refresh(stored)
    assert Decimal(stored.tax_collected) == Decimal("1600.00")

    again = client.post(
        f"/api/receivables/{receivable['id']}/collections/{collections[0]['id']}/reverse",
        headers=headers,
        json={"reason": "Otra vez"},
    )
    assert again.status_code == 400


def test_other_tenant_cannot_reverse_a_collection(client):
    headers, account, _renta, ventas = _setup(client)
    receivable = _receivable(client, headers, ventas)
    _collect(client, headers, receivable, account, "1000")
    (collection,) = client.get(f"/api/receivables/{receivable['id']}/collections", headers=headers).json()
    other = auth_headers(register(client, email="otra@example.com", business="Otra"))
    response = client.post(
        f"/api/receivables/{receivable['id']}/collections/{collection['id']}/reverse",
        headers=other,
        json={"reason": "Intento ajeno"},
    )
    assert response.status_code == 404
