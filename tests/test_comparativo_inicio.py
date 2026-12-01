"""Inicio no compara contra lo que pasó antes de que la empresa usara Atlas.

Si el periodo anterior cae completo o en su mayoría antes del arranque (la
fecha de corte o, sin ella, la primera operación registrada), «+$833 mil
contra $45 mil» o «+127 %» sólo dicen que antes no se capturaba. Una
sucursal sin ventas en el periodo tampoco «cae −100 %».
"""

from __future__ import annotations

from datetime import date

from app.domains.dashboard.period import resolve_period
from app.domains.dashboard.service import comparison_status
from tests.test_inicio_hoy import _company, _income, _unit
from tests.test_periodo_inicio import LAST_MONTH, MONTH, TWO_MONTHS_AGO, _summary


def test_regla_de_comparacion_contra_el_arranque():
    today = date(2026, 11, 30)
    november = resolve_period(today)  # contra el 1–30 de octubre
    assert comparison_status(november, None)["available"] is True
    # Arrancó el 1 de noviembre: octubre completo es de antes.
    blocked = comparison_status(november, date(2026, 11, 1))
    assert blocked == {"available": False, "reason": "before_start", "tracking_start": date(2026, 11, 1)}
    # Arrancó el 3 de octubre: casi todo octubre ya estaba en Atlas.
    assert comparison_status(november, date(2026, 10, 3))["available"] is True
    # Arrancó el 20 de octubre: dos tercios del periodo anterior son de antes.
    assert comparison_status(november, date(2026, 10, 20))["available"] is False
    # Rango libre de una semana, anterior completo después del arranque.
    week = resolve_period(today, start=date(2026, 11, 20), end=date(2026, 11, 26))
    assert comparison_status(week, date(2026, 11, 1))["available"] is True


def test_sin_comparativo_si_el_mes_anterior_es_antes_del_corte(client):
    _, headers = _company(client)
    _income(client, headers, LAST_MONTH, "45251")
    _income(client, headers, MONTH, "900000")
    assert client.patch("/api/opening", headers=headers, json={"opening_date": MONTH.isoformat()}).status_code == 200

    body = _summary(client, headers)
    assert body["comparison"]["available"] is False
    assert body["comparison"]["reason"] == "before_start"
    assert body["comparison"]["tracking_start"] == MONTH.isoformat()
    # Las cifras siguen ahí (otros clientes del API las usan); sólo se marca que no se comparan.
    assert float(body["previous_revenue"]) > 0


def test_sin_corte_el_arranque_es_la_primera_operacion(client):
    _, headers = _company(client)
    _income(client, headers, LAST_MONTH, "500")
    _income(client, headers, MONTH, "700")

    # Este mes contra el anterior: el anterior ya estaba en Atlas.
    assert _summary(client, headers)["comparison"] == {
        "available": True,
        "reason": None,
        "tracking_start": LAST_MONTH.isoformat(),
    }
    # El mes pasado contra el antepasado, que es previo a la primera operación.
    assert _summary(client, headers, period="last_month")["comparison"]["available"] is False


def test_empresa_sin_operaciones_compara_sin_problema(client):
    _, headers = _company(client)
    assert _summary(client, headers)["comparison"] == {"available": True, "reason": None, "tracking_start": None}


def test_sucursal_sin_ventas_no_cae_cien_por_ciento(client):
    _, headers = _company(client)
    villas, caja = _unit(client, headers, "Villas")
    _income(client, headers, TWO_MONTHS_AGO, "400", caja["id"])

    response = client.get("/api/dashboard/today", headers=headers, params={"period": "last_month"})
    assert response.status_code == 200, response.text
    row = response.json()["branches"]["rows"][0]
    assert row["name"] == "Villas" and row["sales"] == "0.00"
    assert row["delta_pct"] is None and row["delta_basis"] is None


def test_estado_de_resultados_dice_desde_cuando_comparar(client):
    _, headers = _company(client)
    assert client.patch("/api/opening", headers=headers, json={"opening_date": MONTH.isoformat()}).status_code == 200
    body = client.get("/api/reports/profit-loss", headers=headers).json()
    assert body["tracking_start"] == MONTH.isoformat()
