"""Inicio «Lo que pide atención hoy»: conteos de pendientes, por empresa."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from tests.test_inicio_hoy import _company, _income, _member, _payable

TODAY = datetime.now(ZoneInfo("America/Mexico_City")).date()


def _attention(client, headers):
    response = client.get("/api/dashboard/attention", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _month_before(day, months):
    first = day.replace(day=1)
    for _ in range(months):
        first = (first - timedelta(days=1)).replace(day=1)
    return first


def test_empty_company_has_nothing_pending(client):
    _org, headers = _company(client)
    body = _attention(client, headers)
    assert body["today"] == TODAY.isoformat()
    assert body["payables"]["overdue_count"] == 0
    assert body["payables"]["upcoming_count"] == 0
    assert body["open_months"] == {"count": 0, "oldest": None}
    assert body["can_close_months"] is True


def test_payables_split_overdue_and_next_seven_days(client):
    _org, headers = _company(client)
    _payable(client, headers, TODAY - timedelta(days=3), "1200.50")
    _payable(client, headers, TODAY, "800")
    _payable(client, headers, TODAY + timedelta(days=7), "100")
    _payable(client, headers, TODAY + timedelta(days=8), "999")  # fuera del horizonte

    payables = _attention(client, headers)["payables"]
    assert payables["overdue_count"] == 1
    assert Decimal(payables["overdue_amount"]) == Decimal("1200.50")
    assert payables["upcoming_count"] == 2
    assert Decimal(payables["upcoming_amount"]) == Decimal("900.00")
    assert payables["upcoming_days"] == 7


def test_upcoming_follows_the_company_lead_time(client):
    _org, headers = _company(client)
    _payable(client, headers, TODAY + timedelta(days=8), "999")
    _payable(client, headers, TODAY + timedelta(days=16), "50")
    saved = client.patch("/api/organizations/current/reminders", headers=headers, json={"due_soon_days": 15})
    assert saved.status_code == 200, saved.text

    payables = _attention(client, headers)["payables"]
    assert payables["upcoming_days"] == 15
    assert payables["upcoming_count"] == 1
    assert Decimal(payables["upcoming_amount"]) == Decimal("999.00")


def test_counts_unclassified_iva_and_open_months(client):
    _org, headers = _company(client)
    two_months_ago = _month_before(TODAY, 2)
    _income(client, headers, two_months_ago, "500")
    _income(client, headers, TODAY, "300")

    body = _attention(client, headers)
    assert body["unclassified"]["income_count"] == 2
    assert body["unclassified"]["expense_count"] == 0
    # Hace dos meses y el mes pasado terminaron y siguen abiertos.
    assert body["open_months"]["count"] == 2
    assert body["open_months"]["oldest"] == two_months_ago.isoformat()

    closed = client.post(
        "/api/periods/close", headers=headers, json={"year": two_months_ago.year, "month": two_months_ago.month}
    )
    assert closed.status_code in (200, 201), closed.text
    after = _attention(client, headers)["open_months"]
    assert after["count"] == 1
    assert after["oldest"] == _month_before(TODAY, 1).isoformat()


def test_member_sees_counts_but_cannot_close_months(client):
    _org, owner = _company(client)
    member = _member(client, owner, "cajera@example.com", "MEMBER")
    assert _attention(client, member)["can_close_months"] is False


def test_attention_never_crosses_companies(client):
    _org_a, headers_a = _company(client, email="a@example.com")
    _org_b, headers_b = _company(client, email="b@example.com")
    _payable(client, headers_a, TODAY - timedelta(days=1), "700")
    _income(client, headers_a, TODAY, "100")

    body_b = _attention(client, headers_b)
    assert body_b["payables"]["overdue_count"] == 0
    assert body_b["unclassified"]["income_count"] == 0
