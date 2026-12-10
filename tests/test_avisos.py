"""Avisos previos de mantenimiento (lista 4 · 12)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.domains.releases import service
from tests.helpers import auth_headers, register

REPO_AVISOS = Path(service.__file__).resolve().parents[3] / "avisos"


def _write(folder, name, **notice):
    (folder / name).write_text(json.dumps(notice, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def avisos(tmp_path, monkeypatch):
    # Sin zona: hora del centro de México (UTC−6). 7:00–8:00 local = 13:00–14:00 UTC.
    _write(
        tmp_path,
        "2026-12-11-mantenimiento.json",
        titulo="Mantenimiento el jueves",
        mensaje="El jueves 11 de 7:00 a 8:00 la app puede no responder unos minutos.",
        desde="2026-12-09T07:00:00",
        hasta="2026-12-11T08:00:00",
    )
    _write(
        tmp_path,
        "2026-12-20-otro.json",
        titulo="Otro",
        mensaje="Más adelante.",
        desde="2026-12-18T00:00:00-06:00",
        hasta="2026-12-20T09:00:00-06:00",
    )
    _write(tmp_path, "2026-12-01-roto.json", titulo="Sin fechas", mensaje="x")
    _write(
        tmp_path,
        "2026-12-02-al-reves.json",
        titulo="Al revés",
        mensaje="x",
        desde="2026-12-03T00:00:00",
        hasta="2026-12-02T00:00:00",
    )
    _write(tmp_path, "mal-nombre.json", titulo="x", mensaje="x", desde="2026-12-01T00:00:00", hasta="2027-01-01T00:00:00")
    monkeypatch.setattr(service, "AVISOS_DIR", tmp_path)
    return tmp_path


def _utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def test_solo_los_vigentes(avisos):
    ids = lambda now: [item.id for item in service.active_notices(now=now).items]  # noqa: E731
    assert ids(_utc(2026, 12, 9, 12, 59)) == []  # 6:59 en México
    assert ids(_utc(2026, 12, 9, 13, 0)) == ["2026-12-11-mantenimiento"]
    assert ids(_utc(2026, 12, 11, 14, 0)) == ["2026-12-11-mantenimiento"]  # 8:00 en punto, todavía
    assert ids(_utc(2026, 12, 11, 14, 1)) == []
    assert ids(_utc(2026, 12, 19, 12, 0)) == ["2026-12-20-otro"]


def test_los_mal_formados_se_omiten(avisos):
    assert [notice_id for notice_id, _ in service.load_notices()] == [
        "2026-12-11-mantenimiento",
        "2026-12-20-otro",
    ]


def test_endpoint_pide_sesion_y_devuelve_vigentes(client, avisos, monkeypatch):
    monkeypatch.setattr(
        service,
        "active_notices",
        lambda now=None, directory=None, _real=service.active_notices: _real(now=_utc(2026, 12, 10, 18, 0)),
    )
    assert client.get("/api/releases/notices").status_code == 401
    headers = auth_headers(register(client))
    response = client.get("/api/releases/notices", headers=headers)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["id"] for item in items] == ["2026-12-11-mantenimiento"]
    assert items[0]["titulo"] == "Mantenimiento el jueves"


def test_sin_carpeta_no_hay_avisos(tmp_path):
    assert service.active_notices(directory=tmp_path / "no-existe").items == []


def test_los_avisos_del_repo_son_validos():
    """Lo que esté en avisos/ tiene que cargarse: si no, CI lo detiene antes de producción."""
    files = {path.stem for path in REPO_AVISOS.glob("*.json")}
    assert {notice_id for notice_id, _ in service.load_notices(REPO_AVISOS)} == files
