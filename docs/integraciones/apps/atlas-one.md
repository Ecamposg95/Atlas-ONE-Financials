# Guía de integración · Atlas ONE (punto de venta) → Financials

_2026-12-15 · Para quien trabaja en el repositorio `atlas-one` (Atlas BOS, FastAPI + SQLAlchemy + PostgreSQL). Estado del lado de Financials: **diseño (F2)**. Prioridad 1 del megaplan 12._

Lee antes: [`../README.md`](../README.md), [`../conexion.md`](../conexion.md), [`../emisor.md`](../emisor.md) y `docs/contracts/eventos/README.md` de este repositorio.

## Qué se logra

Cada venta, cancelación, devolución, abono y cierre de caja de una tienda conectada llega a Financials sin captura doble: allí se vuelve ingreso o cuenta por cobrar, se contabiliza, y (cuando F3 esté activa) se factura. Financials devuelve el estado de cada CFDI para que el punto de venta lo muestre en el ticket y no permita facturarlo dos veces.

## Lo que ya existe en `atlas-one` (verificado el 2026-12-15, commit `b779029b`)

Verifícalo de nuevo en tu rama antes de usarlo:

| Pieza | Dónde | Uso para esta integración |
|---|---|---|
| Cola durable de eventos | `app/core/outbox.py`, `app/models/event_outbox.py` (`event_outbox`: `event_type`, `payload` JSONB, `status`, `attempts`, `available_at`), `EventBus.enqueue(db, evento)` en `app/core/events.py` | Disparar la creación del evento para Financials en la misma transacción que la venta |
| Evento interno de venta | `SalesDocumentCreated(sales_document_id, items)` encolado en `app/routers/sales.py` | Suscriptor que arma `pos.venta.registrada` |
| Desglose fiscal de toda venta | `app/services/desglose_fiscal.py`; columnas `iva_base_16`, `iva_16`, `iva_base_8`, `iva_8`, `iva_base_0`, `iva_base_exenta`, `iva_base_no_objeto` en el documento y `iva_tipo_factor` por renglón (`app/models/sales.py`) | Base e impuesto por renglón y por tasa: **es la fuente** de los importes del evento |
| Claves del SAT del producto | `sat_clave_prod_serv`, `sat_clave_unidad`, `sat_objeto_imp` (`app/modules/products/models.py`) | Renglones del evento |
| Recargo por tarjeta y propina | `card_surcharge_pct` y montos (`app/models/sales.py`, regla en `app/services/card_surcharge.py`), `tip_amount` | Campos propios del evento, no forman parte del ingreso gravado **[contador]** |
| Llaves de servidor | `app/core/security/channel_keys.py` | Precedente de autenticación servidor a servidor; **no** se usa para Financials (Financials usa HMAC por conexión) |
| Módulos por organización | `Module`, `OrganizationModule` (`app/models/modules.py`), consola `app/routers/platform/modules.py` | Crear el módulo `financials` para mostrar la pantalla de conexión sólo a quien lo tenga |

**Importante sobre la cola actual:** `event_outbox.payload` es JSONB y se re-hidrata a un `BaseEvent`; al re-serializar, los bytes cambian. La firma de Financials exige bytes estables. Por eso esta integración usa **una tabla propia de salida** (`financials_outbox`) que guarda el cuerpo ya serializado; el suscriptor de `SalesDocumentCreated` sólo la llena.

## Trabajo en `atlas-one`, por pasos

Cada paso es un PR revisable. No cambies el cálculo de lo cobrado ni las columnas de siempre (`subtotal`, `tax_amount`, `total_amount`).

### Paso 1 · Módulo y conexión

1. Agrega el módulo `financials` al catálogo (`modules`) con scope `GLOBAL`; preset sin él por omisión.
2. Modelo `FinancialsConnection` (una por organización): `organization_id` (FK, único), `connection_id`, `key_id`, `secreto_cifrado`, `estado` (`ACTIVA`, `PAUSADA`, `DESCONECTADA`), `url_base_financials`, `conectada_en`, `ultimo_envio_en`, `ultimo_error`. Cifra el secreto con la llave de cifrado que ya use el repo para secretos; si no hay, agrega `FINANCIALS_ENCRYPTION_KEY` (Fernet) en variables de entorno, nunca en el código.
3. Pantalla "Atlas ONE Financials" en Configuración, visible con el módulo encendido y para el rol administrador de la organización: código de emparejamiento, estado, último envío, eventos fallidos con botón Reintentar, Desconectar.
4. Ruta `POST /api/financials/connection` (JWT del administrador) que recibe el código y llama a `POST {FINANCIALS_URL}/api/integrations/atlas-one/pair` (ver `conexion.md`). `FINANCIALS_URL` por variable de entorno (`https://financials.atlasone.com.mx`).
5. Pruebas: el secreto nunca aparece en respuestas ni logs; un usuario de otra organización no ve ni toca la conexión.

