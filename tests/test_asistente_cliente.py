"""Cliente de Anthropic: llave, modelo, reintentos, errores y bitácora de tokens.

Todo con cliente falso o sin red: ninguna prueba gasta tokens. La llamada
real vive en `scripts/test_agent.py`.
"""

from __future__ import annotations

import logging

import anthropic
import pytest

from app.config import _build_settings
from app.domains.assistant.router import get_ai_client
from app.main import app as fastapi_app
from app.services.ai import client as ai_client
from tests.helpers import auth_headers, register
from tests.test_asistente_runtime import _text, _turn

try:  # anthropic 1.x+ usa httpx2; versiones anteriores, httpx
    import httpx2 as _http
except ImportError:  # pragma: no cover
    import httpx as _http

_REQUEST = _http.Request("POST", "https://api.anthropic.com/v1/messages")


def _status_error(cls, status):
    return cls("falló", response=_http.Response(status, request=_REQUEST), body=None)


# --- Llave y modelo ---------------------------------------------------------


@pytest.mark.parametrize("value", ["", "   ", "PEGA_AQUI_TU_KEY"])
def test_sin_llave_o_con_la_de_ejemplo_no_hay_cliente(monkeypatch, value):
    monkeypatch.setenv("ANTHROPIC_API_KEY", value)
    assert ai_client.api_key_present() is False
    assert ai_client.build_client() is None


def test_con_llave_el_cliente_lleva_reintentos_y_tiempo_limite(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-prueba")
    client = ai_client.build_client()
    assert isinstance(client, anthropic.Anthropic)
    assert client.max_retries == 3
    assert client.timeout == 120.0
    custom = ai_client.build_client(timeout=5, max_retries=0)
    assert (custom.timeout, custom.max_retries) == (5, 0)


def test_modelo_por_omision_es_haiku_y_anthropic_model_manda(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    assert _build_settings().ai_model == "claude-haiku-5-5"
    monkeypatch.setenv("AI_MODEL", "claude-sonnet-5-5")
    assert _build_settings().ai_model == "claude-sonnet-5-5"
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    assert _build_settings().ai_model == "claude-opus-5-5"
    monkeypatch.setenv("AI_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("AI_MAX_RETRIES", "5")
    settings = _build_settings()
    assert (settings.ai_timeout_seconds, settings.ai_max_retries) == (30.0, 5)


# --- Errores ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "status", "fragment"),
    [
        (_status_error(anthropic.AuthenticationError, 401), 503, "llave"),
        (_status_error(anthropic.NotFoundError, 404), 503, "ANTHROPIC_MODEL"),
        (_status_error(anthropic.RateLimitError, 429), 429, "demasiadas"),
        (_status_error(anthropic.InternalServerError, 500), 502, "no está disponible"),
        (anthropic.APITimeoutError(request=_REQUEST), 504, "tardó"),
        (anthropic.APIConnectionError(request=_REQUEST), 503, "conectar"),
    ],
)
def test_errores_del_sdk_se_traducen(exc, status, fragment):
    code, detail = ai_client.api_error_detail(exc)
    assert code == status and fragment in detail


def test_otros_errores_no_se_tocan():
    assert ai_client.api_error_detail(ValueError("x")) is None


class _FailingAnthropic:
    """Como si el SDK ya hubiera agotado sus reintentos."""

    def __init__(self, exc):
        self.exc = exc

    @property
    def messages(self):
        return self

    def create(self, **_kw):
        raise self.exc


class _ScriptedAnthropic(_FailingAnthropic):
    def __init__(self, turns):
        self.turns = list(turns)

    def create(self, **_kw):
        return self.turns.pop(0)


def _conversation(client):
    headers = auth_headers(register(client, initial_cash="1000"))
    conv_id = client.post("/api/assistant/conversations", headers=headers).json()["id"]
    return headers, conv_id


def test_limite_de_tasa_responde_429_y_libera_la_conversacion(client):
    headers, conv_id = _conversation(client)
    fastapi_app.dependency_overrides[get_ai_client] = lambda: _FailingAnthropic(
        _status_error(anthropic.RateLimitError, 429)
    )
    try:
        response = client.post(f"/api/assistant/conversations/{conv_id}/messages", headers=headers, json={"text": "hola"})
    finally:
        fastapi_app.dependency_overrides.pop(get_ai_client, None)
    assert response.status_code == 429
    assert "demasiadas" in response.json()["detail"]
    assert client.get(f"/api/assistant/conversations/{conv_id}", headers=headers).json()["busy"] is False


# --- Tokens en la bitácora ---------------------------------------------------


def test_cada_llamada_deja_sus_tokens_en_el_log(client, caplog, monkeypatch):
    # En CI, `alembic upgrade` (fileConfig) apaga los loggers ya creados; en
    # producción corre en otro proceso, antes de uvicorn.
    monkeypatch.setattr(logging.getLogger("financials.assistant"), "disabled", False)
    headers, conv_id = _conversation(client)
    scripted = _ScriptedAnthropic([_turn([_text("Tienes $1,000.")], stop_reason="end_turn", input_tokens=1200, output_tokens=80)])
    fastapi_app.dependency_overrides[get_ai_client] = lambda: scripted
    try:
        with caplog.at_level(logging.INFO, logger="financials.assistant"):
            response = client.post(
                f"/api/assistant/conversations/{conv_id}/messages", headers=headers, json={"text": "¿cuánto tengo?"}
            )
    finally:
        fastapi_app.dependency_overrides.pop(get_ai_client, None)
    assert response.status_code == 200, response.text
    lines = [r.getMessage() for r in caplog.records if r.name == "financials.assistant" and "assistant call" in r.getMessage()]
    assert len(lines) == 1
    assert "model=claude-haiku-5-5" in lines[0]
    assert "input_tokens=1200" in lines[0] and "output_tokens=80" in lines[0]
