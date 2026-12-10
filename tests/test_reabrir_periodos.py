"""Punto 8 de La Fe: el cierre bloquea de verdad y sólo reabre quien la empresa nombre.

Sin nadie nombrado reabre cualquier rol contable (como siempre). En cuanto el
dueño nombra a alguien, sólo esas personas reabren mes y ejercicio. Lo que no
genera póliza (datos de por pagar y por cobrar, cortes de caja) también respeta
el mes cerrado.
"""

from datetime import date, timedelta

from tests.helpers import auth_headers, register

LAST_MONTH = date.today().replace(day=1) - timedelta(days=1)
IN_LAST_MONTH = LAST_MONTH.replace(day=10)
PERIOD = {"year": LAST_MONTH.year, "month": LAST_MONTH.month}


def _member(client, owner, email, name, role):
    created = client.post(
        "/api/organizations/current/members",
        headers=owner,
        json={"email": email, "name": name, "role": role, "password": "supersegura123"},
    )
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={"email": email, "password": "supersegura123"}).json()
    return created.json(), auth_headers(login)


def _team(client):
    owner = auth_headers(register(client, initial_cash="50000"))
    abraham, abraham_h = _member(client, owner, "abraham@example.com", "Abraham", "ADMIN")
    liza, liza_h = _member(client, owner, "liza@example.com", "Liza", "ADMIN")
    jessica, jessica_h = _member(client, owner, "jessica@example.com", "Jessica", "ACCOUNTANT")
    return owner, {
        "abraham": (abraham, abraham_h),
        "liza": (liza, liza_h),
        "jessica": (jessica, jessica_h),
    }


def _flag(client, headers, member, value=True):
    return client.patch(
        f"/api/organizations/current/members/{member['id']}",
        headers=headers,
        json={"can_reopen_periods": value},
    )


def _close(client, headers):
    response = client.post("/api/periods/close", headers=headers, json=PERIOD)
    assert response.status_code == 200, response.text


def _reopen(client, headers):
    return client.post("/api/periods/reopen", headers=headers, json={**PERIOD, "reason": "Corrección"})


def test_without_anyone_named_any_accounting_role_reopens(client):
    owner, team = _team(client)
    _close(client, owner)
    assert client.get("/api/periods/reopeners", headers=owner).json() == {
        "restricted": False,
        "names": [],
        "can_reopen": True,
    }
    assert _reopen(client, team["jessica"][1]).status_code == 200


def test_once_named_only_they_reopen(client):
    owner, team = _team(client)
    assert _flag(client, owner, team["abraham"][0]).status_code == 200
    assert _flag(client, owner, team["liza"][0]).status_code == 200
    _close(client, owner)

    denied = _reopen(client, team["jessica"][1])
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Sólo Abraham o Liza pueden reabrir un periodo cerrado."
    # El dueño sin la marca tampoco: la lista manda.
    assert _reopen(client, owner).status_code == 403
    # Ni el ejercicio.
    year = client.post(
        f"/api/periods/years/{LAST_MONTH.year}/reopen", headers=team["jessica"][1], json={"reason": "Corrección"}
    )
    assert year.status_code == 403

    reopeners = client.get("/api/periods/reopeners", headers=team["jessica"][1]).json()
    assert reopeners == {"restricted": True, "names": ["Abraham", "Liza"], "can_reopen": False}
    assert _reopen(client, team["abraham"][1]).status_code == 200


def test_me_exposes_the_effective_permission(client):
    owner, team = _team(client)

    def me(headers):
        return client.get("/api/me", headers=headers).json()["memberships"][0]["can_reopen_periods"]

    assert me(team["jessica"][1]) is True  # sin nadie nombrado, cualquier rol contable
    _flag(client, owner, team["liza"][0])
    assert me(team["jessica"][1]) is False
    assert me(team["liza"][1]) is True


def test_only_the_owner_or_a_reopener_grants_it(client):
    owner, team = _team(client)
    abraham, abraham_h = team["abraham"]
    liza, _ = team["liza"]

    denied = _flag(client, abraham_h, liza)
    assert denied.status_code == 403
    assert "dueño" in denied.json()["detail"]

    assert _flag(client, owner, abraham).status_code == 200
    granted = _flag(client, abraham_h, liza)
    assert granted.status_code == 200
    assert granted.json()["can_reopen_periods"] is True

    viewer, _ = _member(client, owner, "mira@example.com", "Mira", "MEMBER")
    wrong_role = _flag(client, owner, viewer)
    assert wrong_role.status_code == 400


