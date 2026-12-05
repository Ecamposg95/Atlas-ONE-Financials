"""Novedades y versión (R3-16)."""

from __future__ import annotations

import json
import logging
from datetime import date

import pytest

from app.domains.releases import service
from tests.helpers import auth_headers, register


def _write(folder, name, **note):
    (folder / name).write_text(json.dumps(note, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def notas(tmp_path, monkeypatch):
    _write(tmp_path, "2026-11-28-ronda-2.json", fecha="2026-11-28", titulo="Ronda 2", modulo="Varios", cambios=["a"])
    _write(tmp_path, "2026-12-07-busqueda.json", fecha="2026-12-07", titulo="Buscar", modulo="Gastos", cambios=["b"])
    _write(tmp_path, "2026-12-07-apertura.json", fecha="2026-12-07", titulo="Cuadrar", modulo="Cuentas", cambios=["c"])
    _write(tmp_path, "2026-12-01-caja.json", fecha="2026-12-01", titulo="Caja", modulo="Caja", cambios=["d", "e"])
    monkeypatch.setattr(service, "NOVEDADES_DIR", tmp_path)
    return tmp_path


def test_lista_agrupada_la_mas_nueva_primero(client, notas):
    headers = auth_headers(register(client))
    response = client.get("/api/releases", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [group["fecha"] for group in body["items"]] == ["2026-12-07", "2026-12-01", "2026-11-28"]
    assert [nota["id"] for nota in body["items"][0]["notas"]] == ["2026-12-07-apertura", "2026-12-07-busqueda"]
    assert body["items"][1]["notas"][0]["cambios"] == ["d", "e"]
    assert body["total"] == 4
    assert body["latest"] == "2026-12-07"


def test_sin_sesion_no_hay_novedades(client, notas):
    assert client.get("/api/releases").status_code == 401
    assert client.post("/api/releases/seen").status_code == 401


def test_unseen_y_seen_por_usuario(client, notas, db):
    dueno = auth_headers(register(client, email="dueno@example.com"))
    otra = auth_headers(register(client, email="otra@example.com", business="Otra"))

    body = client.get("/api/releases", headers=dueno).json()
    assert body["unseen_count"] == 4 and body["last_seen"] is None
    assert all(group["unseen"] for group in body["items"])

    seen = client.post("/api/releases/seen", headers=dueno)
    assert seen.status_code == 200, seen.text
    assert seen.json()["unseen_count"] == 0
    assert seen.json()["last_seen"] == "2026-12-07"

    # La marca es del usuario: otra persona sigue con todo sin ver.
    assert client.get("/api/releases", headers=otra).json()["unseen_count"] == 4

    # Una nota nueva aparece como no vista sólo ella.
    _write(notas, "2026-12-10-prestamos.json", fecha="2026-12-10", titulo="Préstamos", modulo="Patrimonio", cambios=["f"])
    body = client.get("/api/releases", headers=dueno).json()
    assert body["unseen_count"] == 1
    assert [group["unseen"] for group in body["items"]] == [True, False, False, False]
    assert body["items"][0]["notas"][0]["unseen"] is True


def test_seen_no_retrocede_la_marca(client, notas, db):
    auth = register(client)
    headers = auth_headers(auth)
    client.post("/api/releases/seen", headers=headers)
    for path in notas.glob("2026-12-07-*.json"):
        path.unlink()
    body = client.post("/api/releases/seen", headers=headers).json()
    assert body["last_seen"] == "2026-12-07"


def test_json_invalido_se_omite_y_se_registra(client, notas, caplog, monkeypatch):
    # En CI, `alembic upgrade` (fileConfig) apaga los loggers ya creados; en
    # producción corre en otro proceso, antes de uvicorn.
    monkeypatch.setattr(logging.getLogger("financials.releases"), "disabled", False)
    (notas / "2026-12-02-roto.json").write_text("{no es json", encoding="utf-8")
    _write(notas, "2026-12-03-sin-cambios.json", fecha="2026-12-03", titulo="X", modulo="Y", cambios=[])
    _write(notas, "2026-12-04-otra-fecha.json", fecha="2026-12-05", titulo="X", modulo="Y", cambios=["z"])
    _write(notas, "nombre-raro.json", fecha="2026-12-04", titulo="X", modulo="Y", cambios=["z"])
    headers = auth_headers(register(client))
    with caplog.at_level(logging.WARNING, logger="financials.releases"):
        response = client.get("/api/releases", headers=headers)
    assert response.status_code == 200
    assert response.json()["total"] == 4
    omitidos = " ".join(record.getMessage() for record in caplog.records)
    for name in ("2026-12-02-roto.json", "2026-12-03-sin-cambios.json", "2026-12-04-otra-fecha.json", "nombre-raro.json"):
        assert name in omitidos


def test_sin_carpeta_la_lista_queda_vacia(client, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "NOVEDADES_DIR", tmp_path / "no-existe")
    body = client.get("/api/releases", headers=auth_headers(register(client))).json()
    assert body == {"items": [], "total": 0, "unseen_count": 0, "latest": None, "last_seen": None}
    assert client.post("/api/releases/seen", headers=auth_headers(register(client, email="b@example.com"))).status_code == 200


def test_las_notas_del_repo_son_validas(caplog):
    """Cada archivo de novedades/ pasa la validación: un error aquí nunca llega a producción."""
    with caplog.at_level(logging.WARNING, logger="financials.releases"):
        notes = service.load_notes()
    assert not caplog.records, [record.getMessage() for record in caplog.records]
    assert len(notes) == len(list(service.NOVEDADES_DIR.glob("*.json")))
    assert any(note.fecha == date(2026, 11, 28) for _id, note in notes)


def test_health_expone_version_y_sha(client, monkeypatch):
    monkeypatch.setenv("APP_VERSION", "2026.12.07")
    monkeypatch.setenv("GIT_SHA", "ABC1234def5678abc1234def5678abc1234def56")
    body = client.get("/api/health").json()
    assert body["version"] == "2026.12.07"
    assert body["git_sha"] == "abc1234"


def test_health_sin_version_es_dev(client, monkeypatch, tmp_path):
    import app.main as main

    monkeypatch.delenv("APP_VERSION", raising=False)
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.setattr(main, "VERSION_FILE", tmp_path / ".version")
    body = client.get("/api/health").json()
    assert body["version"] == "dev" and body["git_sha"] is None

    # La imagen deja la versión en un archivo por si no llegan las variables.
    (tmp_path / ".version").write_text("2026.12.07\nabc1234\n", encoding="utf-8")
    body = client.get("/api/health").json()
    assert body["version"] == "2026.12.07" and body["git_sha"] == "abc1234"
