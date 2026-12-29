# Conexión entre una app y Financials

_2026-12-15 · Estado: **diseño (F2 y C1 del megaplan 12)**. Ninguna ruta de este documento existe todavía; ver la tabla de estado en [`README.md`](README.md)._

Una **conexión** une una organización de Financials con una empresa de otra app. Todo evento entrante o saliente viaja por una conexión, y es la conexión —no el cuerpo del evento— la que dice a qué organización de Financials pertenece.

## Modelo

| Campo | Tipo | Notas |
|---|---|---|
| `id` | UUID | Id de la conexión en Financials |
| `organization_id` | UUID | Organización de Financials. **Nunca** viaja en el cuerpo de un evento |
| `emisor` | texto | `atlas-one`, `hrflow`, `dasic` |
| `organizacion_externa_id` | texto | El id de la empresa en tu app, como cadena (`"42"`, un cuid…). Único por `emisor` |
| `organizacion_externa_nombre` | texto | Para mostrar |
| `estado` | texto | `PENDIENTE` → `ACTIVA` ⇄ `PAUSADA` → `REVOCADA` |
| `modo` | texto | `AUTOMATICO` o `PROPUESTA` (lo decide el dueño en Financials; tu app no lo ve) |
| `url_retorno` | texto | Dónde Financials te entrega sus eventos (`https://…`). Opcional para emisores que no reciben nada |
| `llaves` | lista | Hasta **dos** vigentes: `{key_id, creada_en, revocada_en}`. El secreto se guarda cifrado; nunca se devuelve después de crearlo |
| `mapeos` | JSON | Sucursal → unidad de negocio, forma de pago → cuenta de dinero, etc. Los captura el dueño en Financials |
| `eventos_habilitados` | lista | Tipos que la conexión acepta (`pos.venta.registrada`…). Un tipo no habilitado → 422 `tipo_no_habilitado` |

Restricciones: una sola conexión **no revocada** por `(organization_id, emisor)` y una sola por `(emisor, organizacion_externa_id)`. Una empresa de tu app que factura con dos RFC necesita dos organizaciones en Financials y v1 no lo soporta (ADR-007).

## Flujo 1 · Emparejamiento por código (el normal)

Sirve para cualquier app y no exige confianza entre plataformas. Lo inicia una persona con rol de dueño o administrador en Financials.

```mermaid
sequenceDiagram
    actor D as Dueño (Financials)
    participant F as Financials
    actor A as Admin (tu app)
    participant X as Tu app (servidor)
    D->>F: Configuración → Integraciones → Conectar "Atlas ONE"
    F-->>D: Código de un solo uso (15 min): FIN-7K2P-Q9XD
    D->>A: Le pasa el código (en persona, chat)
    A->>X: Pega el código en la pantalla de conexión de tu app
    X->>F: POST /api/integrations/atlas-one/pair {codigo, organizacion_externa, url_retorno}
    F-->>X: 201 {connection_id, key_id, secreto, eventos_habilitados}
    X->>X: Guarda key_id y secreto cifrados
    F-->>D: La conexión pasa a ACTIVA (o PENDIENTE si faltan mapeos)
```

### `POST /api/integrations/{emisor}/pair`

Sin autenticación previa: el código **es** la credencial. Límite: 10 intentos por IP por hora; el código se invalida tras 5 intentos fallidos.

Petición:

```json
{
  "codigo": "FIN-7K2P-Q9XD",
  "organizacion_externa": {
    "id": "42",
    "nombre": "Abarrotes La Esquina",
    "rfc": "AEJ010101AB1"
  },
  "url_retorno": "https://app.atlasone.com.mx/api/integrations/financials/events",
  "version_contrato": "1.0"
}
```

| Campo | Regla |
|---|---|
| `codigo` | Formato `FIN-XXXX-XXXX` (alfabeto sin 0/O/1/I). Un uso, 15 minutos |
| `organizacion_externa.id` | Cadena, 1–64 caracteres |
| `organizacion_externa.rfc` | Opcional. Si viene y no coincide con el RFC de la organización de Financials, la conexión queda `PENDIENTE` con aviso al dueño (no se rechaza: puede ser un RFC mal capturado en tu app) |
| `url_retorno` | `https://` obligatorio en producción; Financials valida que no apunte a una IP privada |
| `version_contrato` | Mayor que conoces del contrato de eventos |

Respuesta 201:

```json
{
  "connection_id": "4b0f6a2e-8c1d-4f3a-9e7b-2d5c1a8f6e30",
  "organizacion_destino": {"nombre": "Abarrotes La Esquina SA de CV"},
  "key_id": "k_2026_12_a1b2",
  "secreto": "whsec_…(48 bytes en base64url)…",
  "estado": "ACTIVA",
  "eventos_habilitados": ["pos.venta.registrada", "pos.venta.cancelada", "pos.devolucion.aprobada", "pos.abono.registrado", "pos.caja.cerrada"]
}
```

**El secreto se muestra una sola vez.** Si tu app lo pierde, el dueño rota la llave desde Financials y se repite el emparejamiento o la rotación.

Errores (`{"detail": "…"}` en español, más `codigo` para tu lógica):

| HTTP | `codigo` | Cuándo |
|---|---|---|
| 400 | `codigo_invalido` | No existe, expiró o ya se usó |
| 409 | `ya_conectada` | Esa empresa de tu app ya tiene una conexión no revocada, o la organización de Financials ya tiene una con tu emisor |
| 422 | `version_no_soportada` | `version_contrato` mayor que la que conoce Financials |
| 429 | `demasiados_intentos` | Límite de intentos |

