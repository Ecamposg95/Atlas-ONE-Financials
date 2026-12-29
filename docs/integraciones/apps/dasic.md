# Guía de integración · DASIC Industrial (`dasic-atlas-api`) → Financials

_2026-12-15 · Para quien trabaja en `dasic-atlas-api` (FastAPI). Estado: **por decidir** (prioridad 4 del megaplan 12). No empieces código hasta que el dueño de Financials acepte el alcance y existan los esquemas._

## Contexto

DASIC tiene su propio sistema comercial: cotizador multimoneda, CRM, **remisiones con entregas parciales** (`app/models/remisiones.py`: `Remision`, `DetalleRemision`, `EstadoRemision`), inventario y **cobranza con antigüedad** (`app/models/finance.py`: `TransaccionCliente`, `TransaccionProveedor`), con catálogos del SAT de forma y método de pago (`app/models/sat.py`). Verificado el 2026-12-15, commit `284bae04`.

Eso se traslapa con Financials en la cartera (por cobrar y por pagar). Antes de integrar hay que decidir **quién es dueño de la cartera de DASIC** (ADR-010):

| Opción | Qué pasa | Recomendación |
|---|---|---|
| A · Financials es dueño | DASIC manda remisiones facturables y Financials lleva cobranza, CFDI y libro; DASIC deja de llevar su cobranza y la consulta | Sí, si DASIC quiere factura CFDI y contabilidad sin captura doble |
| B · DASIC sigue siendo dueño | DASIC manda cobros y pagos ya hechos como movimientos de dinero; Financials sólo contabiliza | Sólo si DASIC no va a facturar desde Financials |

## Eventos propuestos (opción A; sin esquema todavía)

Se escriben primero en `docs/contracts/eventos/v1/` con ejemplo y prueba, siguiendo el estilo de `pos.*`:

| Evento | Cuándo | Clave |
|---|---|---|
| `dasic.remision.facturable` | Una remisión (o una entrega parcial) queda lista para facturar, con renglones, claves SAT, moneda y tipo de cambio | `dasic:{org}:remision:{id}:facturable:{n_entrega}` |
| `dasic.remision.cancelada` | Se cancela antes de facturar | `dasic:{org}:remision:{id}:cancelada` |
| `dasic.cobro.registrado` | Un cobro aplicado a remisiones | `dasic:{org}:cobro:{id}:registrado` |
| `dasic.pago.registrado` | Un pago a proveedor | `dasic:{org}:pago:{id}:registrado` |

Multimoneda: el contrato v1 sólo acepta MXN (`moneda`). Una remisión en USD necesita la multimoneda mínima de F1 y una versión menor del contrato con `tipo_cambio` como cadena decimal de seis decimales.

## Cuando se apruebe

Sigue el mismo camino que `apps/atlas-one.md`: módulo/configuración, conexión por código, cola de salida con cuerpo serializado, despachador firmado, eventos, recepción de `financials.cfdi.actualizado`, resumen para conciliación. El emisor será `dasic` (requiere ADR que lo agregue a la lista cerrada).