### Paso 2 · Cola de salida y despachador

1. Tabla `financials_outbox` con las columnas de `emisor.md` §1 (`cuerpo` como `Text` con el JSON ya serializado, `organization_id`, `tipo`, `clave_idempotencia` **única**).
2. Función `encolar_para_financials(db, organization_id, tipo, datos, ocurrido_en, zona, clave)` que: no hace nada si la organización no tiene conexión `ACTIVA`; arma el sobre; valida contra el esquema (`jsonschema`, esquemas copiados en `app/integrations/financials/schemas/v1/` con el sha256 del archivo de origen en un `MANIFEST`); serializa una vez con `json.dumps(…, ensure_ascii=False, separators=(",", ":"))`; inserta. **Misma sesión, sin commit propio.**
3. Despachador: un worker como el de `app/core/outbox.py` (claim con `FOR UPDATE SKIP LOCKED`, lote de 50) que firma y envía según `emisor.md` §3 y aplica la tabla de §4. Reintentos 1/5/25/125/625 s; 404 cada hora hasta 72 h.
4. Pruebas: vector de firma, bytes idénticos en reintentos, 422 no reintenta, 5xx sí.

### Paso 3 · `pos.venta.registrada`

Suscriptor de `SalesDocumentCreated` que llama `encolar_para_financials` con:

Nombres exactos según `v1/pos.venta.registrada.schema.json` y su ejemplo `v1/ejemplos/pos.venta.registrada.json` (el esquema manda; si difiere de esta tabla, sigue el esquema):

| Campo del evento | De dónde sale en `atlas-one` |
|---|---|
| `organizacion_origen.id` | `str(organization.id)` |
| `clave_idempotencia` | `atlas-one:{org}:venta:{sales_document.id}:registrada` |
| `ocurrido_en` | Hora de la venta convertida a la zona de la sucursal, con desfase. Atlas ONE guarda UTC: conviértelo, no lo etiquetes |
| `zona_horaria` y `datos.sucursal.zona_horaria` | `branch.timezone` (IANA) o la de la organización |
| `datos.venta.id_origen` | `sales_document.id` (UUID) |
| `datos.venta.folio_ticket` | `<sucursal>-<serie>-<folio>` (hasta 100 caracteres) |
| `datos.serie`, `datos.folio` | Serie y folio del ticket |
| `datos.sucursal` | `{id_origen, nombre, codigo_postal, zona_horaria}` de `branches` (`postal_code`) |
| `datos.id_sesion_caja`, `datos.vendedor` | Sesión de caja y `{id_origen, nombre}` del cajero |
| `datos.condicion`, `datos.requiere_factura`, `datos.precios_incluyen_impuestos` | Del documento de venta |
| `datos.renglones[].cantidad` | `Decimal(str(cantidad))` **antes** de calcular; la columna es `Float` |
| `datos.renglones[].valor_unitario`, `importe`, `descuento`, `total` | Del renglón, en cadenas decimales |
| `datos.renglones[].impuestos[]` | `{impuesto: "002", tipo_factor, tasa: "0.1600", base, importe}` desde el desglose fiscal (`iva_*` e `iva_tipo_factor` del renglón) |
| `datos.renglones[].clave_prod_serv`, `clave_unidad`, `objeto_impuesto` | `sat_clave_prod_serv`, `sat_clave_unidad`, `sat_objeto_imp` del producto **al momento de la venta** |
| `datos.totales` | `{subtotal, descuento, impuestos[] por tasa, total}`; las bases por tasa salen de `iva_base_16`, `iva_16`, `iva_base_8`, `iva_8`, `iva_base_0`, `iva_base_exenta`, `iva_base_no_objeto` |
| `datos.propina`, `datos.recargo_tarjeta` | `tip_amount` y el monto del recargo; fuera de la base gravada |
| `datos.pagos[]` | `{id_origen, metodo_origen, forma_pago_sat?, importe, referencia?}`; `metodo_origen` es el valor de Atlas ONE (`CASH`, `CARD`…) y Financials lo mapea con la conexión |
| `datos.cambio`, `datos.saldo_pendiente` | Del cobro |
| `datos.cliente` | Obligatorio según `condicion`/`requiere_factura` (el esquema lo exige con `if/then`): id de origen, nombre, RFC y datos fiscales |

