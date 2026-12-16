# Guía de integración · HRFlow (RRHH y nómina) → Financials

_2026-12-15 · Para quien trabaja en `hrflow-next` (monorepo TypeScript: `apps/api` Fastify 5 + Prisma + PostgreSQL, `apps/web` Next.js 14). Estado del lado de Financials: **diseño (F5; fase 6 del megaplan 09)**. Prioridad 2._

Lee antes: [`../README.md`](../README.md), [`../conexion.md`](../conexion.md), [`../emisor.md`](../emisor.md), `docs/contracts/eventos/README.md` y `docs/financials/09_MEGAPLAN_CFDI.md` §"Fase 6" de este repositorio. Del lado de HRFlow, `docs/NORTH_STAR.md` §4 punto 2 ya recoge el reparto.

## Reparto (aceptado el 2026-11-25)

**HRFlow calcula y autoriza; Financials sella, timbra, contabiliza y registra el pago.**

| Tema | HRFlow | Financials |
|---|---|---|
| Empleado, SDI, contrato, jornada, registro patronal | Dueño | Sólo lo que trae el recibo |
| Asistencia, faltas, incidencias, vacaciones | Dueño | — |
| ISR por tarifa, subsidio para el empleo, cuotas IMSS obrero y patronal por rama, INFONAVIT | **Dueño del cálculo** (6A) | Verifica cuadres; no recalcula |
| Corrida de nómina (versión, autorización) | Dueño | Lote de recibos |
| Movimientos afiliatorios (IDSE) y archivo SUA | Genera los archivos que la empresa sube | — |
| CFDI de nómina | Pide (evento) | **Sella, timbra, cancela y conserva** (6C) |
| Pólizas de nómina, provisión de cuotas, ISN, pagos | — | Dueño |
| Proveedor de timbrado, certificados | **Nunca** | Dueño |

## Lo que ya existe en `hrflow-next` (verificado el 2026-12-15, commit `38f3d34`)

