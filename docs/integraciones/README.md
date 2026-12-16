# Integraciones con Atlas ONE Financials

_2026-12-15 · Estado: **diseño, no construido** salvo donde se marca "Disponible". Plan maestro: [`docs/financials/12_MEGAPLAN_SAAS.md`](../financials/12_MEGAPLAN_SAAS.md) (bloque F2). Contrato de eventos: [`docs/contracts/eventos/`](../contracts/eventos/README.md)._

Esta carpeta es para quien construye **del lado de otra app** del ecosistema (Atlas ONE, HRFlow, WMS, DASIC, Cortex) la conexión con Financials: personas u otras IAs de desarrollo que trabajan en **su** repositorio y no tienen acceso a este. Todo lo que necesitan saber de Financials está aquí o en `docs/contracts/eventos/`.

## Si eres una IA de desarrollo: lee esto primero

1. **Orden de lectura:** este archivo → [`conexion.md`](conexion.md) → [`emisor.md`](emisor.md) → la guía de tu app en [`apps/`](apps/) → los esquemas de `docs/contracts/eventos/v1/` que tu guía nombre.
2. **No inventes campos, rutas ni códigos.** Si algo que necesitas no está en estos documentos o en un esquema, detente y deja la pregunta escrita en tu PR (sección "Preguntas para Financials"). Un campo nuevo se agrega primero al esquema en este repositorio, con su ejemplo y su prueba, y después se usa.
3. **Revisa la tabla de estado** de abajo antes de apuntar a producción. Una ruta "Diseño" no existe: puedes construir y probar contra el vector de firma, los ejemplos y un receptor falso, pero no contra `financials.atlasone.com.mx`.
4. **Nunca** mandes montos como número JSON, tasas como porcentaje, horas sin zona, ni el id de la organización de Financials en el cuerpo. Las reglas completas están en `docs/contracts/eventos/README.md` §"Reglas de dinero y cantidades" y §"Reglas de cuadre".
5. **Nunca** escribas secretos en código, logs, respuestas de API ni en el repositorio. El secreto de la conexión se guarda cifrado o en el almacén de secretos de tu app.
6. Tu app **no** calcula pólizas, cuentas contables ni CFDI. Manda hechos de negocio ya calculados y cuadrados; Financials decide cómo se contabilizan.
7. Escribe pruebas que usen el vector de firma (`v1/ejemplos/firma.vector.json`) y los ejemplos de tu evento. Si tu firma no reproduce el vector exacto, no sigas.

## Qué es Financials para las demás apps

Financials es el **libro** del ecosistema: dueño de la contabilidad, los saldos de dinero, la cartera (por cobrar y por pagar), los documentos fiscales (CFDI) y las obligaciones ante el SAT. Las demás apps operan (venden, contratan, almacenan, cotizan) y le **avisan** a Financials lo que pasó.

```mermaid
flowchart LR
    POS[Atlas ONE<br/>punto de venta] -->|pos.*| HUB
    HR[HRFlow<br/>RRHH y nómina] -->|rrhh.*| HUB
    WMS[WMS] -.ajustes vía Atlas ONE.-> POS
    DASIC[DASIC] -->|dasic.*| HUB
    CX[Atlas Cortex] -->|API de agentes<br/>llave ak_| AG
    subgraph Financials
        HUB[Hub de integraciones<br/>/api/integrations/emisor/events]
        AG[API de agentes<br/>/api/agent/*]
        DOM[Services de dominio<br/>ingresos, CxC, cortes, nómina]
        LIB[(Libro)]
        OUT[Cola de salida]
        HUB --> DOM --> LIB
        AG -->|propuestas| DOM
        DOM --> OUT
    end
    OUT -->|financials.cfdi.actualizado| POS
    OUT -->|financials.nomina.timbrada| HR
```

## Tres formas de conectarse

| Forma | Para qué | Quién la usa | Autenticación |
|---|---|---|---|
| **Eventos entrantes** | Tu app avisa hechos (venta, nómina autorizada) | Atlas ONE, HRFlow, DASIC | Conexión por empresa + firma HMAC (`emisor.md`) |
| **Eventos salientes** | Financials te avisa resultados (CFDI timbrado) | Atlas ONE, HRFlow | La misma conexión, firmada por Financials (`emisor.md` §"Recibir eventos de Financials") |
| **API de agentes** | Leer cifras y proponer operaciones que una persona aprueba | Atlas Cortex, asistentes | Llave `ak_` con scopes `READ` y `PROPOSE` (`apps/cortex.md`) |

No hay una cuarta. En particular: **ninguna app usa el JWT de un usuario de Financials** para llamar a la API de la SPA, ni comparte la base de datos.

## Estado de cada pieza

