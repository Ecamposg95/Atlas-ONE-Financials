"""La tabla de amortización vence el día de pago pactado, no el día en que inició el crédito."""

from datetime import date
from decimal import Decimal

from app.domains.loans.service import amortization_schedule
from tests.helpers import auth_headers, register


def test_schedule_uses_the_payment_day(client):
    body = register(client, email="dueno@example.com", initial_cash="100000")
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    response = client.post(
        "/api/loans",
        headers=headers,
        json={
            "lender": "BBVA",
            "description": "Crédito",
            "principal": "12000",
            "annual_rate": "0.12",
            "term_months": 3,
            "start_date": "2026-01-03",
            "payment_day": 20,
            "financial_account_id": account["id"],
        },
    )
    assert response.status_code == 201, response.text
    loan = response.json()

    rows = client.get(f"/api/loans/{loan['id']}/schedule", headers=headers).json()["rows"]

    assert [row["due_date"] for row in rows] == ["2026-02-20", "2026-03-20", "2026-04-20"]


def test_without_payment_day_keeps_the_start_day():
    rows = amortization_schedule(Decimal("1000"), Decimal("0"), 2, date(2026, 1, 31))
    # Sin día pactado, el de inicio topado a 28 para que exista en febrero.
    assert [row["due_date"] for row in rows] == [date(2026, 2, 28), date(2026, 3, 28)]
