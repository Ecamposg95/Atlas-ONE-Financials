"""HU-10.a · Selector de periodo en el resumen de Inicio.

Las cifras de periodo (ventas, gastos, utilidad, categorías, ventas por
sucursal) siguen el periodo elegido; dinero, pagos de la semana y pendientes
son de hoy. Por defecto, el mes en curso de la empresa.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.domains.dashboard.period import MAX_PERIOD_DAYS, PeriodError, previous_period, resolve_period
from tests.helpers import auth_headers, register
from tests.test_inicio_hoy import TODAY, _category, _company, _income, _unit

MONTH = TODAY.replace(day=1)
LAST_MONTH = (MONTH - timedelta(days=1)).replace(day=1)
LAST_MONTH_END = MONTH - timedelta(days=1)
TWO_MONTHS_AGO = (LAST_MONTH - timedelta(days=1)).replace(day=1)


def _summary(client, headers, **params):
    response = client.get("/api/dashboard/summary", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _expense(client, headers, when: date, amount: str, category: str = "Renta"):
    account = client.get("/api/accounts", headers=headers).json()[0]
    response = client.post(
        "/api/expenses",
        headers=headers,
        json={
            "date": when.isoformat(),
            "description": category,
            "amount": amount,
            "category_id": _category(client, headers, category, "EXPENSE")["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )
    assert response.status_code == 201, response.text


# --- Resolución del periodo (puro) -----------------------------------------


def test_atajos_se_resuelven_con_la_fecha_de_la_empresa():
    today = date(2026, 11, 30)
    assert (resolve_period(today).start, resolve_period(today).end) == (date(2026, 11, 1), today)
    assert resolve_period(today).is_default and resolve_period(today, "this_month").is_default
    last = resolve_period(today, "last_month")
    assert (last.start, last.end, last.is_default) == (date(2026, 10, 1), date(2026, 10, 31), False)
    quarter = resolve_period(today, "quarter")
    assert (quarter.start, quarter.end) == (date(2026, 10, 1), today)
    year = resolve_period(today, "year")
    assert (year.start, year.end) == (date(2026, 1, 1), today)


def test_comparacion_es_el_periodo_anterior_de_la_misma_duracion():
    # Mes a la fecha: los mismos días del mes anterior.
    assert previous_period(date(2026, 11, 1), date(2026, 11, 10)) == (date(2026, 10, 1), date(2026, 10, 10))
    # Mes completo contra mes completo, aunque tengan distintos días.
    assert previous_period(date(2026, 10, 1), date(2026, 10, 31)) == (date(2026, 9, 1), date(2026, 9, 30))
    assert previous_period(date(2026, 3, 1), date(2026, 3, 31)) == (date(2026, 2, 1), date(2026, 2, 28))
    # Trimestre a la fecha: el trimestre anterior, mismos días.
    assert previous_period(date(2026, 10, 1), date(2026, 11, 30)) == (date(2026, 7, 1), date(2026, 8, 30))
    # Año a la fecha: el mismo tramo del año anterior.
    assert previous_period(date(2026, 1, 1), date(2026, 11, 30)) == (date(2025, 1, 1), date(2025, 11, 30))
    # Rango libre: los mismos días inmediatamente anteriores.
    assert previous_period(date(2026, 11, 10), date(2026, 11, 16)) == (date(2026, 11, 3), date(2026, 11, 9))


def test_rango_invalido_se_rechaza():
    today = date(2026, 11, 30)
    with pytest.raises(PeriodError):
        resolve_period(today, start=date(2026, 11, 2), end=date(2026, 11, 1))
    with pytest.raises(PeriodError):
        resolve_period(today, start=date(2026, 11, 2))
    with pytest.raises(PeriodError):
        resolve_period(today, start=date(2025, 1, 1), end=date(2025, 1, 1) + timedelta(days=MAX_PERIOD_DAYS))
    custom = resolve_period(today, "year", start=date(2026, 5, 1), end=date(2026, 5, 31))
    assert custom.preset == "custom" and not custom.is_default  # el rango gana al atajo


# --- API ------------------------------------------------------------------


def test_por_defecto_es_el_mes_en_curso(client):
    _, headers = _company(client)
    period = _summary(client, headers)["period"]
    assert period["preset"] == "this_month"
    assert period["start"] == MONTH.isoformat() and period["end"] == TODAY.isoformat()
    assert period["days"] == TODAY.day
    today_period = client.get("/api/dashboard/today", headers=headers).json()["period"]
    assert today_period == period


@pytest.mark.parametrize(
    "params, message",
    [
        ({"start": "2026-11-10", "end": "2026-11-01"}, "posterior"),
        ({"start": "2026-11-10"}, "inicial y la final"),
        ({"start": "2024-01-01", "end": "2026-01-01"}, "máximo"),
    ],
)
def test_validacion_del_rango(client, params, message):
    _, headers = _company(client)
    for path in ("/api/dashboard/summary", "/api/dashboard/today"):
        response = client.get(path, headers=headers, params=params)
        assert response.status_code == 422, response.text
        assert message in response.json()["detail"]
    assert client.get("/api/dashboard/summary", headers=headers, params={"period": "semana"}).status_code == 422


def test_cifras_siguen_el_rango(client):
    _, headers = _company(client, initial_cash="100000")
    _income(client, headers, TODAY, "300")
    _income(client, headers, LAST_MONTH, "1000")
    _income(client, headers, TWO_MONTHS_AGO, "7000")
    _expense(client, headers, LAST_MONTH_END, "400")

    this_month = _summary(client, headers)
    assert Decimal(str(this_month["monthly_revenue"])) == Decimal("300")

    last = _summary(client, headers, period="last_month")
    assert last["period"]["start"] == LAST_MONTH.isoformat() and last["period"]["end"] == LAST_MONTH_END.isoformat()
    assert Decimal(str(last["monthly_revenue"])) == Decimal("1000")
    assert Decimal(str(last["monthly_expenses"])) > 0
    assert Decimal(str(last["monthly_profit"])) == Decimal(str(last["monthly_revenue"])) - Decimal(str(last["monthly_expenses"]))
    # La comparación es el mes anterior completo: ahí está la venta de hace dos meses.
    assert last["period"]["previous_start"] == TWO_MONTHS_AGO.isoformat()
    assert Decimal(str(last["previous_revenue"])) == Decimal("7000")
    # Las categorías de gasto también son del periodo.
    assert [row["category"] for row in last["expense_categories"]] == ["Renta"]
    assert this_month["expense_categories"] == []

    one_day = _summary(client, headers, start=LAST_MONTH.isoformat(), end=LAST_MONTH.isoformat())
    assert one_day["period"]["preset"] == "custom" and one_day["period"]["days"] == 1
    assert Decimal(str(one_day["monthly_revenue"])) == Decimal("1000")

    year = _summary(client, headers, period="year")
    expected = sum(
        (Decimal(v) for d, v in ((TODAY, "300"), (LAST_MONTH, "1000"), (TWO_MONTHS_AGO, "7000")) if d.year == TODAY.year),
        Decimal("0"),
    )
    assert Decimal(str(year["monthly_revenue"])) == expected

    # Lo que es de hoy no cambia con el periodo.
    assert this_month["cash"] == last["cash"] == year["cash"]


def test_periodo_aislado_por_empresa(client):
    _, headers_a = _company(client, initial_cash="5000")
    _income(client, headers_a, LAST_MONTH, "9999")
    headers_b = auth_headers(register(client, email="otra@example.com", initial_cash="1000"))
    other = _summary(client, headers_b, period="last_month")
    assert Decimal(str(other["monthly_revenue"])) == Decimal("0")
    branches = client.get("/api/dashboard/today", headers=headers_b, params={"period": "last_month"}).json()["branches"]
    assert branches["rows"] == []


def test_sucursales_siguen_el_periodo_y_lo_de_hoy_no(client):
    _, headers = _company(client)
    villas, caja = _unit(client, headers, "Villas")
    _income(client, headers, TODAY, "300", caja["id"])
    _income(client, headers, LAST_MONTH, "800", caja["id"])
    _income(client, headers, TWO_MONTHS_AGO, "400", caja["id"])

    default = client.get("/api/dashboard/today", headers=headers).json()
    assert default["branches"]["start"] is None and default["branches"]["month"] == MONTH.isoformat()

    response = client.get("/api/dashboard/today", headers=headers, params={"period": "last_month"})
    assert response.status_code == 200, response.text
    body = response.json()
    branches = body["branches"]
    assert branches["month"] is None
    assert branches["start"] == LAST_MONTH.isoformat() and branches["end"] == LAST_MONTH_END.isoformat()
    row = branches["rows"][0]
    assert row["name"] == "Villas" and row["sales"] == "800.00"
    # Sin dato del año pasado: contra el mes anterior (400 → 800 = +100%).
    assert row["delta_basis"] == "previous_period" and row["delta_pct"] == "100.00"
    # Dinero y semana son de hoy, elijas el periodo que elijas.
    assert body["money"] == default["money"] and body["week"] == default["week"]