Verifica los cuadres del contrato (`cuadre_renglon`, `cuadre_documento`, `cuadre_pagos`) en una prueba con: venta con IVA 16 %, venta mixta 16/0/exento, descuento por renglón, propina, recargo de tarjeta, venta a crédito, pago mixto efectivo + tarjeta. **Si tu desglose no cuadra con el contrato, corrige el desglose, no el evento.**

### Paso 4 · Cancelación, devolución, abono y cierre de caja

| Evento | Disparador en `atlas-one` | Clave de idempotencia |
|---|---|---|
| `pos.venta.cancelada` | Cancelación completa de una venta | `atlas-one:{org}:venta:{id}:cancelada` |
| `pos.devolucion.aprobada` | Devolución aprobada (parcial o total). **Evento propio con sus importes**; hoy la devolución reescribe la venta original: el evento debe llevar lo devuelto, no la venta nueva | `atlas-one:{org}:devolucion:{id_devolucion}:aprobada` |
| `pos.abono.registrado` | Abono a ventas a crédito, repartido por venta | `atlas-one:{org}:abono:{id}:registrado` |
| `pos.caja.cerrada` | Cierre de sesión de caja, con `numero_ventas` de la sesión | `atlas-one:{org}:caja:{id_sesion}:cerrada` |
| `pos.factura.solicitada` | El cliente pide factura de un ticket (F3/F4) | `atlas-one:{org}:venta:{id}:factura-solicitada` |

### Paso 5 · Recibir `financials.cfdi.actualizado`

1. Ruta `POST /api/integrations/financials/events` (sin JWT; autenticada por firma, ver `emisor.md` §5). Esta es la `url_retorno` que mandas al emparejar.
2. Columnas nuevas en la venta: `cfdi_uuid`, `cfdi_estado`, `cfdi_actualizado_en`, `cfdi_xml_ref`, `cfdi_pdf_ref`. Descarga XML y PDF de los enlaces firmados (caducan) y guárdalos donde el repo guarde archivos.
3. Si el evento trae `ventas_cubiertas` (factura global), marca esas ventas como incluidas en global para que la caja no permita facturarlas de nuevo.
4. Muestra el estado del CFDI en el detalle de la venta y en el reimpreso del ticket.

### Paso 6 · Resumen para conciliación

`GET /api/integrations/financials/resumen?fecha=AAAA-MM-DD[&tipo=…&detalle=1]`, firmado por Financials (`emisor.md` §6). Contrato de la respuesta en `conexion.md` §"Conciliación diaria". Cuenta por fecha local de la sucursal, no UTC.

### Paso 7 · (Después de F2) costo de lo vendido

Cuando Financials publique `pos.venta.registrada` v1.1 con `costo` opcional por renglón, envíalo desde el costo promedio vigente del inventario. Hasta entonces, no lo mandes: el esquema v1 lo rechazaría (`additionalProperties: false`).

## Lo que Atlas ONE **no** hace

- No calcula pólizas, cuentas contables ni saldos de Financials.
- No habla con el SAT ni con el proveedor de timbrado, ni guarda certificados.
- No manda el id de la organización de Financials en ningún cuerpo.
- No reescribe un evento enviado: una corrección es otro evento.

## Criterios de aceptación (además de la lista común de `../README.md`)

- [ ] Una venta sin factura en modo neto llega con base e IVA correctos por renglón y el total coincide al centavo con lo cobrado.
- [ ] Apagar el módulo `financials` o desconectar deja de encolar sin afectar la venta.
- [ ] Caer Financials durante una hora no pierde ni duplica eventos; al volver, la cola se vacía en orden.
- [ ] El resumen del día coincide con el reporte de ventas del punto de venta para la misma sucursal y fecha local.
- [ ] Un evento `financials.cfdi.actualizado` repetido no cambia nada.

## Preguntas abiertas (contestar en el PR o al dueño de Financials)

- Forma de pago: ¿Atlas ONE distingue débito de crédito? Si no, el mapeo cae al procesador sin distinguir y la conciliación de NetPay pierde detalle.
- Propinas y recargo: tratamiento contable y fiscal **[contador]**.
- Ventas con dos razones sociales en la misma organización: v1 no lo soporta (ADR-007).
