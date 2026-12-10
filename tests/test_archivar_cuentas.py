"""Punto 1 de La Fe (ola 4) · Archivar una cuenta con movimientos.

Archivar sólo la oculta: sus movimientos, saldos históricos y reportes se
conservan. Con saldo no se archiva, porque ese dinero desaparecería de la vista
sin dejar de existir en el libro.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from tests.helpers import auth_headers, register

TODAY = datetime.now(ZoneInfo("America/Mexico_City")).date()


def _company(client):
    body = register(client, email="archivar@example.com", business="La Fe", initial_cash="1000")
    return auth_headers(body)


def _account(client, headers, name, kind, opening="0", **extra):
    response = client.post(
        "/api/accounts", headers=headers, json={"name": name, "type": kind, "opening_balance": opening, **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _transfer(client, headers, source, target, amount):
    response = client.post(
        "/api/transactions/transfer",
        headers=headers,
        json={
            "from_account_id": source,
            "to_account_id": target,
            "amount": amount,
            "date": TODAY.isoformat(),
            "description": "Vaciar la cuenta",
        },
    )
    assert response.status_code == 201, response.text


def _archive(client, headers, account_id, active=False):
    return client.patch(f"/api/accounts/{account_id}", headers=headers, json={"active": active})


def _cash(client, headers):
    response = client.get("/api/dashboard/summary", headers=headers)
    assert response.status_code == 200, response.text
    return Decimal(str(response.json()["cash"]))


def test_con_saldo_no_se_archiva(client):
    headers = _company(client)
    bank = _account(client, headers, "Banorte viejo", "BANK", "500")

    response = _archive(client, headers, bank["id"])

    assert response.status_code == 409
    assert "$500.00" in response.json()["detail"]
    listed = {a["id"]: a for a in client.get("/api/accounts", headers=headers).json()}
    assert listed[bank["id"]]["active"] is True


def test_con_movimientos_y_saldo_cero_se_archiva_y_conserva_todo(client):
    headers = _company(client)
    caja = next(a for a in client.get("/api/accounts", headers=headers).json() if a["type"] == "CASH")
    bank = _account(client, headers, "Banorte viejo", "BANK", "500")
    _transfer(client, headers, bank["id"], caja["id"], "500")
    before_cash = _cash(client, headers)

    response = _archive(client, headers, bank["id"])

    assert response.status_code == 200, response.text
    assert response.json()["active"] is False
    # Sigue listada (la pantalla la muestra en «Archivadas») y el Disponible no cambia.
    listed = {a["id"]: a for a in client.get("/api/accounts", headers=headers).json()}
    assert listed[bank["id"]]["active"] is False
    assert _cash(client, headers) == before_cash == Decimal("1500")
    # Sus movimientos siguen consultables.
    moves = client.get(f"/api/transactions?financial_account_id={bank['id']}", headers=headers)
    assert moves.status_code == 200, moves.text
    assert moves.json()["total"] >= 1


def test_archivada_no_recibe_movimientos(client):
    headers = _company(client)
    caja = next(a for a in client.get("/api/accounts", headers=headers).json() if a["type"] == "CASH")
    bank = _account(client, headers, "Banorte viejo", "BANK", "0")
    assert _archive(client, headers, bank["id"]).status_code == 200

    response = client.post(
        "/api/transactions/transfer",
        headers=headers,
        json={
            "from_account_id": caja["id"],
            "to_account_id": bank["id"],
            "amount": "10",
            "date": TODAY.isoformat(),
            "description": "No debería entrar",
        },
    )
    assert response.status_code in (400, 409, 422), response.text


def test_reactivar_siempre_se_puede(client):
    headers = _company(client)
    bank = _account(client, headers, "Banorte viejo", "BANK", "0")
    assert _archive(client, headers, bank["id"]).status_code == 200

    response = _archive(client, headers, bank["id"], active=True)

    assert response.status_code == 200, response.text
    assert response.json()["active"] is True


def test_banco_de_liquidacion_de_un_procesador_no_se_archiva(client):
    headers = _company(client)
    bank = _account(client, headers, "BBVA", "BANK", "0")
    _account(client, headers, "NetPay", "PROCESSOR", settlement_account_id=bank["id"])

    response = _archive(client, headers, bank["id"])

    assert response.status_code == 409
    assert "NetPay" in response.json()["detail"]
