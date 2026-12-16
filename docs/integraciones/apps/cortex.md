# Guía de integración · Atlas Cortex → Financials

_2026-12-15 · Para quien trabaja en `atlas-cortex`. Estado: **Disponible** (la API de agentes está en producción y Cortex ya la usa)._

Cortex no manda eventos: es un sistema de agentes que **lee** cifras de Financials y **propone** operaciones que una persona aprueba en Financials. Por eso usa la API de agentes y no el hub de eventos.

## Lo que ya existe

En `atlas-cortex` (verificado el 2026-12-15, commit `0027f41`):

- `app/routers/arca.py`: conexión por organización de Cortex (`ArcaConnection`: `base_url`, `api_key` enmascarada en respuestas, validación de URL pública contra SSRF), escrituras gateadas con `CONFIGURE_MODULES`.
- `app/services/arca_client.py`: cliente `ArcaClient` con `get_tools()`, `invoke(tool, arguments)`, `check_proposal(id)`, atajos `dashboard_summary()` y `trial_balance()`, y `finance_snapshot(db, org_id)`.

En Financials:

| Ruta | Qué hace |
|---|---|
| `GET /api/agent/tools` | Catálogo de herramientas que la llave puede usar (nombre, descripción, esquema JSON de argumentos, scope) |
| `POST /api/agent/invoke` | `{"tool": "<nombre>", "arguments": {…}}` → resultado. Auditado en Financials |
| `GET /api/agent/proposal-status/{proposal_id}` | Estado de una propuesta (pendiente, aprobada, rechazada) |

Autenticación: `Authorization: Bearer ak_…`. La llave la crea el dueño de la organización en Financials (Configuración → Agentes), con scopes `READ` y/o `PROPOSE`; se guarda como hash y se puede revocar. Límite: 120 llamadas por minuto por llave (`AGENT_RATE_PER_MINUTE`); 429 con `Retry-After`.

Herramientas hoy (`app/agents/tools.py`): lectura — `dashboard_summary`, `profit_loss`, `balance_sheet`, `cash_flow`, `trial_balance`, `aging_report`, `cash_projection`, `net_worth`, `list_accounts`, `list_categories`, `list_customers`, `list_vendors`, `list_incomes`, `list_expenses`, `list_receivables`, `list_payables`, `list_transactions`; propuesta — `propose_income`, `propose_expense`, `propose_receivable`, `propose_payable`. **Consulta siempre `GET /api/agent/tools`**: es la fuente de verdad y crecerá.

## Reglas para Cortex

- La llave `ak_` pertenece a **una** organización de Financials. Nunca la compartas entre organizaciones de Cortex ni la devuelvas en una respuesta (ya se enmascara: mantenlo).
- Una propuesta **no** es una operación: no le digas al usuario "registré el gasto" hasta que `proposal-status` diga aprobada.
- No construyas pólizas ni cuentas contables en Cortex; usa las herramientas.
- `list_accounts` marca con `counts_as_available=false` las cuentas de control: no sumes su saldo al disponible.
- Las cifras de dinero llegan como cadenas decimales; no las conviertas a `float` para sumar.

## Lo que viene (megaplan 12)

- Herramientas nuevas conforme se construyan módulos (impuestos del mes, calendario de obligaciones, estado de integraciones). Aparecerán en `GET /api/agent/tools` sin cambiar el protocolo.
- Cuando exista la consola de plataforma (F0), un módulo apagado en el plan responde 403 también en la API de agentes: muestra el `detail` al usuario.
- Expiración de llaves y de propuestas (deuda técnica registrada en `docs/MVP_STATUS.md`).
