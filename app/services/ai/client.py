"""Cliente de Anthropic: existe sólo si hay llave.

Toda la plataforma se construye y despliega sin `ANTHROPIC_API_KEY`; cuando
la llave aparece en el `.env` del servidor el asistente se enciende sin tocar
código. La llave se lee al construir el cliente, no al arrancar (`app.config`
ya cargó el `.env` con python-dotenv), y el import del SDK es perezoso para
que las pruebas (cliente falso) no lo necesiten.

El SDK reintenta solo los errores pasajeros (conexión, 408, 409, 429 y 5xx)
con espera exponencial; aquí se fijan cuántas veces y cuánto se espera cada
llamada, y `api_error_detail` traduce lo que aun así falle a un mensaje en
español para el usuario.
"""

from __future__ import annotations

import logging
import os

from app.config import get_settings

ENV_KEY = "ANTHROPIC_API_KEY"
# Lo que trae el `.env` de ejemplo antes de pegar la llave real.
PLACEHOLDER_KEYS = frozenset({"PEGA_AQUI_TU_KEY", "changeme", "tu-llave"})

logger = logging.getLogger("financials.assistant")


def _api_key() -> str:
    return os.getenv(ENV_KEY, "").strip()


def api_key_present() -> bool:
    key = _api_key()
    return bool(key) and key not in PLACEHOLDER_KEYS


def build_client(*, timeout: float | None = None, max_retries: int | None = None):
    """`anthropic.Anthropic` con llave, reintentos y tiempo límite; `None` sin
    llave (nunca levanta)."""
    if not api_key_present():
        return None
    import anthropic

    settings = get_settings()
    return anthropic.Anthropic(
        api_key=_api_key(),
        timeout=settings.ai_timeout_seconds if timeout is None else timeout,
        max_retries=settings.ai_max_retries if max_retries is None else max_retries,
    )


def api_error_detail(exc: Exception) -> tuple[int, str] | None:
    """(status HTTP, mensaje) para un error del SDK de Anthropic; None si no lo es.

    Llega aquí sólo lo que sobrevivió a los reintentos del SDK."""
    try:
        import anthropic
    except ImportError:  # pragma: no cover - el SDK está en requirements
        return None
    if not isinstance(exc, anthropic.APIError):
        return None
    request_id = getattr(exc, "request_id", None)
    logger.warning("anthropic error %s: %s (request-id=%s)", type(exc).__name__, exc, request_id)
    if isinstance(exc, anthropic.AuthenticationError):
        return 503, "La llave de Claude no es válida. Revisa ANTHROPIC_API_KEY en el servidor."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return 503, "La llave de Claude no tiene permiso para este modelo."
    if isinstance(exc, anthropic.NotFoundError):
        return 503, "El modelo configurado en ANTHROPIC_MODEL no existe."
    if isinstance(exc, anthropic.RateLimitError):
        return 429, "Claude está recibiendo demasiadas solicitudes. Intenta de nuevo en un minuto."
    if isinstance(exc, anthropic.APITimeoutError):
        return 504, "Claude tardó demasiado en responder. Intenta de nuevo."
    if isinstance(exc, anthropic.APIConnectionError):
        return 503, "No se pudo conectar con Claude. Intenta de nuevo en un momento."
    if isinstance(exc, anthropic.BadRequestError):
        return 502, "Claude rechazó la solicitud. Avísale a soporte."
    return 502, "Claude no está disponible por ahora. Intenta de nuevo en un momento."
