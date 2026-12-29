# Cómo mandar eventos a Financials (y recibir los suyos)

_2026-12-15 · Estado: **diseño (F2)**. El contrato que manda es [`docs/contracts/eventos/README.md`](../contracts/eventos/README.md); este documento lo convierte en pasos de implementación. Si algo aquí contradice al contrato, gana el contrato: avisa en tu PR._

## 1. Arquitectura en tu app

```mermaid
flowchart LR
    U[Acción del usuario<br/>cobrar, autorizar nómina] --> TX
    subgraph TX[Una sola transacción de base de datos]
        H[Hecho de negocio<br/>venta, corrida] --> O[(Fila en la cola de salida<br/>id_evento, cuerpo, estado)]
    end
    O --> W[Despachador<br/>worker en segundo plano]
    W -->|POST firmado| F[Financials]
    F -->|acuse| W
    W --> O
```

Reglas:

1. **El evento se crea en la misma transacción que el hecho.** Si la venta se guarda, el evento existe; si la transacción falla, ninguno de los dos. Nunca mandes el `POST` dentro del request del usuario.
2. **El cuerpo se serializa una vez** al encolar y se guardan **esos bytes** (o un texto que se envía sin re-serializar). La firma se calcula sobre los bytes que viajan.
3. **Un despachador** toma filas pendientes en orden de creación, firma con la hora actual y envía. Con varias réplicas, cada fila se reclama con `SELECT … FOR UPDATE SKIP LOCKED`.
4. **El despachador sólo cambia el estado de la fila** según la respuesta; nunca modifica el cuerpo.

Columnas mínimas de la cola:

| Columna | Uso |
|---|---|
| `id_evento` (UUID) | Generado al encolar. Igual en todos los reintentos |
| `tipo` | `pos.venta.registrada`… |
| `clave_idempotencia` | Ver contrato |
| `organizacion_externa_id` | Para elegir la conexión |
| `cuerpo` (texto/bytes) | Exacto, ya serializado |
| `estado` | `PENDIENTE`, `ENTREGADO`, `EN_ESPERA`, `RECHAZADO`, `FALLIDO`, `DESCARTADO` |
| `intentos`, `siguiente_intento_en` | Reintentos |
| `ultima_respuesta` (JSON) | Acuse o error, para la pantalla de soporte |
| `creado_en`, `entregado_en` | Auditoría |

## 2. Armar el cuerpo

Sobre común (todos los campos obligatorios salvo los de Financials):

```json
{
  "id_evento": "0b7d2a4e-6c1f-4e8a-9d3b-5f2e1a7c4b60",
  "tipo": "pos.venta.registrada",
  "version_esquema": "1.0",
  "emisor": "atlas-one",
  "organizacion_origen": {"id": "42"},
  "ocurrido_en": "2026-11-24T13:45:10-06:00",
  "zona_horaria": "America/Mexico_City",
  "clave_idempotencia": "atlas-one:42:venta:3f0c9a1e-…:registrada",
  "datos": { "…": "según v1/pos.venta.registrada.schema.json" }
}
```

- `organizacion_origen.id` es **el id de la empresa en tu app**, como cadena. No pongas el id de Financials en ningún lado.
- `ocurrido_en` en hora local con desfase numérico; no `Z`. Python: `datetime.now(ZoneInfo(tz)).isoformat(timespec="seconds")`. TypeScript: usa una librería con zonas (`Temporal` o `date-fns-tz`), no `toISOString()`.
- Montos: cadenas con dos decimales calculadas con aritmética decimal (Python `Decimal`, TypeScript `decimal.js` o `big.js`). **Nunca** `float`/`number` para dinero.
- Valida el cuerpo contra el esquema antes de encolar. Si no valida, es un error de tu código: falla la prueba, no lo mandes.

## 3. Firmar y enviar

Cadena firmada: `marca_tiempo + "." + cuerpo`. Algoritmo: HMAC-SHA256 con el secreto de la conexión, hexadecimal en minúsculas, prefijo `sha256=`.

### Python

