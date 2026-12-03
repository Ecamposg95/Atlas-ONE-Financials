"""Análisis y Reportes no comparan contra lo que había antes de usar Atlas.

El cambio del efectivo en el rango, el de cada cuenta, el del patrimonio
«desde el mes pasado» y los días de cobro «vs hace un mes» parten de una foto
del pasado. Si esa foto es de antes del arranque (la fecha de corte o, sin
ella, la primera operación), el libro aún no tenía los saldos y la diferencia
sólo repetiría la cifra de hoy («+772 %»). La API lo marca con la misma forma
que Inicio: `comparison {available, reason, tracking_start}`.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.domains.dashboard.service import snapshot_comparison
from tests.test_inicio_hoy import TODAY, _company, _income
from tests.test_periodo_inicio import MONTH

BLOCKED = {"available": False, "reason": "before_start", "tracking_start": MONTH.isoformat()}


def _get(client, headers, path, **params):
    response = client.get(path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_regla_de_la_foto_contra_el_arranque():
    start = date(2026, 11, 1)
    assert snapshot_comparison(date(2026, 10, 31), None)["available"] is True
    assert snapshot_comparison(date(2026, 11, 1), start)["available"] is True
    assert snapshot_comparison(date(2026, 10, 31), start) == {
        "available": False,
        "reason": "before_start",
        "tracking_start": start,
    }


def test_con_corte_este_mes_no_hay_comparativo(client):
    _, headers = _company(client)
    _income(client, headers, MONTH, "900000")
    assert client.patch("/api/opening", headers=headers, json={"opening_date": MONTH.isoformat()}).status_code == 200

    series = _get(client, headers, "/api/reports/cash-series", days=30)
    assert series["comparison"] == BLOCKED
    # Las cifras siguen ahí: sólo se marca que no se comparan.
    assert series["points"] and series["accounts"]

    worth = _get(client, headers, "/api/reports/net-worth")
    assert worth["comparison"] == BLOCKED
    assert "change_vs_previous_month" in worth

    aging = _get(client, headers, "/api/reports/aging", kind="receivable")
    assert aging["comparison"] == BLOCKED


def test_con_historia_suficiente_si_se_compara(client):
    _, headers = _company(client)
    first = TODAY - timedelta(days=100)
    _income(client, headers, first, "500")
    _income(client, headers, TODAY, "700")

    expected = {"available": True, "reason": None, "tracking_start": first.isoformat()}
    assert _get(client, headers, "/api/reports/cash-series", days=30)["comparison"] == expected
    assert _get(client, headers, "/api/reports/net-worth")["comparison"] == expected
    assert _get(client, headers, "/api/reports/aging", kind="payable")["comparison"] == expected
    # Un rango que empieza antes de la primera operación ya no se compara.
    assert _get(client, headers, "/api/reports/cash-series", days=180)["comparison"]["available"] is False


def test_empresa_sin_operaciones_compara_sin_problema(client):
    _, headers = _company(client)
    assert _get(client, headers, "/api/reports/cash-series")["comparison"]["available"] is True
    assert _get(client, headers, "/api/reports/net-worth")["comparison"]["tracking_start"] is None
