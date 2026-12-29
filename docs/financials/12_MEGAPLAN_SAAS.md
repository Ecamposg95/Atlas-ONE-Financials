# 12 · Megaplan SaaS: de lo funcional a lo comercial

_Atlas ONE Financials · 2026-12-15 · Estado: **propuesta**. Nada de lo que este documento marca como "por construir" existe todavía. Sustituye la sección "Next" de `docs/MVP_STATUS.md` como plan maestro; el megaplan de CFDI (`09_MEGAPLAN_CFDI.md`) sigue vigente y aquí se integra como bloque F3._

Documentación para quien construya las integraciones del lado de cada app (personas u otras IAs de desarrollo): [`docs/integraciones/`](../integraciones/README.md).

## Resumen ejecutivo

**Meta:** que Atlas ONE Financials sea el MVP con el que una pyme mexicana (o el despacho que la atiende) lleve **todo** su control contable, financiero, patrimonial y fiscal: libro, dinero, cartera, activos y deudas, SAT, facturación, nómina e IMSS; que atienda a **muchas organizaciones** como servicio (SaaS), y que **todas las apps de Atlas ONE** le entreguen sus hechos sin captura doble.

**Orden:** primero lo funcional (que el producto sirva completo a empresas reales, empezando por La Fe y las tiendas de Atlas ONE), después lo comercial (registro abierto, planes, cobro, canal de despachos). No se vende lo que no se ha probado con un cliente real.

**Punto de partida (verificado en el código el 2026-12-15):**

