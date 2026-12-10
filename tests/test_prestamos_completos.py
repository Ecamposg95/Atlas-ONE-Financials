"""L4-7 · Préstamos completos: capital, interés, IVA y seguro por separado, con
el tratamiento que decida la contadora en cada préstamo (ninguno se supone).

Además: revertir un pago y cancelar un préstamo con póliza espejo (invariante 17).
"""

from decimal import Decimal

from tests.helpers import auth_headers, register

D = Decimal


def _setup(client, email="dueno@example.com"):
    headers = auth_headers(register(client, email=email, initial_cash="100000"))
    account = client.get("/api/accounts", headers=headers).json()[0]
    return headers, account


def _loan(client, headers, account, **overrides):
    payload = {
        "lender": "Santander",
        "description": "Crédito simple",
        "principal": "120000",
        "annual_rate": "0.24",
        "term_months": 12,
        "start_date": "2026-01-01",
        "payment_day": 15,
        "financial_account_id": account["id"],
    }
    payload.update(overrides)
    response = client.post("/api/loans", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _pay(client, headers, loan, account, amount, date="2026-02-15", **extra):
    return client.post(
        f"/api/loans/{loan['id']}/pay",
        headers=headers,
        json={"amount": amount, "financial_account_id": account["id"], "date": date, **extra},
    )


def _balances(client, headers) -> dict[str, Decimal]:
    rows = client.get("/api/accounting/trial-balance", headers=headers).json()["rows"]
    return {row["code"]: D(str(row["debit"])) - D(str(row["credit"])) for row in rows}


def _cash(client, headers, account) -> Decimal:
    return D(str(client.get(f"/api/accounts/{account['id']}", headers=headers).json()["current_balance"]))


def _member_headers(client, headers, email, role):
    response = client.post(
        "/api/organizations/current/members",
        headers=headers,
        json={"email": email, "name": "Alguien", "role": role, "password": "supersegura123"},
    )
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "supersegura123"}).json()
    return {"Authorization": f"Bearer {login['access_token']}", "X-Organization-ID": headers["X-Organization-ID"]}


def test_prestamo_sin_tratamiento_paga_igual_que_antes(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account)
    assert loan["interest_vat_mode"] == "NONE"
    assert loan["insurance_mode"] == "NONE"

    payment = _pay(client, headers, loan, account, "11400").json()
    assert D(payment["interest_part"]) == D("2400")
    assert D(payment["principal_part"]) == D("9000")
    assert D(payment["interest_vat"]) == 0
    assert D(payment["insurance"]) == 0
    assert payment["installment_number"] == 1

    balances = _balances(client, headers)
    assert balances.get("1190", D("0")) == 0
    assert balances.get("5920", D("0")) == 0
    assert balances["5900"] == D("2400")


def test_iva_sobre_interes_y_seguro_a_gasto_separan_cuentas(client):
    headers, account = _setup(client)
    loan = _loan(
        client,
        headers,
        account,
        contract_folio="CS-2026-001",
        interest_vat_mode="ON_INTEREST",
        insurance_mode="EXPENSE",
        insurance_amount="350",
    )
    assert loan["contract_folio"] == "CS-2026-001"
    suggested = client.get(f"/api/loans/{loan['id']}/suggest-payment", headers=headers).json()
    assert D(suggested["interest"]) == D("2400")
    assert D(suggested["interest_vat"]) == D("384.00")
    assert D(suggested["insurance"]) == D("350.00")

    cash_before = _cash(client, headers, account)
    # El banco cobra 12,134: capital 9,000 + interés 2,400 + IVA 384 + seguro 350.
    payment = _pay(client, headers, loan, account, "12134").json()
    assert D(payment["principal_part"]) == D("9000")
    assert D(payment["interest_vat"]) == D("384")
    assert D(payment["insurance"]) == D("350")
    assert payment["insurance_mode"] == "EXPENSE"

    balances = _balances(client, headers)
    assert balances["5900"] == D("2400")
    assert balances["1190"] == D("384")
    assert balances["5920"] == D("350")
    assert balances.get("1350", D("0")) == 0
    assert balances["2300"] == D("-111000")
    assert _cash(client, headers, account) == cash_before - D("12134")

    # Sólo interés y seguro son gasto: el IVA es acreditable y el capital baja la deuda.
    pl = client.get("/api/reports/profit-loss?start=2026-02-01&end=2026-02-28", headers=headers).json()
    assert D(str(pl["total_expenses"])) == D("2750")


