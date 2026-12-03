"""Prueba real del asistente financiero contra la API de Anthropic (gasta tokens).

Levanta la app sobre una base SQLite en memoria (nunca toca la base real), da
de alta una empresa de prueba con un gasto, abre una conversación y le hace
al asistente una pregunta que lo obliga a usar sus herramientas. Imprime la
respuesta y los tokens y el costo de cada llamada.

La llave sale del `.env` de la raíz del repo (python-dotenv); no hace falta
exportarla en la terminal.

    python scripts/test_agent.py
    python scripts/test_agent.py "¿Cuánto gasté este mes y en qué?"

Modelo: ANTHROPIC_MODEL del `.env` (por omisión claude-haiku-5-5).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
# Base desechable en memoria y entorno de desarrollo, pase lo que pase en el .env.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ENV"] = "development"
os.environ["RATE_LIMIT_ENABLED"] = "false"

from datetime import date  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.models  # noqa: E402,F401  registra todas las tablas
from app.config import get_settings  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402
from app.services.ai.client import api_key_present  # noqa: E402

DEFAULT_QUESTION = "¿Cuánto dinero tengo y en qué gasté este mes? Responde en dos líneas."


def main() -> int:
    if not api_key_present():
        print("Falta la llave: pega tu ANTHROPIC_API_KEY en el archivo .env de la raíz del repo.")
        return 2
    question = " ".join(sys.argv[1:]) or DEFAULT_QUESTION

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False)

    def _db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    fastapi_app.dependency_overrides[get_db] = _db
    with TestClient(fastapi_app) as client:
        body = client.post(
            "/api/auth/register",
            json={
                "email": "prueba-agente@example.com",
                "password": "supersegura123",
                "name": "Prueba",
                "business_name": "Empresa de prueba",
                "initial_cash": "50000",
            },
        ).json()
        headers = {"Authorization": f"Bearer {body['access_token']}", "X-Organization-ID": body["organization"]["id"]}
        account = client.get("/api/accounts", headers=headers).json()[0]
        category = client.get("/api/categories?kind=EXPENSE", headers=headers).json()[0]
        client.post(
            "/api/expenses",
            headers=headers,
            json={
                "date": date.today().replace(day=1).isoformat(),
                "description": "Renta del local",
                "amount": "12000",
                "category_id": category["id"],
                "financial_account_id": account["id"],
                "status": "PAID",
            },
        )

        status = client.get("/api/assistant/status", headers=headers).json()
        print(f"Modelo: {status['model']} ({status['model_name']}) · disponible: {status['available']}")
        conv_id = client.post("/api/assistant/conversations", headers=headers).json()["id"]
        print(f"Pregunta: {question}\n")
        response = client.post(
            f"/api/assistant/conversations/{conv_id}/messages", headers=headers, json={"text": question}
        )
        if response.status_code != 200:
            print(f"Error {response.status_code}: {response.json().get('detail')}")
            return 1
        print(f"Respuesta: {response.json().get('text')}\n")

        detail = client.get(f"/api/assistant/conversations/{conv_id}", headers=headers).json()
        for message in detail["messages"]:
            if message["role"] != "assistant":
                continue
            steps = ", ".join(step["name"] for step in message.get("steps") or []) or "—"
            print(
                f"  llamada: entrada {message['input_tokens']} tokens · salida {message['output_tokens']} tokens · "
                f"${message['cost_usd']} USD · herramientas: {steps}"
            )
        usage = client.get("/api/assistant/usage", headers=headers).json()
        print(f"\nTotal: {usage['calls']} llamadas · ${usage['total_usd']} USD (modelo {get_settings().ai_model})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