### Lo que tu app debe construir para este flujo

- Una pantalla "Conectar con Atlas ONE Financials" visible sólo para el administrador de la empresa: campo de código, botón Conectar, estado de la conexión, fecha del último evento entregado, botón Desconectar.
- Tabla `financials_connection` (o equivalente) por empresa: `connection_id`, `key_id`, `secreto` cifrado, `estado`, `conectada_en`, `ultimo_envio_en`.
- Al desconectar desde tu app: deja de encolar eventos y llama `DELETE /api/integrations/{emisor}/connection` firmado (ver abajo). Los eventos ya encolados se entregan o se descartan según elija el administrador.

## Flujo 2 · Aprovisionamiento desde una plataforma (C1)

Para cuando la plataforma de Atlas ONE quiera **crear** la organización en Financials en el momento en que una empresa enciende el módulo, sin que nadie copie códigos. Requiere una **llave de plataforma** (`pk_…`) que emite un superadministrador de Financials, distinta de las llaves de conexión y de las de agente.

### `POST /api/platform/v1/provision`

Cabecera `Authorization: Bearer pk_…`. Idempotente por `(emisor, organizacion_externa.id)`: repetir la llamada devuelve la misma organización y un código nuevo.

```json
{
  "emisor": "atlas-one",
  "organizacion_externa": {"id": "42", "nombre": "Abarrotes La Esquina", "rfc": "AEJ010101AB1"},
  "duenio": {"email": "duenia@ejemplo.mx", "nombre": "María López"},
  "tipo_negocio": "comercio",
  "plan": "negocio"
}
```

Respuesta 201 (o 200 si ya existía):

```json
{
  "organization_id": "c3f1…",
  "estado_organizacion": "TRIAL",
  "codigo_emparejamiento": "FIN-7K2P-Q9XD",
  "invitacion_enviada_a": "duenia@ejemplo.mx"
}
```

Financials crea la organización con el preset del tipo de negocio, invita al dueño por correo (si ya tiene cuenta, sólo lo agrega como `OWNER`) y entrega un código; tu plataforma lo usa de inmediato en `POST …/pair`. La organización de Financials **sigue siendo del cliente**: la plataforma no recibe acceso a sus datos.

## Rotación y revocación

Todas estas llamadas van **firmadas como un evento** (mismas cabeceras `X-Atlas-*`, cuerpo JSON, ver [`emisor.md`](emisor.md)).

| Ruta | Qué hace |
|---|---|
| `POST /api/integrations/{emisor}/keys/rotate` | Crea una llave nueva y devuelve `{key_id, secreto}`. La anterior sigue vigente hasta que llames `…/keys/{key_id}/revoke` o pasen 7 días |
| `POST /api/integrations/{emisor}/keys/{key_id}/revoke` | Revoca una llave. No puedes revocar la última vigente |
| `DELETE /api/integrations/{emisor}/connection` | Tu app se desconecta. La conexión pasa a `REVOCADA`; los eventos ya recibidos se conservan |
| `GET /api/integrations/{emisor}/connection` | Estado de la conexión, eventos habilitados, llaves vigentes (sin secretos) |

Desde Financials el dueño también puede pausar (Financials responde 404 `conexion_no_configurada` mientras tanto: tu cola reintenta con espera larga, ver contrato §"Reintentos"), rotar o revocar.

## Conciliación diaria

Cada noche Financials pide a cada conexión el resumen del día anterior y lo compara con lo recibido y lo contabilizado. Las diferencias van a una bandeja del dueño. Esto recupera lo que una cola pierda.

Tu app expone (firmado por Financials con la misma conexión, ver [`emisor.md`](emisor.md) §"Verificar lo que firma Financials"):

`GET {base_de_tu_app}/api/integrations/financials/resumen?fecha=2026-12-14`

```json
{
  "organizacion_externa_id": "42",
  "fecha": "2026-12-14",
  "zona_horaria": "America/Mexico_City",
  "conteos": {
    "pos.venta.registrada": {"eventos": 318, "total": "84210.50"},
    "pos.venta.cancelada": {"eventos": 4, "total": "1210.00"},
    "pos.devolucion.aprobada": {"eventos": 2, "total": "355.00"},
    "pos.abono.registrado": {"eventos": 11, "total": "6400.00"},
    "pos.caja.cerrada": {"eventos": 6, "total": null}
  },
  "claves_idempotencia": null
}
```

- `total` suma el campo `total` de los eventos de ese tipo cuyo `ocurrido_en` cae en la fecha local de `zona_horaria`.
- Si Financials ve diferencia en un tipo, repite la petición con `&tipo=pos.venta.registrada&detalle=1` y tu app devuelve `claves_idempotencia` con la lista completa de ese día y tipo. Financials marca las que no recibió y tu app debe reenviar esos eventos (`POST …/events`) con su `id_evento` original.
- La base de tu app (`base_de_tu_app`) se deriva de `url_retorno`; si tu app no recibe eventos, el dueño la captura en la conexión.

## Seguridad

- El secreto de la conexión es simétrico: quien lo tiene puede firmar en nombre de esa empresa. En tu app guárdalo cifrado (o en el almacén de secretos) y nunca lo pongas en logs ni en respuestas.
- Financials guarda el secreto cifrado con una llave maestra en un servicio de llaves externo (ADR-017/020) y nunca lo devuelve después de crearlo.
- La `url_retorno` debe resolver a una IP pública; Financials no sigue redirecciones.
- Toda acción sobre la conexión queda en la bitácora de la organización de Financials (quién, cuándo, desde qué app).