def test_desglose_capturado_respeta_al_banco_y_seguro_anticipado_va_a_1350(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account, insurance_mode="PREPAID", insurance_amount="1200")
    # El estado de cuenta dice otra cosa que la tabla: se respeta lo capturado.
    payment = _pay(client, headers, loan, account, "12000", interest="2390.50", interest_vat="0", insurance="1200").json()
    assert D(payment["interest_part"]) == D("2390.50")
    assert D(payment["insurance"]) == D("1200")
    assert D(payment["principal_part"]) == D("8409.50")

    balances = _balances(client, headers)
    assert balances["1350"] == D("1200")
    assert balances.get("5920", D("0")) == 0
    loans = client.get("/api/loans", headers=headers).json()["items"]
    assert D(str(loans[0]["prepaid_insurance"])) == D("1200")


def test_devengar_seguro_del_mes_es_idempotente(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account, insurance_mode="PREPAID", insurance_amount="300")
    _pay(client, headers, loan, account, "12000", insurance="1200")

    url = f"/api/loans/{loan['id']}/insurance-accruals"
    first = client.post(url, headers=headers, json={"year": 2026, "month": 2})
    assert first.status_code == 201, first.text
    assert D(first.json()["amount"]) == D("300")
    again = client.post(url, headers=headers, json={"year": 2026, "month": 2})
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]

    balances = _balances(client, headers)
    assert balances["5920"] == D("300")
    assert balances["1350"] == D("900")
    assert len(client.get(url, headers=headers).json()["items"]) == 1

    too_much = client.post(url, headers=headers, json={"year": 2026, "month": 3, "amount": "5000"})
    assert too_much.status_code == 400


def test_seguro_en_un_prestamo_sin_seguro_se_rechaza(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account)
    response = _pay(client, headers, loan, account, "12000", insurance="100")
    assert response.status_code == 400
    assert "seguro" in response.json()["detail"]


def test_tabla_respeta_dia_de_pago_y_desglosa(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account, interest_vat_mode="ON_INTEREST", insurance_mode="EXPENSE", insurance_amount="100")
    schedule = client.get(f"/api/loans/{loan['id']}/schedule", headers=headers).json()
    rows = schedule["rows"]
    assert [row["due_date"] for row in rows[:2]] == ["2026-02-15", "2026-03-15"]
    first = rows[0]
    assert D(str(first["interest_vat"])) == D("384.00")
    assert D(str(first["insurance"])) == D("100.00")
    assert D(str(first["total"])) == D(str(first["payment"])) + D("484.00")
    assert rows[-1]["balance"] in (0, "0", "0.00")