| Pieza | Estado |
|---|---|
| Multi-empresa por usuario | **Ya existe.** Membresías con rol, encabezado `X-Organization-ID` validado (`app/security/deps.py`), alta de empresa (`POST /api/organizations`), selector de empresa (`CompanySwitcher`), cartera del despacho (`/api/portfolio`, página "Mis empresas"), prueba de aislamiento (`tests/test_tenant_isolation.py`) |
| Libro, dinero, cartera, reportes | En producción (ver `docs/MVP_STATUS.md`): partida doble, folios, cierres, CxC/CxP, conciliación bancaria, cortes, importación, autorizaciones, bitácora |
| Patrimonio | En producción: activo fijo con depreciación por job, préstamos completos, apertura provisional, regularización contra patrimonio |
| SAT | Contabilidad electrónica (catálogo y balanza XML 1.3), puente CONTPAQi. Falta: impuestos del mes, DIOT, CFDI recibidos masivos |
| Facturación CFDI | Datos fiscales, documento, validación previa, sellado y timbrado **apagados** (`CFDI_TIMBRADO_HABILITADO=false`). Faltan llaves en KMS, proveedor contratado y UI |
| Nómina e IMSS | Nada en Financials. HRFlow ya tiene datos fiscales del empleado y del patrón (PR #68) y decidió que Financials timbra (`docs/north-star` de HRFlow, commit `7a35921`); aún no calcula ISR/IMSS fiscal |
| Plataforma SaaS | **No existe**: no hay superadministrador, estado de organización, planes, módulos por organización, límites, registro con verificación ni cobro |
| Integraciones | Sólo la llave de agente `ak_` (Cortex ya la usa: `atlas-cortex/app/routers/arca.py`). Contrato de eventos v1 diseñado (`docs/contracts/eventos/`), **sin receptor ni conexiones** |

## Principios que no cambian

1. Los invariantes de `AGENTS.md` mandan sobre todo este plan: partida doble, tenant isolation, `Decimal`, saldos sólo por `record_transaction`, reglas sólo en `rules.py`, folios inmutables, revertir en vez de borrar.
2. **La organización de Financials sale de una membresía o de una conexión autenticada, nunca del cuerpo de la petición.** Esto aplica igual al superadministrador y a las apps conectadas.
3. **Nada externo escribe al libro.** Una app conectada manda hechos; Financials los convierte en operaciones vía los services de dominio, o en propuestas para aprobación humana.
4. **Cada dato tiene un dueño** (ADR-010): Atlas ONE es dueño de la venta, el ticket, el producto, la sucursal y el inventario; HRFlow, del empleado, la asistencia y el cálculo de nómina; Financials, del libro, los saldos, la cartera, los documentos fiscales y las obligaciones ante el SAT. Nadie duplica el motor de otro.
5. **Suspender no es borrar.** Una organización que deja de pagar pasa a sólo lectura y conserva todo; el SAT exige conservar la contabilidad cinco años.
6. Nada se anuncia como "cumple con el SAT" o "listo para IMSS" sin evidencia en el ambiente real o de pruebas del tercero **[contador]**.

## Mapa de etapas

```mermaid
flowchart LR
    subgraph A[Etapa A · Funcional]
        F0[F0 Cimientos SaaS] --> F2[F2 Hub de integraciones]
        F1[F1 Núcleo completo] --> F4[F4 SAT]
        F2 --> F3[F3 Facturación CFDI]
        F3 --> F5[F5 Nómina e IMSS]
        F2 --> F6[F6 Resto de apps]
        F4 --> F5
    end
    subgraph B[Etapa B · Comercial]
        C1[C1 Registro y prueba] --> C2[C2 Planes y cobro]
        C2 --> C3[C3 Canal despachos]
        C4[C4 Operación SaaS]
    end
    F0 --> C1
    F3 --> C2
```

Tamaños relativos: S, M, L, XL. No son fechas. F0 y F1 pueden ir en paralelo; F3 ya está en curso (megaplan 09).

## Corte del MVP

Lo que cuenta como "MVP completo" para empezar a cobrar:

| Área | Entra al MVP | Queda para después |
|---|---|---|
| Contable | Todo lo que ya existe + estados NIF, cierre mensual guiado | Consolidación de grupo (ADR-015: suite EPM) |
| Financiero | Dinero, cartera, conciliación, presupuesto simple por categoría | Proyecciones de escenarios |
| Patrimonial | Activo fijo, préstamos, inversiones, capital y aportaciones, balance patrimonial | Revaluación, arrendamiento NIF D-5 |
| SAT | Impuestos del mes (IVA e ISR provisional), retenciones, DIOT, contabilidad electrónica, CFDI recibidos | Declaración anual asistida |
| Facturación | Factura individual, global, complemento de pagos, notas de crédito | Comercio exterior, carta porte |
| Nómina | CFDI de nómina desde HRFlow, pólizas de nómina, retenciones | Cálculo propio en Financials (nunca: es de HRFlow) |
| IMSS | Pólizas y pago de cuotas obrero-patronales, INFONAVIT, ISN, calendario | Envío directo a IDSE/SUA (no hay API pública) |
| SaaS | Consola de plataforma, módulos por plan, registro con prueba, cobro recurrente | SSO con Atlas ONE, marketplace |
| Integraciones | Atlas ONE (POS) y HRFlow por eventos; Cortex por llave de agente | WMS, DASIC, Rmazh (ver F6) |

---

# Etapa A · Funcional

## F0 · Cimientos SaaS (L)

Lo que hace falta para operar muchas organizaciones como servicio, sin cobrar todavía.

**Plataforma (superadministrador)** — ADR-019 propuesto abajo.
- `users.is_platform_admin` (bandera, no un rol de organización). Se otorga sólo por script en el servidor (`scripts/plataforma_admin.py --email … --grant|--revoke`), nunca por API.
- Rutas `/api/platform/*` con dependencia propia `require_platform_admin`. **Nunca** reutilizan `get_current_org_id`: la organización viaja en la ruta (`/api/platform/organizations/{id}`) y cada acción queda en bitácora de plataforma.
- Pantallas (`/plataforma`): organizaciones (buscar, estado, plan, módulos, miembros, uso, última actividad), usuarios (buscar, bloquear, forzar cambio de contraseña), bitácora, salud de integraciones.
- **Acceso de soporte**: el superadministrador no entra a los datos de una empresa por defecto. Para verlos abre una sesión de soporte con motivo, de sólo lectura, con caducidad de 60 min, visible para el dueño en su bitácora (`change_log` con `source="platform"`). Escribir en nombre de un cliente queda fuera del MVP.
- Bitácora de plataforma `platform_audit_log` (append-only, como `change_log`).

**Estado de la organización**
- `organizations.status`: `TRIAL`, `ACTIVE`, `PAST_DUE`, `READ_ONLY`, `SUSPENDED`, `CLOSED`. Más `trial_ends_at`, `status_reason`, `status_changed_at`.
- Una sola dependencia evalúa el estado en cada petición (dentro de `get_current_membership`): `READ_ONLY` y `PAST_DUE` vencido bloquean métodos de escritura con 402 `{"detail": "Tu suscripción está vencida; puedes consultar y descargar, no registrar."}`; `SUSPENDED` sólo permite exportar; `CLOSED` no entra. Los jobs (depreciación, recurrentes) saltan las organizaciones que no estén `TRIAL` o `ACTIVE`.
- Exportación completa de la empresa (Excel de libros + XML SAT + adjuntos en ZIP) disponible en cualquier estado excepto `CLOSED`: es la salida digna.

**Módulos y límites (ADR-014)**
- Tabla `organization_modules` `(organization_id, module_key, enabled, config)` y catálogo en código `app/core/modules.py` con claves estables: `ledger`, `money`, `portfolio_ar_ap`, `bank_reconciliation`, `cash_cuts`, `fixed_assets`, `loans`, `imports`, `analytics`, `assistant`, `agents`, `cfdi`, `sat_tax`, `payroll`, `imss`, `integrations`.
- Dependencia `require_module("cfdi")` en cada router. Módulo apagado = 403 `"Tu plan no incluye Facturación."`. `/api/me` devuelve `modules` y la navegación del front se arma con eso.
- Límites por plan evaluados en backend: usuarios por organización, organizaciones por usuario (despacho), timbres al mes, conexiones activas, presupuesto del asistente (ya existe `ai_budget_usd`).
- Un **plan** (C2) es un preset versionado de módulos y límites; en F0 los presets existen pero se asignan a mano desde la consola.

**Sesión y seguridad**
- ADR-016: access de 30 min, refresh en cookie `HttpOnly; Secure; SameSite=Lax` con rotación y revocación (`refresh_tokens` con hash). El front deja de guardar el refresh en `localStorage`.
- Segundo factor (TOTP) opcional para todos, obligatorio para superadministradores y para quien custodia el certificado de sello.
- Límite de intentos en almacén compartido (hoy en memoria) antes de correr más de una réplica.
- Aislamiento: ampliar `tests/test_tenant_isolation.py` con un barrido automático: cada ruta GET/POST que recibe un id de otra organización responde 404/403.

**Hecho cuando:** un superadministrador crea una organización en prueba, apaga un módulo y el dueño recibe 403 al usarlo; una organización en `READ_ONLY` consulta y exporta pero no registra; ninguna acción de plataforma deja de estar en bitácora; la prueba de barrido de aislamiento corre en CI.

## F1 · Núcleo contable, financiero y patrimonial completo (L)

Cerrar los huecos para que una empresa no necesite otro sistema para su contabilidad.

- **Estados financieros NIF** (Fase 1 · B del plan anterior): estado de resultados por función y naturaleza, balance clasificado, cambios en el capital contable, flujo de efectivo indirecto; notas mínimas; PDF firmado por fecha de corte.
- **Patrimonio**: inversiones (plazo fijo, fondos) como cuenta de dinero de tipo `INVESTMENT` con rendimiento a 4xxx; aportaciones y retiros de socios (3100) con su regla; dividendos; préstamos de y a socios; "Patrimonio de la empresa" como vista (activos − pasivos por familia, evolución mensual).
- **Cierre mensual guiado**: lista de verificación por mes (conciliación cerrada, cortes entregados, depreciación corrida, CFDI recibidos cruzados, impuestos calculados) que bloquea el candado hasta resolver o justificar.
- **Presupuesto simple** por categoría y mes (ADR-015 lo permite), con real contra presupuesto. Nada de escenarios.
- **Multimoneda mínima**: cuentas de dinero en USD con tipo de cambio del DOF por día y póliza de fluctuación cambiaria al cierre (7xxx) **[contador]**. Sólo si un cliente real lo pide antes de C2.
- Deuda técnica que toca al libro: `cash_flow.opening_cash`, code-splitting del bundle.

**Hecho cuando:** La Fe cierra un mes completo sin hoja de cálculo auxiliar y el contador firma los estados NIF que salen de Financials.

## F2 · Hub de integraciones (L)

El conector genérico que usarán **todas** las apps de Atlas ONE. Diseño detallado y endpoints: [`docs/integraciones/`](../integraciones/README.md). Aceptar ADR-011 y ADR-012 y crear ADR-020.

- **Conexión** (`integration_connections`): una por organización de Financials y app emisora (`atlas-one`, `hrflow`, `dasic`…; el WMS pasa por Atlas ONE). Guarda el id de la empresa en la app, hasta dos secretos HMAC vigentes (cifrados con una llave maestra en KMS, la misma infraestructura de ADR-017), URL de retorno, mapeos (sucursal → unidad de negocio, forma de pago → cuenta de dinero, categoría), modo (`AUTOMATICO` o `PROPUESTA`) y estado (`PENDIENTE`, `ACTIVA`, `PAUSADA`, `REVOCADA`).
- **Emparejamiento**: el dueño genera en Financials un código de un solo uso (15 min); el administrador de la app lo captura y la app llama `POST /api/integrations/{emisor}/pair` para recibir `key_id` y secreto. Nadie copia secretos a mano. Alternativa para Atlas ONE plataforma: aprovisionamiento por llave de plataforma (`POST /api/platform/v1/provision`), sólo cuando exista C1.
- **Recepción**: `POST /api/integrations/{emisor}/events` con firma, ventana, idempotencia, guardar antes de procesar y estados del contrato v1 (`docs/contracts/eventos/README.md`).
- **Procesadores por tipo de evento** en `app/domains/integrations/handlers/<emisor>/<tipo>.py`, que llaman a los services de dominio (`build_income`, `build_receivable`, cortes…). Nunca a `post_journal_entry` directo.
- **Salida**: outbox durable (ADR-012) con worker y reintentos 1/5/25/125/625 s; primeros eventos `financials.cfdi.actualizado` y `financials.nomina.timbrada`.
- **Conciliación diaria** por conexión: totales de la app (endpoint de resumen que cada app expone) contra lo recibido y lo contabilizado; diferencias a una bandeja.
- **Pantalla Integraciones** (Configuración): conexiones, emparejar, pausar, rotar secreto, mapeos, eventos recientes con estado, reprocesar fallidos, conciliación.
- **Atlas ONE primero**: `pos.venta.registrada`, `pos.venta.cancelada`, `pos.devolucion.aprobada`, `pos.abono.registrado`, `pos.caja.cerrada`. Reglas contables nuevas en `rules.py` (venta POS, propinas, recargo de tarjeta **[contador]**).

**Hecho cuando:** una tienda de prueba de Atlas ONE vende, cancela, devuelve y cierra caja, y en Financials aparecen ingresos, CxC y cortes cuadrados contra el reporte de caja; reenviar cualquier evento no duplica; una regla que falla deja el evento reprocesable desde la pantalla.

## F3 · Facturación CFDI (XL, en curso)

Se ejecuta tal cual `09_MEGAPLAN_CFDI.md`: fases 0 a 5 y 7 (custodia en KMS, factura individual, conexión con Atlas ONE —que aquí es F2—, global y por ticket, pagos y egresos, operación). Lo que agrega este plan:

- **Pantalla de facturación** para empresas sin punto de venta (alta desde un ingreso o CxC, PDF, envío por correo, cancelación).
- **Timbres como consumo medido** por organización (`stamp_usage`), con tope del plan y aviso al 80 %.
- **Atlas Tech como primer emisor real**: la factura del propio servicio SaaS (C2) se timbra con Financials. Es la prueba de producción más barata.

## F4 · SAT: impuestos del mes y obligaciones (L)

Financials calcula y prepara; **el contribuyente o su contador presenta** en el portal del SAT (no hay API pública para declarar). Ver ADR-013: todo vive en la capa de localización y no contiene reglas contables.

- **CFDI recibidos (E-01)**: importar XML (ya existe uno a uno en gastos) y en lote por ZIP; cruce con gastos registrados; propuestas de gasto para lo no registrado. **Descarga masiva del SAT** exige la e.firma del contribuyente: decisión P4 abajo; hasta decidirla, carga manual del ZIP que el contador baja del portal.
- **Impuestos del mes**: papel de trabajo de IVA (causado por flujo cobrado, acreditable por flujo pagado, retenido, saldo a favor) e ISR provisional (coeficiente de utilidad o flujo según régimen; RESICO PF y PM) **[contador]**. Cada cifra con su desglose hasta la operación.
- **Retenciones**: ya viven en 2400/2410; reporte de entero mensual y CFDI de retenciones cuando aplique.
- **DIOT**: archivo del layout vigente desde los pagos a proveedores con RFC.
- **Contabilidad electrónica**: ya existe; agregar pólizas del periodo (XML) para requerimientos.
- **Validaciones**: lista 69-B y 69 (EFOS) contra proveedores, con aviso antes de registrar; régimen y código postal del receptor (ya en F3).
- **Calendario de obligaciones** por organización (día 17, DIOT, anual, IMSS día 17, ISN estatal) con avisos en Inicio y correo.
- **Opinión de cumplimiento y constancia**: carga del PDF con fecha y vigencia; aviso al vencer.

**Hecho cuando:** el contador de La Fe presenta la declaración mensual de IVA e ISR con las cifras de Financials sin recalcular en Excel, y la DIOT generada pasa la validación del SAT.

## F5 · Nómina e IMSS (XL, repartido con HRFlow)

Reparto de responsabilidades (ADR-022 propuesto):

| Tema | HRFlow (RRHH) | Financials |
|---|---|---|
| Empleado, alta, baja, salario, SDI | Dueño | Sólo referencia en el recibo |
| Asistencia, incidencias, vacaciones | Dueño | — |
| Cálculo de ISR, subsidio, cuotas IMSS e INFONAVIT | Dueño (6A del megaplan 09) | Valida cuadres, no recalcula |
| Movimientos afiliatorios (IDSE) y archivo SUA | Genera el archivo para que la empresa lo suba | — |
| CFDI de nómina | Pide | **Sella, timbra, cancela y conserva** (6C) |
| Pólizas de nómina, provisión de cuotas, ISN, pago | — | **Dueño** (`rules.py`) |
| Pago de la nómina (dispersión) | Autoriza | Registra la salida de banco y concilia |
| Pago de cuotas (SUA/línea de captura) | Entrega la cédula de determinación | Registra el pago, concilia y lo pone en el calendario |

Entregables en Financials:
- Receptor de `rrhh.nomina.autorizada` (ya tiene esquema) y de un evento nuevo `rrhh.cuotas.determinadas` (cédula mensual IMSS y bimestral INFONAVIT por registro patronal, con importes obrero y patronal por rama) — esquema por escribir en `docs/contracts/eventos/v1/`.
- Pólizas: provisión de nómina (5xxx sueldos contra 2xxx por pagar), retenciones de ISR (2400) e IMSS obrero, cuotas patronales, INFONAVIT, ISN estatal por tasa del estado del centro de trabajo, pago **[contador]**.
- CFDI de nómina por recibo, por lote, con resultado por recibo (`financials.nomina.timbrada`).
- Calendario: IMSS mensual (día 17), INFONAVIT bimestral, ISN según estado, ISR retenido (día 17).
- Reportes: costo de nómina por unidad de negocio (las unidades ya existen) y por periodo.

En HRFlow (lo construye otro equipo o IA; guía en [`docs/integraciones/apps/hrflow.md`](../integraciones/apps/hrflow.md)): motor fiscal decimal (ISR por tarifa, subsidio 2026, IMSS por rama con topes en UMA, INFONAVIT), corrida inmutable con versión, emisión de eventos firmados desde una cola durable.

**Hecho cuando:** una nómina quincenal de prueba sale timbrada completa, la póliza cuadra con la suma de recibos, la cédula IMSS del mes queda como CxP con vencimiento el 17 y su pago se concilia contra el banco.

## F6 · Resto de las apps de Atlas ONE (M por app)

Todas usan el mismo hub (F2); ninguna requiere endpoints propios en Financials. Guías por app en [`docs/integraciones/apps/`](../integraciones/apps/).

| App | Qué le manda a Financials | Qué recibe | Prioridad |
|---|---|---|---|
| **Atlas ONE** (POS, `atlas-one`) | Ventas, cancelaciones, devoluciones, abonos, cierres de caja, solicitudes de factura; luego compras y costo de ventas | Estado del CFDI | 1 (F2) |
| **HRFlow** (`hrflow-next`) | Nómina autorizada, cuotas determinadas | Recibos timbrados | 2 (F5) |
| **Atlas Cortex** | Nada por eventos: lee y propone con llave `ak_` (ya existe) | Respuestas de la API de agentes | Ya conectado; ampliar herramientas |
| **WMS** (`wms.atlasone`) | Nada directo: sus ajustes de conteo se aplican en Atlas ONE (`/inventory/adjust`), y es Atlas ONE, dueño del inventario, quien avisa el ajuste valuado | — | 3, vía Atlas ONE |
| **DASIC** (`dasic-atlas-api`) | Remisiones facturables, cobros y pagos | Estado del CFDI | 4, si DASIC deja su cobranza propia |
| **Atlas Rmazh** | — | — | No (D4 del megaplan 09: sus tiendas se mudan a Atlas ONE) |
| **Print Agent** | — | — | No aplica: imprime, no tiene hechos financieros |

**Inventario y costo de ventas** (decisión P8): el inventario es de Atlas ONE (ADR-010). Financials recibe el costo de lo vendido en cada venta (`costo` por renglón, campo opcional nuevo en `pos.venta.registrada` v1.1) y los ajustes valuados (que Atlas ONE emite, incluidos los que origina un conteo del WMS), y lleva sólo dos cuentas nuevas del catálogo (inventario de mercancía en el activo circulante y costo de ventas en 5xxx; códigos y agrupador SAT **[contador]**). Hoy no existen: 1300 es "Otros Activos". Nunca un kárdex propio.

---

# Etapa B · Comercial

## C1 · Registro autoservicio y prueba (M)

- El registro público ya existe (`POST /api/auth/register`, `app/domains/auth/router.py`); se le agrega: verificación de correo (enlace firmado de un uso, 24 h), aceptación de términos y aviso de privacidad versionados (`legal_acceptances`), Turnstile o equivalente contra bots, y la organización nace en `TRIAL` con `trial_ends_at` a 14 días.
- **Onboarding por tipo de negocio** con presets (ADR-014): comercio, servicios profesionales, salud, despacho contable. El preset define módulos, categorías iniciales y navegación; nunca bifurca código.
- **Invitar al contador** como paso del onboarding (rol `ACCOUNTANT`); invitaciones con enlace y caducidad (hoy, si la persona no tiene cuenta, quien la invita le fija la contraseña en `POST /api/organizations/current/members`).
- Restablecer contraseña por correo (hoy no existe). Requiere proveedor de correo transaccional (decisión P3).
- Aprovisionamiento desde Atlas ONE: una organización de Atlas ONE que enciende el módulo "Financials" en su plataforma llama `POST /api/platform/v1/provision` y recibe la organización creada, el código de emparejamiento y la invitación al dueño. Detalle en [`docs/integraciones/conexion.md`](../integraciones/conexion.md).

**Hecho cuando:** una persona sin relación con Atlas Tech se registra, verifica su correo, elige su tipo de negocio, invita a su contador y registra su primera venta sin ayuda.

## C2 · Planes y cobro (L)

- **Planes** como presets versionados de módulos y límites (`plans`, `organization_subscriptions`). Propuesta de escalones, precios por decidir (P2): Esencial (dinero, cartera, reportes), Negocio (+ contabilidad, SAT, facturación, conciliación, integraciones), Nómina (+ nómina e IMSS, por empleado), Despacho (muchas empresas, por empresa activa).
- **Cobro** con proveedor de pagos recurrentes (decisión P1; recomendación: Stripe Billing, que en México cobra tarjeta y OXXO en MXN). Webhooks del proveedor entran por el mismo patrón de idempotencia del hub. Financials no guarda datos de tarjeta.
- **Ciclo de cobro**: `ACTIVE` → falla de pago → `PAST_DUE` (7 días, aviso diario) → `READ_ONLY` (30 días) → `SUSPENDED`. Nunca se borra; `CLOSED` sólo a petición del dueño, con exportación previa y conservación legal de 5 años **[abogado]**.
- **Consumo medido**: timbres y asistente por encima del plan, facturados a mes vencido.
- **Factura del servicio** timbrada por Financials (F3) con Atlas Tech como emisor.
- Portal de suscripción del dueño: plan, uso, facturas, método de pago, cambiar o cancelar.

**Hecho cuando:** una organización en prueba paga con tarjeta, recibe su CFDI, sube de plan y se le habilita el módulo al instante; una tarjeta rechazada lleva la cuenta a sólo lectura sin perder un dato.

## C3 · Canal de despachos contables (M)

- La cartera ya existe; se agrega facturación al despacho por empresa activa, alta de empresas cliente sin que el cliente pague, transferencia de la empresa al cliente (cambia el dueño y la suscripción), y plantillas del despacho (catálogo, categorías, calendario) aplicables a cada cliente.
- Tablero del despacho: obligaciones vencidas por cliente, meses sin cerrar, CFDI recibidos sin registrar.

## C4 · Operación del SaaS (M, continuo desde F0)

- Observabilidad: errores (Sentry o equivalente), métricas por organización (peticiones, eventos, timbres), alertas de integración y de jobs.
- Respaldos: el nocturno del servidor ya existe (14 días); agregar copia fuera del servidor y prueba de restauración trimestral documentada.
- Página de estado y avisos de mantenimiento (los avisos ya existen: `avisos/*.json`).
- Legal **[abogado]**: términos de servicio, aviso de privacidad (ley de 2025), contrato de encargo de tratamiento, contrato de custodia del certificado (ADR-017), política de conservación.
- Soporte: canal, tiempos de respuesta por plan, sesiones de soporte de F0.
- Escala: hoy una réplica en `atlas-prod-01`. Antes de pasar de ~50 organizaciones activas, medir y decidir (P7).

---

## Decisiones de arquitectura nuevas (propuestas)

Siguen la numeración de `docs/decisions/` (019 en adelante). Al aceptarse, cada una pasa a su propio archivo.

| ADR | Tema | Propuesta |
|---|---|---|
| 019 | Plataforma y estado de la organización | Superadministrador como bandera de usuario otorgada por script; rutas `/api/platform/*` sin contexto de organización; sesión de soporte de sólo lectura con motivo y caducidad; estados `TRIAL…CLOSED` evaluados en una sola dependencia |
| 020 | Conexiones de integración y emparejamiento | Una conexión por organización y app; código de emparejamiento de un uso; secretos HMAC cifrados con llave maestra en KMS; procesadores por tipo de evento que sólo llaman services; modo automático o propuesta por conexión |
| 021 | Planes, cobro y suspensión | Plan = preset versionado (ADR-014); proveedor de pagos externo sin datos de tarjeta en Financials; suspender nunca borra; consumo medido |
| 022 | Nómina e IMSS repartidos con RRHH | HRFlow calcula y autoriza; Financials timbra, contabiliza y paga; nadie duplica el motor del otro |

ADR por aceptar que este plan necesita: 011 (eventos entrantes), 012 (outbox, deja de estar diferida: F2 es su primer consumidor), 014 (módulos y presets), 016 (sesión).

## Decisiones que necesita el founder

| # | Decisión | Recomendación | Por qué |
|---|---|---|---|
| P1 | Proveedor de cobro recurrente | Stripe Billing | Tarjeta y OXXO en MXN, portal de cliente y webhooks maduros; Conekta o Mercado Pago como alternativa si la comisión pesa |
| P2 | Planes y precios | Cuatro escalones (Esencial, Negocio, Nómina, Despacho) con precio por decidir tras medir costo de timbre, asistente y servidor por organización | No hay dato de costo por organización todavía |
| P3 | Correo transaccional | Un proveedor con dominio propio verificado (SPF, DKIM, DMARC) | Verificación, invitaciones, restablecer contraseña y avisos lo necesitan desde C1 |
| P4 | Descarga masiva de CFDI del SAT | Diferirla: carga manual del ZIP en el MVP | Exige la e.firma, que es más delicada que el certificado de sello; custodiarla requiere su propio ADR y dictamen legal **[abogado]** |
| P5 | Dueño del cálculo de nómina e IMSS | HRFlow (ADR-022) | Ya es dueño del empleado y su north star lo dice; duplicar el motor duplica errores |
| P6 | Emparejamiento o aprovisionamiento con Atlas ONE | Emparejamiento por código en F2; aprovisionamiento por API en C1 | El emparejamiento no exige confianza de plataforma a plataforma y sirve para todas las apps |
| P7 | Escala | Una réplica hasta ~50 organizaciones activas; luego límite de intentos compartido y segunda réplica | Hoy el límite de intentos vive en memoria |
| P8 | Inventario y costo de ventas | Atlas ONE manda el costo; Financials sólo lleva inventario y costo de ventas como cuentas de mayor (por crear) | ADR-010: un dueño por dato |
| P9 | Una organización con varios RFC | Mantener ADR-007: un RFC por organización; el despacho agrupa | El libro y los folios son por organización |

## Riesgos

| Riesgo | Efecto | Mitigación |
|---|---|---|
| Fuga entre organizaciones al crecer el número de rutas | Pérdida de confianza, riesgo legal | Barrido automático de aislamiento en CI (F0); la organización nunca sale del cuerpo |
| El superadministrador ve datos de clientes sin control | Riesgo legal y de confianza | Sesión de soporte con motivo, sólo lectura, caducidad y visible al dueño |
| Cobrar antes de que lo fiscal esté probado | Reclamos y bajas | C2 sólo después de que F3 timbre en producción para Atlas Tech y La Fe |
| HRFlow no llega a nómina fiscal | F5 se detiene | 6C avanza con eventos sintéticos; IMSS en Financials empieza por pólizas y pagos capturados a mano desde la cédula |
| Cada app integra "a su modo" | Duplicados, cuadres rotos | Un solo hub, contrato con esquemas cerrados, vector de firma, checklist de aceptación por app (`docs/integraciones/`) |
| Suspender borra o bloquea la exportación | Incumplir la conservación de 5 años | Suspender nunca borra; exportar siempre disponible salvo `CLOSED` |
| Afirmar cumplimiento sin evidencia | Riesgo comercial y legal | Ningún material dice "cumple" sin prueba en el ambiente del tercero |

## Primeros pasos

1. Decidir P1, P3, P5 y P6; aceptar ADR-011, 012, 014 y 016.
2. Arrancar F0 (plataforma, estado, módulos) y F2 (conexión, emparejamiento, receptor) en paralelo: no se pisan.
3. Pasar a la IA o equipo de Atlas ONE la guía [`docs/integraciones/apps/atlas-one.md`](../integraciones/apps/atlas-one.md): su trabajo de IVA en todas las ventas y claves del SAT por producto no depende de Financials y desbloquea F2 y F3.
4. Pasar a HRFlow la guía [`docs/integraciones/apps/hrflow.md`](../integraciones/apps/hrflow.md) (fase 6A).
5. Seguir la fase 0/1 del megaplan 09 (KMS y proveedor de timbrado).
6. C1 empieza cuando F0 está en producción; C2 cuando F3 timbra en producción.