```python
import hashlib, hmac, time, httpx

def firmar(secreto: str, marca_tiempo: str, cuerpo: bytes) -> str:
    mensaje = marca_tiempo.encode() + b"." + cuerpo
    return "sha256=" + hmac.new(secreto.encode(), mensaje, hashlib.sha256).hexdigest()

def enviar(fila, conexion) -> httpx.Response:
    cuerpo: bytes = fila.cuerpo  # bytes exactos guardados al encolar
    ts = str(int(time.time()))
    cabeceras = {
        "Content-Type": "application/json; charset=utf-8",
        "X-Atlas-Event-Id": fila.id_evento,
        "X-Atlas-Timestamp": ts,
        "X-Atlas-Key-Id": conexion.key_id,
        "X-Atlas-Signature": firmar(conexion.secreto(), ts, cuerpo),
    }
    return httpx.post(
        f"{conexion.base_financials}/api/integrations/{conexion.emisor}/events",
        content=cuerpo, headers=cabeceras, timeout=15.0, follow_redirects=False,
    )
```

### TypeScript (Node)

```ts
import { createHmac, timingSafeEqual } from 'node:crypto'

export function firmar(secreto: string, marcaTiempo: string, cuerpo: Buffer): string {
  const h = createHmac('sha256', secreto)
  h.update(marcaTiempo + '.')
  h.update(cuerpo)
  return 'sha256=' + h.digest('hex')
}

export async function enviar(fila: FilaCola, conexion: Conexion): Promise<Response> {
  const ts = Math.floor(Date.now() / 1000).toString()
  return fetch(`${conexion.baseFinancials}/api/integrations/${conexion.emisor}/events`, {
    method: 'POST',
    body: fila.cuerpo, // Buffer exacto guardado al encolar
    redirect: 'manual',
    signal: AbortSignal.timeout(15_000),
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'X-Atlas-Event-Id': fila.idEvento,
      'X-Atlas-Timestamp': ts,
      'X-Atlas-Key-Id': conexion.keyId,
      'X-Atlas-Signature': firmar(conexion.secreto(), ts, fila.cuerpo),
    },
  })
}
```

### Prueba obligatoria con el vector

`docs/contracts/eventos/v1/ejemplos/firma.vector.json`:

```json
{
  "secreto": "secreto-de-prueba-no-usar-en-produccion",
  "marca_tiempo": "1795549511",
  "cuerpo": "{\"id_evento\":\"5e8c1b3d-2a7f-4c6e-b9d0-1f4a3e6c8b27\",\"tipo\":\"pos.venta.cancelada\"}",
  "firma": "sha256=11df0a3897a566f8f48842b30cceb10a8c4796037eface8184dc344bd204ea51"
}
```

Tu prueba debe producir exactamente esa `firma` con ese `secreto`, `marca_tiempo` y `cuerpo` (verificado el 2026-12-15 con Python `hmac` y Node `crypto`). Agrega también: cuerpo alterado → firma distinta; otra marca de tiempo → firma distinta.

Reloj: la ventana es ±300 s. El servidor de tu app debe tener NTP; un 401 `fuera_de_ventana` casi siempre es el reloj.

## 4. Interpretar la respuesta

| HTTP | `estado` del acuse | Qué haces con la fila |
|---|---|---|
| 202 | `aceptado` | `ENTREGADO`. Ojo: aceptado ≠ contabilizado ni timbrado |
| 202 | `en_espera` | `ENTREGADO` (Financials espera una dependencia; no reenvíes) |
| 200 | `duplicado` | `ENTREGADO`. Guarda `id_evento_original` si viene |
| 401 | — | `FALLIDO` sin reintento automático + alerta: secreto, `key_id` o reloj mal |
| 404 | `conexion_no_configurada` | Reintenta cada hora hasta 72 h; luego `FALLIDO` |
| 409 | — | No usado en eventos (sólo en emparejamiento) |
| 422 | `rechazado` | `RECHAZADO`. Lee `errores[]` (`codigo`, `ruta`, `detail`). Corrige tu cálculo y encola un **`id_evento` nuevo con la misma `clave_idempotencia`** |
| 429 | — | Reintenta respetando `Retry-After` |
| 5xx, timeout, red | — | Reintenta con el mismo `id_evento`: 1, 5, 25, 125, 625 s; al quinto `FALLIDO` + alerta |

