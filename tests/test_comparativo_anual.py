"""«vs año pasado» en Inicio sólo contra meses con ventas completas.

La base del año anterior (la línea gris de «Ventas por mes», el «% vs 2025»
del tooltip y el cambio de cada sucursal) sale del histórico importado o de
lo registrado desde el arranque. Un mes anterior a esos datos, o el mes en que
empezaron a medias, no es base: «+772 %» sólo diría que antes no se registraba.
"""

from __future__ import annotations

from datetime import date

from app.domains.analytics.series import comparable_from
from tests.test_historico_series import CUTOFF, LAST_YEAR, TODAY, _company, _hist, _income, _series
from tests.test_inicio_hoy import _branches, _hist_unit, _unit
from tests.test_inicio_hoy import _company as _company_hoy
from tests.test_inicio_hoy import _income as _income_unit


def test_regla_de_base_completa():
    assert comparable_from(None, date(2025, 1, 1)) is True
    assert comparable_from(date(2025, 3, 1), date(2025, 3, 1)) is True
    # Arrancó el 15 de marzo: marzo es parcial, no sirve de base.
    assert comparable_from(date(2025, 3, 15), date(2025, 3, 1)) is False
    assert comparable_from(date(2025, 3, 15), date(2025, 4, 1)) is True


def test_corte_sin_historico_no_compara_contra_el_anio_pasado(client, db):
    organization_id, headers = _company(client)
    _income(client, headers, TODAY, "900")

    result = _series(db, organization_id, compare="previous_year")
    assert result["previous"] == []
    assert result["comparison"] == {"available": False, "reason": "before_start", "tracking_start": CUTOFF}


def test_con_historico_compara_desde_su_primer_mes(client, db):
    organization_id, _headers = _company(client)
    _hist(
        db,
        organization_id,
        [
            ("sales_monthly", "net_sales", date(LAST_YEAR, 3, 1), "10"),
            ("sales_monthly", "net_sales", date(LAST_YEAR, 4, 1), "20"),
        ],
        family="control_general",
    )
    result = _series(db, organization_id, compare="previous_year")
    assert [p["period"] for p in result["previous"]] == [date(LAST_YEAR, 3, 1), date(LAST_YEAR, 4, 1)]
    assert result["comparison"]["available"] is True
    assert result["comparison"]["tracking_start"] == date(LAST_YEAR, 3, 1)


def test_sin_corte_el_mes_en_que_empezaron_no_es_base(client, db):
    organization_id, headers = _company(client, email="demo@example.com", cutoff=None)
    started = date(LAST_YEAR, TODAY.month, 15)
    _income(client, headers, started, "50")
    _income(client, headers, TODAY, "900")

    result = _series(db, organization_id, compare="previous_year")
    # El mes del arranque (a partir del día 15) no se compara completo contra este.
    assert all(p["period"] > started for p in result["previous"])
    assert result["comparison"]["tracking_start"] == started


def test_sucursal_sin_historico_no_da_vs_anio_pasado(client, db):
    _organization_id, headers = _company_hoy(client)
    month = TODAY.replace(day=1)
    villas, caja = _unit(client, headers, "Villas")
    # Una venta capturada el año pasado, antes del corte, no es base: el corte manda.
    _income_unit(client, headers, month.replace(year=month.year - 1), "100", caja["id"])
    assert client.patch("/api/opening", headers=headers, json={"opening_date": month.isoformat()}).status_code == 200
    _income_unit(client, headers, TODAY, "300", caja["id"])

    row = _branches(client, headers)["rows"][0]
    assert row["delta_basis"] != "previous_year"


def test_sucursal_con_historico_parcial_no_compara_el_mes_partido(client, db):
    organization_id, headers = _company_hoy(client)
    month = TODAY.replace(day=1)
    assert client.patch("/api/opening", headers=headers, json={"opening_date": month.isoformat()}).status_code == 200
    villas, caja = _unit(client, headers, "Villas")
    last_year = month.replace(year=month.year - 1)
    # El histórico empieza a medio mes del año pasado: ese mes no es base completa.
    _hist_unit(db, organization_id, villas["id"], [(last_year.replace(day=2), "10")])
    _income_unit(client, headers, TODAY, "300", caja["id"])

    row = _branches(client, headers)["rows"][0]
    assert row["delta_basis"] != "previous_year"
    assert row["delta_pct"] is None
