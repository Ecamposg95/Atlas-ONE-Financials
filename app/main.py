"""Atlas ONE Financials — administración financiera y contable (Atlas Tech).

App FastAPI única: API bajo /api/*, SPA React servida por catch-all (registrado al final).
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.core.company_date import CompanyDayMiddleware
from app.database import engine
from app.services.approvals import CaptureLimitExceeded, NotAnAuthorizer
from app.services.dimensions import DimensionNotFoundError
from app.services.tax_review import TaxReviewRequired

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("financials")

FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
# La imagen escribe aquí la versión con la que se construyó (Dockerfile), por si no llegan las variables.
VERSION_FILE = Path(__file__).resolve().parent.parent / ".version"
DEV_VERSION = "dev"


def version_info() -> tuple[str, str | None]:
    """Versión CalVer (AAAA.MM.DD) y SHA corto del commit.

    Primero APP_VERSION y GIT_SHA (build-args del Dockerfile convertidos en variables); si faltan, el archivo
    .version de la imagen; fuera de una imagen, "dev" y sin SHA.
    """
    version = os.environ.get("APP_VERSION", "").strip()
    sha = os.environ.get("GIT_SHA", "").strip()
    if not version and VERSION_FILE.is_file():
        try:
            lines = VERSION_FILE.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        version = lines[0].strip() if lines else ""
        if not sha and len(lines) > 1:
            sha = lines[1].strip()
    sha = sha[:7].lower() if re.fullmatch(r"[0-9a-fA-F]{7,40}", sha) else ""
    return version or DEV_VERSION, sha or None


def create_app() -> FastAPI:
    settings = get_settings()
    version, _sha = version_info()

    app = FastAPI(
        title="Atlas ONE Financials API",
        version=version,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )

    # «Hoy» de la empresa por petición (lo vencido no usa la fecha del servidor).
    app.add_middleware(CompanyDayMiddleware)

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.exception_handler(TaxReviewRequired)
    async def tax_review_handler(_request: Request, exc: TaxReviewRequired):
        # Una corrección cambia impuestos y falta una confirmación: la propuesta viaja en el cuerpo.
        return JSONResponse(status_code=409, content=exc.body())

    @app.exception_handler(ValueError)
    async def value_error_handler(_request: Request, exc: ValueError):
        # Errores de dominio (reglas financieras) llegan como ValueError con mensaje humano.
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(DimensionNotFoundError)
    async def dimension_not_found_handler(_request: Request, exc: DimensionNotFoundError):
        # Una unidad o contribuyente ajeno o inexistente: 404, como cualquier recurso.
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(CaptureLimitExceeded)
    async def capture_limit_handler(_request: Request, exc: CaptureLimitExceeded):
        # El auxiliar pasó de su límite: no es un error de datos, es de permisos.
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(NotAnAuthorizer)
    async def not_an_authorizer_handler(_request: Request, exc: NotAnAuthorizer):
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(_request: Request, exc: IntegrityError):
        logger.warning("integrity_error: %s", exc.orig)
        return JSONResponse(
            status_code=409,
            content={"detail": "La operación entra en conflicto con datos existentes."},
        )

    @app.get("/api/health", include_in_schema=False)
    def health():
        version, git_sha = version_info()
        return {
            "status": "ok",
            "service": "arca",
            "environment": settings.env,
            "version": version,
            "git_sha": git_sha,
        }

    @app.get("/api/health/deep", include_in_schema=False)
    def health_deep():
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            db_status = "ok"
        except Exception:  # noqa: BLE001 - el healthcheck no debe filtrar detalles
            logger.exception("health_deep: fallo de base de datos")
            db_status = "error"
        status = "ok" if db_status == "ok" else "degraded"
        # 503 sin base: el healthcheck del contenedor y el deploy dependen del código, no del cuerpo.
        return JSONResponse(
            status_code=200 if db_status == "ok" else 503,
            content={"status": status, "database": db_status, "environment": settings.env},
        )

    _register_routers(app)
    _mount_frontend(app)

    logger.info("Atlas Financials iniciada (env=%s)", settings.env)
    return app


def _register_routers(app: FastAPI) -> None:
    # Los routers se agregan conforme avanza el plan (dominios bajo app/domains/).
    from app.routers import api_router

    app.include_router(api_router, prefix="/api")

    # Novedades (R3-16): notas de versión y qué no ha visto cada usuario.
    from app.domains.releases.router import router as releases_router

    app.include_router(releases_router, prefix="/api")


def _mount_frontend(app: FastAPI) -> None:
    """Sirve la SPA construida. El catch-all se registra al final, después de todo /api."""
    if not FRONTEND_DIST.exists():
        return

    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    index_file = FRONTEND_DIST / "index.html"
    raiz = FRONTEND_DIST.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_catch_all(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Recurso no encontrado."})
        # La ruta llega ya decodificada: `..%2f..%2fetc%2fpasswd` es `../../etc/passwd`. Sólo se sirve lo que,
        # resuelto, sigue dentro de la SPA; lo demás recibe el index como cualquier ruta del cliente.
        candidate = (raiz / full_path).resolve()
        if full_path and candidate.is_relative_to(raiz) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index_file)


app = create_app()
