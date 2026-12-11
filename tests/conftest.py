"""Fixtures de tests Atlas Financials — modo dual (patrón Atlas/dasic).

- Con TEST_DATABASE_URL: PostgreSQL real + `alembic upgrade head` (modo CI).
- Sin ella: SQLite en memoria + create_all (modo local rápido).

Los tests marcados @pytest.mark.postgres se omiten en modo SQLite.
"""

from __future__ import annotations

import os
import time

# Los tests calculan "hoy" con date.today(); el servidor usa la fecha de la
# empresa (America/Mexico_City). Sin fijar la zona, entre las 00:00 y las
# 06:00 UTC el "hoy" de los tests es mañana para el servidor.
os.environ["TZ"] = "America/Mexico_City"
time.tzset()

os.environ.setdefault("ENV", "test")
# El asistente en pruebas: modelo fijo y sin llave real, aunque el `.env` local
# traiga una (app.config carga el `.env` sin pisar lo que ya está aquí).
os.environ["ANTHROPIC_MODEL"] = "claude-haiku-5-5"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ.setdefault("DATABASE_URL", "sqlite://")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  # registra todas las tablas en Base.metadata
from app.config import _normalize_database_url
from app.database import Base, get_db
from app.main import app as fastapi_app

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
if TEST_DATABASE_URL:
    TEST_DATABASE_URL = _normalize_database_url(TEST_DATABASE_URL)

if TEST_DATABASE_URL:
    test_engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
else:
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    # pysqlite rompe los SAVEPOINT con su manejo implícito de transacciones;
    # sin esto, los commits de los services escapan al rollback por test.
    # https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#serializable-isolation-savepoints-transactional-ddl
    from sqlalchemy import event as _sa_event

    @_sa_event.listens_for(test_engine, "connect")
    def _sqlite_no_implicit_begin(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @_sa_event.listens_for(test_engine, "begin")
    def _sqlite_explicit_begin(conn):
        conn.exec_driver_sql("BEGIN")

    Base.metadata.create_all(bind=test_engine)


def pytest_report_header(config):
    mode = "PostgreSQL (migraciones reales)" if TEST_DATABASE_URL else "SQLite en memoria (create_all)"
    return f"Atlas Financials tests — modo BD: {mode}"


def pytest_collection_modifyitems(config, items):
    if TEST_DATABASE_URL:
        return
    skip_pg = pytest.mark.skip(reason="requiere PostgreSQL real (TEST_DATABASE_URL)")
    for item in items:
        if "postgres" in item.keywords:
            item.add_marker(skip_pg)


if TEST_DATABASE_URL:

    @pytest.fixture(scope="session", autouse=True)
    def _apply_migrations():
        from alembic import command
        from alembic.config import Config

        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
        command.upgrade(cfg, "head")
        yield


@pytest.fixture()
def db():
    """Sesión transaccional: todo lo que haga un test se revierte al terminar."""
    connection = test_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint", autoflush=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture()
def client(db):
    def _override_get_db():
        yield db

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    with TestClient(fastapi_app) as test_client:
        yield test_client
    fastapi_app.dependency_overrides.clear()