def test_revertir_pago_restaura_deuda_y_banco(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account, interest_vat_mode="ON_INTEREST")
    cash_before = _cash(client, headers, account)
    balances_before = _balances(client, headers)
    payment = _pay(client, headers, loan, account, "11784").json()
    assert _cash(client, headers, account) == cash_before - D("11784")

    url = f"/api/loans/{loan['id']}/payments/{payment['id']}/reverse"
    assert client.post(url, headers=headers, json={"reason": "x"}).status_code == 422
    response = client.post(url, headers=headers, json={"reason": "El banco lo rechazó"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "REVERSED"

    assert _cash(client, headers, account) == cash_before
    after = _balances(client, headers)
    for code in ("2300", "5900", "1190", "1100"):
        assert after.get(code, D("0")) == balances_before.get(code, D("0")), code
    loans = client.get("/api/loans", headers=headers).json()["items"]
    assert D(str(loans[0]["outstanding"])) == D("120000")
    assert client.post(url, headers=headers, json={"reason": "Otra vez"}).status_code == 400

    # El siguiente pago vuelve a ser la cuota 1.
    suggested = client.get(f"/api/loans/{loan['id']}/suggest-payment", headers=headers).json()
    assert suggested["installment_number"] == 1


def test_revertir_un_pago_que_liquido_reactiva_el_prestamo(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account, principal="1000", annual_rate="0", term_months=1)
    payment = _pay(client, headers, loan, account, "1000").json()
    assert client.get("/api/loans", headers=headers).json()["items"][0]["status"] == "PAID"
    url = f"/api/loans/{loan['id']}/payments/{payment['id']}/reverse"
    assert client.post(url, headers=headers, json={"reason": "Pago duplicado"}).status_code == 200
    assert client.get("/api/loans", headers=headers).json()["items"][0]["status"] == "ACTIVE"


def test_cancelar_prestamo_con_poliza_espejo(client):
    headers, account = _setup(client)
    cash_before = _cash(client, headers, account)
    loan = _loan(client, headers, account)
    payment = _pay(client, headers, loan, account, "11400").json()

    cancel = f"/api/loans/{loan['id']}/cancel"
    blocked = client.post(cancel, headers=headers, json={"reason": "Se capturó dos veces"})
    assert blocked.status_code == 400
    assert "pagos" in blocked.json()["detail"]

    client.post(
        f"/api/loans/{loan['id']}/payments/{payment['id']}/reverse",
        headers=headers,
        json={"reason": "Se capturó dos veces"},
    )
    response = client.post(cancel, headers=headers, json={"reason": "Se capturó dos veces"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "CANCELLED"
    assert _cash(client, headers, account) == cash_before
    balances = _balances(client, headers)
    assert balances.get("2300", D("0")) == 0

    entries = client.get("/api/accounting/journal-entries?limit=100", headers=headers).json()["items"]
    mirrors = [entry for entry in entries if "Cancelación de préstamo" in (entry["description"] or "")]
    assert len(mirrors) == 1


def test_mes_cerrado_bloquea_revertir(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account)
    payment = _pay(client, headers, loan, account, "11400").json()
    closed = client.post("/api/periods/close", headers=headers, json={"year": 2026, "month": 2})
    assert closed.status_code in (200, 201), closed.text
    response = client.post(
        f"/api/loans/{loan['id']}/payments/{payment['id']}/reverse",
        headers=headers,
        json={"reason": "Corrección tardía"},
    )
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]


def test_roles_y_empresa_propia(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account)
    payment = _pay(client, headers, loan, account, "11400").json()
    member = _member_headers(client, headers, "capturista@example.com", "MEMBER")
    url = f"/api/loans/{loan['id']}/payments/{payment['id']}/reverse"
    assert client.post(url, headers=member, json={"reason": "Sin permiso"}).status_code == 403
    assert client.post(f"/api/loans/{loan['id']}/cancel", headers=member, json={"reason": "Sin permiso"}).status_code == 403

    other_headers, _ = _setup(client, email="otra@example.com")
    assert client.post(url, headers=other_headers, json={"reason": "Intruso"}).status_code == 404
    assert client.get(f"/api/loans/{loan['id']}/suggest-payment", headers=other_headers).status_code == 404


def test_cuotas_proximas_son_solo_lectura(client):
    headers, account = _setup(client)
    loan = _loan(client, headers, account, start_date="2026-12-01", payment_day=10)
    payables_before = client.get("/api/payables", headers=headers).json()["total"]
    upcoming = client.get("/api/loans/upcoming?days=366", headers=headers).json()["items"]
    assert upcoming
    assert upcoming[0]["loan_id"] == loan["id"]
    assert upcoming[0]["number"] == 1
    assert client.get("/api/payables", headers=headers).json()["total"] == payables_before


def test_tratamiento_invalido_se_rechaza(client):
    headers, account = _setup(client)
    response = client.post(
        "/api/loans",
        headers=headers,
        json={
            "lender": "X",
            "description": "Y",
            "principal": "1000",
            "term_months": 2,
            "start_date": "2026-01-01",
            "insurance_mode": "MENSUAL",
        },
    )
    assert response.status_code == 422