El acuse (`v1/acuse.schema.json`):

```json
{"id_evento": "0b7d2a4e-…", "estado": "aceptado", "recibido_en": "2026-11-24T13:45:11-06:00"}
```

Para saber qué pasó después con un evento aceptado: `GET /api/integrations/{emisor}/events/{id_evento}` (firmado como en §6) devuelve `{estado, procesado_en, resultado, errores}` con `estado` ∈ `aceptado`, `en_espera`, `procesado`, `fallido`, `rechazado`. Úsalo para soporte, no para sondear cada evento: el resultado relevante (CFDI, recibo) te llega como evento.

## 5. Recibir eventos de Financials

Aplica a Atlas ONE (`financials.cfdi.actualizado`) y HRFlow (`financials.nomina.timbrada`). Financials hace `POST` a la `url_retorno` de la conexión con el mismo sobre (más `organizacion_destino` y `causado_por`) y las mismas cabeceras, firmado con **el mismo secreto de la conexión**.

Tu receptor, en este orden y **antes de parsear el JSON**:

1. Lee el cuerpo crudo (en Express usa `express.raw()`; en Fastify `addContentTypeParser` con `parseAs: 'buffer'`; en FastAPI `await request.body()`).
2. Busca la conexión por `X-Atlas-Key-Id`. Si no existe: 401.
3. `|ahora − X-Atlas-Timestamp| > 300` → 401 `fuera_de_ventana`.
4. Recalcula la firma y compara en tiempo constante (`hmac.compare_digest` / `timingSafeEqual` con buffers del mismo largo). Distinta → 401 `firma_invalida`.
5. Parsea, verifica `X-Atlas-Event-Id == id_evento` y que `organizacion_destino.id` sea la empresa de esa conexión.
6. Deduplica por `clave_idempotencia` (restricción única en tu tabla de eventos recibidos). Repetido → 200 `duplicado`.
7. Guarda, responde 202 `aceptado` con el acuse, y procesa después (descarga XML/PDF de los enlaces antes de que caduquen).
8. **Ignora campos que no conoces** (Financials puede agregar opcionales en versiones menores).

```ts
// Verificación (Node)
const esperado = Buffer.from(firmar(secreto, ts, cuerpoCrudo))
const recibido = Buffer.from(req.headers['x-atlas-signature'] ?? '')
const valida = esperado.length === recibido.length && timingSafeEqual(esperado, recibido)
```

## 6. Peticiones sin cuerpo firmadas (GET)

Para `GET` de consulta (estado de un evento, estado de la conexión) y para el resumen de conciliación que Financials te pide, se firma la línea de petición en lugar del cuerpo:

```
cadena = marca_tiempo + "." + "GET" + " " + ruta_con_query
```

`ruta_con_query` es la ruta tal como viaja, desde `/` e incluyendo `?…` (por ejemplo `/api/integrations/financials/resumen?fecha=2026-12-14`). `X-Atlas-Event-Id` lleva un UUID nuevo por petición. Es una **extensión del contrato v1** que se agrega a `docs/contracts/eventos/README.md` cuando se construya F2; hasta entonces, trátala como propuesta.

## 7. Pruebas que tu PR debe traer

| Prueba | Qué demuestra |
|---|---|
| Vector de firma | Tu firma es compatible |
| Cada ejemplo de `v1/ejemplos/` que emites valida contra su esquema, y tu generador produce un cuerpo que también valida | Cumples el contrato |
| Cuadres (`cuadre_*`) sobre casos con descuento, IVA 0/8/16, exento y varios renglones | No te rechazarán por centavos |
| Hecho + evento en la misma transacción: si falla el hecho no hay evento | Outbox correcto |
| Reintento reenvía mismo `id_evento` y mismos bytes | Idempotencia |
| 422 no se reintenta; 5xx sí; 401 alerta | Manejo de respuestas |
| Receptor: firma inválida 401, ventana 401, duplicado 200, campo desconocido aceptado | Recepción correcta (si aplica) |

Para pruebas de punta a punta antes de que F2 exista, levanta un receptor falso que verifique firma y esquema con los mismos archivos de `v1/` y responda acuses de `v1/ejemplos/acuse.*.json`.