| Pieza | Ruta | Estado |
|---|---|---|
| API de agentes (catálogo e invocación de herramientas) | `GET /api/agent/tools`, `POST /api/agent/invoke` | **Disponible** |
| Contrato de eventos v1 (esquemas, ejemplos, vector de firma, reglas de cuadre) | `docs/contracts/eventos/v1/` | **Disponible** (propuesta de diseño estable) |
| Emparejamiento de conexión | `POST /api/integrations/{emisor}/pair` | Diseño (F2) |
| Recepción de eventos | `POST /api/integrations/{emisor}/events` | Diseño (F2) |
| Consulta de un evento enviado | `GET /api/integrations/{emisor}/events/{id_evento}` | Diseño (F2) |
| Rotación de secreto | `POST /api/integrations/{emisor}/keys/rotate` | Diseño (F2) |
| Consulta de eventos de Financials (emisores sin URL pública, HRFlow) | `GET /api/integrations/{emisor}/events?despues_de=` | Diseño (F2/F5) |
| Eventos salientes de Financials | `POST` a la URL de retorno de la conexión | Diseño (F2, ADR-012) |
| Aprovisionamiento de organizaciones desde una plataforma | `POST /api/platform/v1/provision` | Diseño (C1) |
| Resumen para conciliación diaria (lo expone **tu** app) | `GET <tu app>/…/financials/resumen` | Diseño (F2) |

Cuando una pieza pase a "Disponible", se actualiza esta tabla en el mismo PR que la construye.

## Emisores reconocidos

El segmento `{emisor}` de la ruta es una lista cerrada. Agregar uno exige un ADR y su guía en `apps/`.

| `emisor` | App | Repositorio | Guía | Prioridad |
|---|---|---|---|---|
| `atlas-one` | Atlas ONE (punto de venta, Atlas BOS) | `atlas-one` | [`apps/atlas-one.md`](apps/atlas-one.md) | 1 |
| `hrflow` | HRFlow (RRHH y nómina) | `hrflow-next` | [`apps/hrflow.md`](apps/hrflow.md) | 2 |
| — | Atlas Cortex (usa la API de agentes, no eventos) | `atlas-cortex` | [`apps/cortex.md`](apps/cortex.md) | Ya conectado |
| — | WMS / Inventory Intelligence (sin conexión propia: pasa por Atlas ONE) | `wms.atlasone` | [`apps/wms.md`](apps/wms.md) | 3 |
| `dasic` | DASIC Industrial | `dasic-atlas-api` | [`apps/dasic.md`](apps/dasic.md) | 4 |
| — | Atlas Rmazh, Print Agent | — | [`apps/otras.md`](apps/otras.md) | No se integran |

## Lista de aceptación común (todas las apps emisoras)

Un PR de integración en tu app no está terminado hasta que cumple todo esto:

- [ ] La firma reproduce `v1/ejemplos/firma.vector.json` en una prueba automática.
- [ ] Cada evento que emites valida contra su esquema de `v1/` en una prueba automática (copia los esquemas a tu repo con su versión, o léelos de este repo en CI).
- [ ] El `id_evento` se genera **al crear** el evento y se guarda en tu cola; los reintentos reenvían el mismo id y los mismos bytes.
- [ ] La `clave_idempotencia` sigue `<emisor>:<organización>:<entidad>:<id>:<hecho>`.
- [ ] Los envíos salen de una **cola durable** en la misma transacción que el hecho de negocio (outbox), nunca de un `POST` directo dentro del request del usuario.
- [ ] Respuestas manejadas según la tabla de reintentos (`docs/contracts/eventos/README.md` §"Reintentos"): 200/202 entregado, 401 alerta sin reintento automático, 404 espera larga, 422 no reintenta el mismo cuerpo, 429/5xx/timeout reintenta con el mismo id.
- [ ] Montos en cadena con dos decimales, tasas como fracción de cuatro decimales, cantidades decimales, `ocurrido_en` con desfase y `zona_horaria` IANA.
- [ ] Los cuadres del contrato se verifican **antes** de encolar (las funciones `cuadre_*` de `tests/test_contratos_eventos.py` son la referencia).
- [ ] El secreto vive cifrado o en el almacén de secretos; nunca aparece en logs. Hay forma de rotarlo sin corte (dos vigentes).
- [ ] Hay una pantalla o comando para ver eventos pendientes, entregados y fallidos, y reintentar un fallido.
- [ ] Si tu app recibe eventos de Financials: verifica firma y ventana, deduplica por `clave_idempotencia` e ignora campos desconocidos.
- [ ] Expones el endpoint de resumen para la conciliación diaria (`conexion.md` §"Conciliación diaria").
- [ ] El PR incluye la sección "Preguntas para Financials" (vacía si no hay).

## Glosario

| Término | Significado |
|---|---|
| Organización | Una empresa (un RFC) en Financials. Un usuario puede pertenecer a varias. |
| Conexión | El vínculo entre **una** organización de Financials y **una** empresa de una app. Guarda secretos, mapeos y estado. |
| Emisor | La app que manda eventos (`atlas-one`, `hrflow`…). Financials es emisor (`atlas-financials`) de los eventos de resultado. |
| Evento | Un hecho de negocio que ya pasó, inmutable. Una corrección es otro evento. |
| Acuse | La respuesta síncrona a un evento: dice si se guardó, no si ya se contabilizó o timbró. |
| Propuesta | Operación que Financials preparó y una persona debe aprobar antes de que entre al libro. |
| Modo de conexión | `AUTOMATICO` (el evento entra como operación) o `PROPUESTA` (entra a la bandeja de aprobación). Lo elige el dueño en Financials. |