| Pieza | Dónde | Situación |
|---|---|---|
| Datos fiscales del empleado | `Empleado` en `apps/api/prisma/schema.prisma`: `curp`, `rfc`, `nss`, `tipoContrato`, `periodicidadPago`… (PR #68) | Base para `datos.recibos[].empleado` y `laboral` |
| Patrón | `rfcPatron` en la empresa; `RegistroPatronal` (`clave`, `claseRiesgo`, `primaRiesgo` Decimal(8,5)) ligado a sucursales | Base para el registro patronal del recibo y para cuotas |
| SDI con historial | `HistorialSalario` (append-only, `salarioDiarioIntegrado` Decimal) | Base del cálculo IMSS |
| Nómina | `Nomina` (una fila por empleado y rango, `salarioBruto`, `deducciones`, `salarioNeto` Decimal(10,2), `pagado`) | **No es una corrida**: no tiene versión, autorización ni renglones con clave SAT. 6A la reemplaza |
| Multiempresa | Una base por empresa más una base de control (`apps/api/prisma/control/schema.prisma`) | La cola y la conexión viven en la base **de cada empresa** |
| Integración saliente | No existe | Por construir (pasos 3 a 5) |

## Trabajo en `hrflow-next`, por pasos

### Paso 1 · Corrida inmutable (6A, prerrequisito)

1. Modelos nuevos: `CorridaNomina` (`id` cuid, `version` int, `estado` `BORRADOR` → `AUTORIZADA` → `TIMBRADA_PARCIAL` | `TIMBRADA` | `CANCELADA`, `tipoNomina` O/E, `periodicidadPago` c_PeriodicidadPago, `fechaPago`, `fechaInicialPago`, `fechaFinalPago`, `autorizadaPor`, `autorizadaEn`), `ReciboNomina` (uno por empleado y versión, con `numDiasPagados` decimal y `estadoCfdi`), `RenglonRecibo` (tipo `PERCEPCION` | `DEDUCCION` | `OTRO_PAGO`, `claveSat` del catálogo c_TipoPercepcion / c_TipoDeduccion / c_TipoOtroPago, `clave` interna, `concepto`, `importeGravado`, `importeExento`, `importe`).
2. Una corrida autorizada **no se modifica**: corregir es crear la versión `n+1` con `alcance: "correccion"` y sólo los recibos que cambian.
3. Todo dinero en `Decimal` (Prisma `@db.Decimal(14,2)`) y aritmética con `decimal.js`; nunca `number`.

### Paso 2 · Motor fiscal (6A) **[contador]**

ISR por tarifa del periodo, subsidio para el empleo vigente en 2026, cuotas IMSS por rama (enfermedad y maternidad, invalidez y vida, cesantía y vejez, retiro, guarderías, riesgo de trabajo con `primaRiesgo`) con topes en UMA, INFONAVIT. Cada cifra con pruebas contra casos calculados por el contador. Las tablas (tarifas, UMA, salario mínimo) como datos versionados por año, no en código.

### Paso 3 · Conexión y cola de salida

1. En la base de cada empresa: `FinancialsConexion` (`connectionId`, `keyId`, `secretoCifrado`, `estado`, `urlFinancials`) y `FinancialsOutbox` (columnas de `emisor.md` §1, `cuerpo` como `String` ya serializado, `claveIdempotencia` única).
2. Pantalla en Configuración (rol administrador de la empresa) para pegar el código de emparejamiento y ver el estado; ruta en `apps/api/src/routes/config.ts` o una nueva `routes/financials.ts`, que llama `POST {FINANCIALS_URL}/api/integrations/hrflow/pair`.
3. La `url_retorno` **no aplica**: la API de HRFlow no está expuesta a internet. Financials no te hará `POST`; tú consultas (paso 5). Manda `url_retorno: null` al emparejar.
4. Despachador: proceso en segundo plano (Redis ya existe en `apps/api/src/redis.ts`; un job con bloqueo distribuido o `FOR UPDATE SKIP LOCKED` vía `$queryRaw`) que firma con `node:crypto` (`emisor.md` §3) y aplica la tabla de respuestas. Prueba del vector de firma obligatoria.

### Paso 4 · Emitir `rrhh.nomina.autorizada`

Al autorizar una corrida, en la misma transacción Prisma (`$transaction`), encola el evento. Esquema: `v1/rrhh.nomina.autorizada.schema.json`; ejemplo completo: `v1/ejemplos/rrhh.nomina.autorizada.json`.

| Campo | Regla |
|---|---|
| `emisor` | `hrflow` |
| `organizacion_origen` | `{id: <Empresa.id cuid>, slug: <Empresa.slug>}` |
| `clave_idempotencia` | `hrflow:{empresa}:corrida:{corrida.id}:v{version}` |
| `datos.corrida` | `{id_origen, version, descripcion}` |
| `datos.alcance` | `completa` o `correccion` |
| `datos.tipo_nomina`, `periodicidad_pago`, `fecha_pago`, `fecha_inicial_pago`, `fecha_final_pago` | Claves del SAT y fechas `AAAA-MM-DD` |
| `datos.autorizada_por`, `autorizada_en` | Usuario y hora con desfase |
| `datos.recibos[]` | `{id_recibo_origen, empleado, laboral, num_dias_pagados, percepciones, deducciones, otros_pagos, totales}` |
| `datos.recibos[].empleado` | `{id_origen, num_empleado, rfc, curp, nombre_fiscal, codigo_postal_fiscal}`. `num_empleado` es el código corto (1 a 15 caracteres), **nunca** el cuid |
| `datos.totales` | `{numero_recibos, total_percepciones, total_deducciones, total_otros_pagos, total_neto}` |

Cuadres que Financials exige (`cuadre_recibo`, `cuadre_corrida` en `tests/test_contratos_eventos.py`): gravado + exento = importe por renglón; suma de renglones = totales del recibo; neto = percepciones + otros pagos − deducciones; suma de recibos = totales de la corrida. Antes de encolar, valida que cada empleado tenga RFC, CURP, NSS (si aplica por régimen), código postal fiscal y nombre fiscal: es lo que el SAT valida contra el padrón.

### Paso 5 · Recibir `financials.nomina.timbrada` por consulta

Como HRFlow no recibe `POST` desde internet, consulta firmado (`emisor.md` §6):

`GET {FINANCIALS_URL}/api/integrations/hrflow/events?despues_de=<último id_evento recibido>&limite=50`

Respuesta: `{"items": [<eventos financials.nomina.timbrada con su sobre>], "siguiente": "<id_evento>" | null}` en orden. Para cada evento: verifica `organizacion_destino`, deduplica por `clave_idempotencia`, actualiza `ReciboNomina.estadoCfdi`, guarda UUID y descarga XML/PDF de los enlaces (caducan). Esquema: `v1/financials.nomina.timbrada.schema.json` (`datos`: `corrida`, `estado_corrida`, `recibos`, `resumen`). Un recibo rechazado se corrige y se manda en una versión nueva con `alcance: "correccion"` y sólo ese recibo; el lote no se repite.

Frecuencia: cada 60 s mientras haya corridas en `AUTORIZADA` o `TIMBRADA_PARCIAL`; cada hora si no.

### Paso 6 · Cuotas determinadas (después del paso 4)

Evento nuevo **`rrhh.cuotas.determinadas`**, sin esquema todavía. Propuesta para discutir; no lo emitas hasta que el esquema exista en `docs/contracts/eventos/v1/` con su ejemplo y prueba:

- Una por registro patronal y periodo: mensual (IMSS) y bimestral (INFONAVIT y RCV).
- Importes por rama, obrero y patronal por separado, como cadenas decimales; número de trabajadores; total a pagar; fecha límite (día 17).
- Clave: `hrflow:{empresa}:cuotas:{registro_patronal}:{AAAA-MM}`.

Con él, Financials crea la cuenta por pagar al IMSS con vencimiento, la póliza de cuotas patronales y lo pone en el calendario.

## Lo que HRFlow **no** hace

- No contrata proveedor de timbrado ni guarda certificados de sello.
- No calcula pólizas ni manda cuentas contables.
- No modifica una corrida autorizada.
- No manda `number` para dinero, ni cuids como `num_empleado`.

## Criterios de aceptación (además de la lista común)

- [ ] Una corrida de prueba de 2 empleados (ejemplo del contrato) se genera desde datos reales del modelo y valida contra el esquema y los cuadres.
- [ ] Reautorizar no sobrescribe: crea versión `n+1`.
- [ ] La consulta de resultados es idempotente y continúa donde se quedó tras reiniciar.
- [ ] Un recibo rechazado por RFC no inscrito se corrige y se re-envía solo, sin repetir el lote.

## Preguntas abiertas

- Pólizas de nómina, ISN por estado y tratamiento de incentivos **[contador]**.
- ¿Qué datos del empleado conserva Financials? El recibo timbrado los contiene; ADR-010 proponía no guardar maestros.