def test_removing_the_last_one_goes_back_to_the_default(client):
    owner, team = _team(client)
    _flag(client, owner, team["liza"][0])
    _close(client, owner)
    assert _reopen(client, team["jessica"][1]).status_code == 403

    assert _flag(client, owner, team["liza"][0], value=False).status_code == 200
    assert _reopen(client, team["jessica"][1]).status_code == 200


def test_the_owner_can_name_themself(client):
    owner, _team_members = _team(client)
    members = client.get("/api/organizations/current/members", headers=owner).json()["items"]
    me = next(member for member in members if member["is_you"])
    assert _flag(client, owner, me).status_code == 200
    _close(client, owner)
    assert _reopen(client, owner).status_code == 200


def test_the_closed_month_message_names_who_reopens(client):
    owner, team = _team(client)
    _flag(client, owner, team["liza"][0])
    _close(client, owner)
    caja = client.get("/api/accounts", headers=owner).json()[0]
    response = client.post(
        "/api/cash-cuts", headers=owner, json={"financial_account_id": caja["id"], "date": IN_LAST_MONTH.isoformat()}
    )
    assert response.status_code == 400
    assert "pide a Liza que lo reabra" in response.json()["detail"]


# --- Lo que no genera póliza también respeta el cierre ---


def _payable(client, headers):
    renta = next(
        c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json() if c["name"] == "Renta"
    )
    vendor = client.post("/api/vendors", headers=headers, json={"name": "Inmobiliaria Centro"}).json()
    response = client.post(
        "/api/payables",
        headers=headers,
        json={
            "vendor_id": vendor["id"],
            "description": "Renta",
            "amount": "11600",
            "tax_rate": "0.16",
            "date": IN_LAST_MONTH.isoformat(),
            "due_date": (date.today() + timedelta(days=15)).isoformat(),
            "category_id": renta["id"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_payable_of_a_closed_month_keeps_its_data(client):
    owner = auth_headers(register(client, initial_cash="50000"))
    payable = _payable(client, owner)
    _close(client, owner)

    for change in ({"description": "Renta de oficina"}, {"notes": "Otra nota"}, {"reference": "F-1"}):
        response = client.patch(f"/api/payables/{payable['id']}", headers=owner, json=change)
        assert response.status_code == 400, change
        assert "cerrado" in response.json()["detail"]

    # El vencimiento sí: renegociar cuándo se paga no cambia lo declarado.
    later = (date.today() + timedelta(days=45)).isoformat()
    moved = client.patch(f"/api/payables/{payable['id']}", headers=owner, json={"due_date": later})
    assert moved.status_code == 200, moved.text


def test_a_receivable_of_a_closed_month_keeps_its_data(client):
    owner = auth_headers(register(client, initial_cash="50000"))
    ventas = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=owner).json() if c["name"] == "Ventas"
    )
    customer = client.post("/api/customers", headers=owner, json={"name": "Grupo Vega"}).json()
    created = client.post(
        "/api/receivables",
        headers=owner,
        json={
            "customer_id": customer["id"],
            "description": "Factura a crédito",
            "amount": "7000",
            "date": IN_LAST_MONTH.isoformat(),
            "due_date": (date.today() + timedelta(days=15)).isoformat(),
            "category_id": ventas["id"],
        },
    )
    assert created.status_code == 201, created.text
    receivable = created.json()
    assert receivable["date"] == IN_LAST_MONTH.isoformat()
    _close(client, owner)

    response = client.patch(f"/api/receivables/{receivable['id']}", headers=owner, json={"description": "Otra"})
    assert response.status_code == 400
    assert "cerrado" in response.json()["detail"]

    later = (date.today() + timedelta(days=45)).isoformat()
    moved = client.patch(f"/api/receivables/{receivable['id']}", headers=owner, json={"due_date": later})
    assert moved.status_code == 200, moved.text


def test_a_cash_cut_of_a_closed_month_is_neither_opened_nor_counted(client):
    owner = auth_headers(register(client, initial_cash="50000"))
    caja = client.get("/api/accounts", headers=owner).json()[0]
    opened = client.post(
        "/api/cash-cuts", headers=owner, json={"financial_account_id": caja["id"], "date": IN_LAST_MONTH.isoformat()}
    )
    assert opened.status_code == 201, opened.text
    _close(client, owner)

    counted = client.post(
        f"/api/cash-cuts/{opened.json()['id']}/count", headers=owner, json={"counted_amount": "0"}
    )
    assert counted.status_code == 400
    assert "cerrado" in counted.json()["detail"]

    other_day = IN_LAST_MONTH + timedelta(days=1)
    again = client.post(
        "/api/cash-cuts", headers=owner, json={"financial_account_id": caja["id"], "date": other_day.isoformat()}
    )
    assert again.status_code == 400
