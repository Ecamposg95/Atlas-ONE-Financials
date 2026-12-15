# LaFe — Ronda 3: plan de trabajo

_Actualizado el 11-dic-2026 con las respuestas de Abraham (ola 4c); el 10-dic con la «Lista 4» de La Fe (ver Ola 4); el 8-dic con la «Lista 3» (ver Ola 3). Fuente original: «Lista 2: áreas de oportunidad» de La Fe (16 puntos, 3-dic-2026) con tres capturas (gasto pagado que quieren cambiar de fecha y monto, aviso de ingreso cobrado con fecha futura, modal Corregir sin fecha). Cotejado el 4-dic-2026 contra `main` (`b79998d`) por cinco revisiones de diseño en paralelo (correcciones, IVA y captura, apertura y reportes, importación y caja, conciliación y préstamos) más lo aprendido en las correcciones manuales en producción del 3-dic. Sigue a [`BACKLOG_RONDA2.md`](BACKLOG_RONDA2.md), cuyos lotes A–F están en producción._

**Objetivo:** que La Fe corrija cualquier error sin cancelar y recapturar, cargue por archivo lo que hoy teclea, y que cada cifra tenga explicación, sin romper los invariantes de [`AGENTS.md`](../../AGENTS.md).

**Cómo leer este documento.**

| Sección | Qué hay |
|---|---|
| [1. Estado de los 16 puntos](#1-estado-de-los-16-puntos) | Qué existe hoy, con evidencia |
| [2. Respuestas que ya se pueden dar](#2-respuestas-que-ya-se-pueden-dar) | Preguntas del cliente que no requieren desarrollo |
| [3. Lo que aprendimos el 3-dic](#3-lo-que-aprendimos-el-3-dic) | Por qué no más correcciones por script |
| [4. Decisiones de diseño](#4-decisiones-de-diseño-brainstorming) | Opciones evaluadas y la elegida |
| [5. Olas y lotes en paralelo](#5-olas-y-lotes-en-paralelo) | El plan: qué corre a la vez y en qué orden |
| [6. Migraciones](#6-migraciones-un-solo-head) | Orden reservado para no chocar |
| [7. Bloqueos y preguntas](#7-bloqueos-y-preguntas) | Por persona |
| [8. Errores encontrados](#8-errores-encontrados-en-la-revisión) | Bugs que salen de la revisión |
| [9. Forma de trabajo](#9-forma-de-trabajo-y-entrega) | Ventana de despliegue, novedades, criterio de terminado |

IDs: **R3-NN** es el punto del cliente; las tareas llevan lote y número (G2, I3…). Tamaño **S** (horas a un día), **M** (unos días), **L** (una semana o más).

---

## 1. Estado de los 16 puntos

| # | Punto | Estado | Evidencia | Lote |
|---|---|---|---|---|
| 1 | Fecha de corte al 1-dic o por cuenta | 🟡 Corte global; no se mueve si ya hay aperturas (Caja central tiene la suya) | `opening/service.py:140` | A |
| 2 | Corregir fecha, monto y cuenta de lo pagado/cobrado con reverso | ❌ Rechazado: «cancélalo y regístralo de nuevo» | `expenses/service.py:240,298`, `income/service.py:311` | G |
| 3 | IVA 16 % y 8 % en Corregir y en lote | ❌ Solo tratamientos sin tasa; el selector solo aparece si la tasa es 0 | `OperationDetailModal.tsx:45,377`, `BulkCorrectionModal.tsx:181` | G |
| 4 | Por pagar: Editar y pago parcial | 🟡 Parcial sí; no hay PATCH | `payables/router.py:110-204` | G |
| 5 | Concepto > 30, notas visibles, búsqueda por monto o texto | 🟡 Concepto admite 500 (no encontramos el corte a 30: falta ejemplo); `q` no busca en notas ni monto; notas no se ven en la lista | `expenses/listing.py:49` | B |
| 6 | Importador con IVA, notas, proveedor y proyecto | 🟡 Genérico sin esas columnas; confirmar fuerza tasa 0 | `imports/schemas.py:13`, `imports/service.py:915` | I |
| 7 | Importar por pagar y préstamos | ❌ | `import_batch.py:6` | I |
| 8 | Cortes en lote y cajas sin entregar por fecha | 🟡 Pendientes solo de hoy; `hand_over` ya sirve para el lote | `cash_cuts/service.py:486,553` | I |
| 9 | Formato de Toronja | ❓ Ver respuesta §2 | `services/imports/toronja.py` | I |
| 10 | Subcategorías, categorías propias, categoría por renglón | 🟡 Categorías propias ya existen (#47); sin subcategorías ni renglones; el XML recibido no se lee | `models/category.py`, `services/attachments.py:60` | E |
| 11 | Préstamos completos | 🟡 Tasa, día de pago e interés por pago; sin IVA, seguro, folio ni liga a Por pagar | `models/loan.py:9-51` | P |
| 12 | Excluir un proyecto de ingresos | ❌ Ningún reporte filtra por proyecto | `services/dimensions.py:107` | R |
| 13 | ¿A dónde va la diferencia del corte? | ✅ Respondida (§2); el sobrante cae en Ventas, se corrige en R2 | `cash_cuts/service.py:39-43` | R |
| 14 | Conciliación: traspasos y NetPay neto | 🟡 Liga traspasos existentes; no los crea; NetPay no se liga como liquidación | `bank_reconciliation/service.py:485` | C |
| 15 | Depreciación automática | 🟡 Corrida idempotente manual; no hay scheduler | `fixed_assets/router.py:124` | R |
| 16 | Avisos y notas de versión | ❌ Push a `main` = deploy; versión fija 0.1.0; 63 commits entre 20:00 y 01:00 desde el 20-nov | `.github/workflows/ci.yml`, `app/main.py:38` | N |

---

## 2. Respuestas que ya se pueden dar

**R3-01 · Mover la fecha de corte.**
- Hoy no se puede mover, porque Caja central ya tiene su apertura confirmada.
- Si se moviera, lo de noviembre **quedaría igual**: no se excluye ni se borra.
- El saldo de cada cuenta suma todos sus movimientos, sin importar la fecha. Por eso, si se captura el saldo real al 1-dic como apertura, **noviembre se contaría dos veces**.
- «Ajustar» corrige el saldo **a la fecha de corte**, no el de hoy, y no acepta negativos. Si para cuadrar hiciera falta una apertura negativa, falta capturar algo de noviembre (una venta o una entrega) o hay algo duplicado.
- Lo que construimos es **«Cuadrar con el saldo de hoy»** (lote A1): ustedes dan el saldo real de una fecha y el sistema calcula la apertura que corresponde, al 1-nov, sin doble conteo. Si el resultado sale negativo, muestra qué movimientos lo causan.
- Una pregunta para ustedes: ¿por qué quieren el 1-dic? ¿Noviembre está incompleto?

**R3-09 · Toronja.**
- Hoy aceptamos el reporte de ventas tal como sale de Toronja: un `.xls` que por dentro es HTML. El encabezado es la fila que empieza con FOLIO.
- Columnas obligatorias: FOLIO, GRAN TOTAL, VENDEDOR, FECHA y EFECTIVO.
- Columnas opcionales: TOTAL, TARJETA DEBITO, TARJETA CREDITO, TRANSFERENCIA, CREDITO, DESCUENTO, ADEUDO, CANCELADO y EDITADO.
- **No deben abrirlo ni guardarlo con Excel antes de subirlo**: al guardarlo como `.xlsx` deja de leerse.
- El **cierre de caja por sucursal no se acepta hoy**. Para decidir si lo aceptamos necesitamos el reporte de ventas y el cierre de caja **del mismo día**, para cuadrarlos. Si se cargaran los dos, las ventas se contarían dos veces, así que hay que decidir cuál manda.

**R3-13 · La diferencia de Cortar y entregar.**
- El faltante se registra como gasto en la categoría «Diferencias de caja», que va a la cuenta 5700 Otros gastos.
- El sobrante se registra como ingreso en esa misma categoría, pero en la cuenta 4100 Ventas.
- Las dos van en la caja y con la fecha del corte.
- Aparecen en el estado de resultados, la balanza, el diario, el flujo de efectivo y CONTPAQi, pero no en la serie de ventas de Inicio.
- El sobrante no debería inflar Ventas: lo movemos a una cuenta 4300 Otros ingresos (lote R2).

---

## 3. Lo que aprendimos el 3-dic

El 3-dic refechamos en producción 12 reversos de gastos y preparamos lo mismo para la póliza Dr-2026-12-0003 de JATCO. Lo hicimos con scripts que cambian en sitio la fecha y el folio de las pólizas ya asentadas, con respaldo, bitácora y comprobaciones.

Eso **choca con los invariantes 11 (folio inmutable) y 17 (deshacer es revertir, nunca editar)**: el folio original desaparece y queda un hueco en su serie (Dr-2026-12-0004 a 0015).

**Por qué pasó.** Cancelar un gasto fecha el reverso hoy, no en el mes del gasto (`expenses/service.py:218`, `income/service.py:245`, `payables/service.py:266`), y no existe una corrección con reverso para lo pagado.

**Decisiones:**
1. **No más correcciones de pólizas por script en sitio.** La póliza de JATCO **no se aplica con el script preparado**. Se corrige con G6 (reemisión) cuando esté, o antes con la misma lógica de reverso y reemisión.
2. **Se documentan los huecos.** Una nota en la bitácora de la empresa explica Dr-2026-12-0004 a 0015 y los folios movidos. G7 agrega un reporte de huecos de folio.
3. **Se ataca la causa.** Cancelar ofrece «reverso en la fecha original» cuando ese mes está abierto (G2/G3). Con eso no vuelve a hacer falta refechar.

---

## 4. Decisiones de diseño (brainstorming)

| Tema | Opciones evaluadas | Elegida | Por qué |
|---|---|---|---|
| Corregir fecha, monto o cuenta de lo pagado (R3-02) | A) Reverso + reemisión en una transacción. B) Editar en sitio con el mes abierto. C) Anular conservando folio (estilo CONTPAQi) | **A** | Reusa `reverse_for_edit` (`services/reversals.py:173`), ya probado en activos y préstamos. Partida doble, folios sin hueco y bitácora salen gratis. B rompe 11 y 17; C cambia la semántica del motor y de los exportes |
| IVA en lo pagado (R3-03) | A) Revertir y reemitir. B) Póliza Dr de reclasificación de IVA | **B** | El dinero no se mueve, así que el banco, la conciliación y CONTPAQi no ven ruido. A duplicaría el movimiento bancario en auxiliares |
| Corte (R3-01) | A) Global al 1-nov + «cuadrar con saldo real a una fecha». B) Mover el global al 1-dic. C) Corte por cuenta | **A** | B destruye noviembre real. C excluye movimientos del saldo (choca con el invariante 7) y matemáticamente equivale a A |
| Importación (R3-06/07/08) | A) Un importador por entidad. B) Registro de *kinds* con flujo común | **B** | Un flujo (subir → mapear → vista previa → confirmar) y cada kind llama al servicio de su entidad. Sin tabla universal |
| NetPay neto (R3-14) | A) El renglón del banco crea la liquidación (bruto = neto + comisión sugerida por `fee_rate`). B) Ligar varias ventas al banco más una línea de comisión | **A** | Reusa `create_settlement`. Las ventas siguen en el procesador, sin duplicarse. B rompe el modelo de dinero en tránsito |
| Préstamos ↔ Por pagar (R3-11) | A) Un `Payable` por cuota. B) Feed de solo lectura de cuotas próximas | **B** | A contaría la deuda dos veces (2100 y 2300) |
| Subcategorías (R3-10) | A) `parent_id` de un nivel. B) Árbol | **A** | Lo pedido es un nivel. El árbol complica filtros, reportes y CONTPAQi |
| Excluir proyecto (R3-12) | A) Marca fija en el proyecto. B) Filtro en cada consulta | **A + B** | La marca da el default y el filtro permite verlo completo. *Pregunta previa:* si «Depósitos de nómina» es dinero de paso, va como traspaso o pasivo, no como ingreso excluido |
| Depreciación automática (R3-15) | A) Cron del servidor que corre un job. B) Endpoint con credencial de servicio. C) Generador de recurrentes | **A** | No hay credencial de servicio. Los recurrentes generan borradores, que es otra semántica. La corrida ya es idempotente |
| Avisos (R3-16) | A) Solo ventana de despliegue. B) Ventana + «Novedades» en la app con nota obligatoria por PR | **B** | Lo que molestó fue la sorpresa, no solo la hora |

---

## 5. Olas y lotes en paralelo

Cada lote es un fork con worktree aislado y **territorio de archivos disjunto** dentro de su ola. Los archivos calientes tienen dueño por ola:

- `rules.py`: G en la ola 1, G y C en la ola 2 (funciones distintas), P en la ola 3.
- `expenses/service.py` e `income/service.py`: solo G.
- `OperationDetailModal.tsx`: solo G.

La sesión principal integra, corre la suite completa y despliega en la ventana (§9).

```
Ola 0 (ya, sin código) ─ respuestas §2 · pedir archivos · decisiones §7 · ventana de despliegue en vigor
Ola 1 ─ G-núcleo │ B │ A1 │ I-base │ N │ R1
Ola 2 ─ G-UI+IVA │ G4 │ I-kinds │ C │ R2+R3
Ola 3 ─ G6 │ NP │ D │ E1                (Lista 3 del 8-dic)
Ola 4 ─ 4a │ 4b* │ P* │ NP4* │ E2* │ I6*   (Lista 4 del 10-dic; * bloqueado por decisión o archivo)
```

### Ola 1 · Núcleo (6 forks en paralelo)

| Lote | Tareas | Tam. | Territorio | Cierra |
|---|---|---|---|---|
| **G-núcleo** · Correcciones con reverso | G1: `reverse_for_edit` para gasto, ingreso y por pagar (filtro `entries=` para revertir solo el devengo); guardián común (ambos meses abiertos, sin fecha futura, sin movimiento en un estado de cuenta cerrado; si está abierto, se desliga). G2: gasto pagado corrige fecha, monto, cuenta y concepto con motivo, y al cancelar se elige `reversal_date` (original o hoy). G3: lo mismo en ingresos (resuelve el cobro del 15-dic). G7: `journal_entry` en la bitácora y reporte de huecos de folio | L | `services/reversals.py`, `expenses/*`, `income/*`, `services/change_log.py`, tests | R3-02 (API) |
| **B** · Buscar y ver | `q` busca en notas y, si parece monto, por importe exacto (mover `_amount` de `search/router.py` a `services/listing.py`); notas en gris bajo el concepto en la fila | S | `services/listing.py`, `{expenses,income}/listing.py`, `search/router.py`, fila de `OperationsPage.tsx` | R3-05 |
| **A1** · Cuadrar con el saldo de hoy | Vista previa y aplicación: apertura = real(D) − neto de movimientos entre el corte y D, asentada al corte contra 3901; si sale negativo, explica qué movimientos lo causan; mejorar el mensaje cuando se rechaza mover el corte | M | `opening/*`, `financial_accounts/router.py` (endpoint nuevo), `OpeningPage.tsx` | R3-01 |
| **I-base** · Registro de kinds | F1: `imports/kinds/` con interfaz `fields/required/classify/confirm`; resolvedores de proveedor y proyecto por nombre, RFC y alias (si hay dos coincidencias, error por ambiguo); IVA, notas, proveedor y proyecto en ingresos y gastos; duplicados también contra lo vivo. F2: alias en proveedores y proyectos | M | `imports/*`, `services/imports/resolvers.py`, `models/{contact,project}.py`, `contacts/*`, `projects/*` | R3-06 |
| **N** · Novedades y versión | `novedades/AAAA-MM-DD.json` en lenguaje de empresario; `GET /api/releases`; insignia y modal la primera vez (`users.last_seen_release`); versión CalVer + `GIT_SHA` en el pie; job de CI que exige una nota si se toca `app/` o `frontend/src` (o la etiqueta `sin-novedad`); deploy por ventana o `workflow_dispatch` con aprobador, y hotfix con motivo | M | `app/domains/releases/*`, `novedades/`, `app/main.py`, `Dockerfile`, `ci.yml`, `AppFooter.tsx`, `features/whats-new/*`, `models/user.py` | R3-16 |
| **R1** · Depreciación sola | `app/jobs/monthly_depreciation.py`: todas las empresas, pone al día los meses pendientes, un error de mes cerrado no detiene a las demás; cron del servidor el día 1 con la fecha de la empresa; documentado en el repo privado `atlas-infra` (`apps/financials/instalacion-deploy.md`) | S | `app/jobs/*`, `deploy/ionos/README.md` | R3-15 |

### Ola 2 · Pantallas y extensiones (5 forks; empieza al integrar la ola 1)

| Lote | Tareas | Tam. | Territorio | Cierra |
|---|---|---|---|---|
| **G-UI+IVA** · Corregir completo | G5: fecha, monto y cuenta en Corregir con vista previa de las pólizas; el aviso de fecha futura lleva directo a corregir. G8: IVA 16 % y 8 % en Corregir y en lote (`TAX_OPTIONS`, tasa y tratamiento juntos) con `expense_vat_reclassification_entry` / `income_vat_reclassification_entry` (Dr, fecha de la operación). En v1 se bloquea si hay retenciones o CFDI timbrado | L | `OperationDetailModal.tsx`, `BulkCorrectionModal.tsx`, `OperationsPage.tsx` (aviso), `lib/taxes.ts`, `rules.py` (solo `*_vat_reclassification_entry`), `{expenses,income}/{service,schemas}.py` | R3-02 (UI), R3-03 |
| **G4** · Editar Por pagar | PATCH con monto (nunca menor a lo pagado; se recalcula IVA), fecha, proveedor y concepto; solo se reemite el devengo | M | `payables/*`, `features/debts/DebtDetailPanel.tsx` | R3-04 |
| **I-kinds** · Más archivos | F3: kinds de por pagar y préstamos (`build_payable` / `build_loan` sin commit; lo anterior al corte va contra apertura 3901, nunca a resultados). F4: cortes del día en lote (llama a `hand_over`) y pendientes con `?date=`. F5: importador con kinds de `GET /api/imports/kinds` y plantillas descargables | L | `imports/kinds/{payables,loans,cash_cuts}.py`, `payables/service.py` (solo `build_payable`), `loans/service.py` (solo `build_loan`), `cash_cuts/*`, `features/imports/*`, `CashPage.tsx` | R3-07, R3-08 |
| **C** · Conciliación que resuelve | Desde el renglón: crear traspaso (`create_transfer` + `match_line` en una transacción) o liquidación de NetPay (bruto = neto + comisión sugerida, confirmada por una persona); filtro «traspasos» en candidatos; `reset` revierte lo que el renglón creó; se documenta que la conciliación ya puede escribir al libro | M | `bank_reconciliation/*`, `models/bank_reconciliation.py`, `features/reconciliation/*` | R3-14 |
| **R2+R3** · Reportes | R2: cuenta 4300 Otros ingresos para el sobrante de caja. R3: `projects.exclude_from_revenue` y filtro `exclude_project_ids` en estado de resultados, Inicio y ventas (NOT EXISTS por origen, incluidos los reversos), con un renglón «Excluido: $X» para que cuadre con la balanza | M | `coa.py`, `cash_cuts/service.py:43`, `models/project.py`, `services/dimensions.py`, `reports/*`, `dashboard/*`, `analytics/series.py`, pantallas de reportes | R3-12, R3-13 |

### Ola 3 · Reestructurada con la «Lista 3» de La Fe (8-dic)

**Estado: en producción desde el 9-dic-2026 (PR #62).** La ola 1 y la ola 2 ya estaban en producción (2026.12.06, `c23c550`). El 8-dic La Fe mandó ocho puntos (L3-1 a L3-8). La ola 3 se reordena para atenderlos primero. Lo que sigue bloqueado pasa a la ola 4.

#### Lista 3 cotejada contra `main`

| # | Punto | Estado en `main` | Evidencia | Lote |
|---|---|---|---|---|
| L3-1 | Póliza JATCO Dr-2026-12-0003 al 30-nov | ❌ Es una **cuenta por cobrar** con devengo (1200 contra ventas). Corregir de la ola 2 solo cubre lo pagado o cobrado. El PATCH de por cobrar solo edita datos fiscales | `receivables/service.py:77,275`, `receivables/router.py:117` | **G6** |
| L3-2 | NetPay: liquidar sin crear depósito, ligar al estado de cuenta, comisión por procesador | 🟡 La liquidación siempre es un traspaso procesador → banco. Desde el renglón ya se crea (lote C). `fee_rate` se captura al dar de alta, pero no se edita en la pantalla | `financial_accounts/settlements.py:58`, `AccountsPage.tsx:90` | **NP** |
| L3-3 | NetPay ago-oct: dejar el procesador en $0 a la fecha de corte | ❌ $1,006,555.93 de ventas con tarjeta anteriores al corte siguen en 1110 aunque ese dinero ya está en la apertura de los bancos (doble conteo de activo) | `dashboard/today.py:98` | **NP** |
| L3-4 | El Disponible suma la cuenta puente «Diferencias de efectivo por identificar» (−$271,356.00) | ❌ El Disponible suma todo CASH/BANK/OTHER activo. No hay marca de cuenta de control | `models/financial_account.py:17`, `dashboard/service.py:77`, `today.py:133` | **D** |
| L3-5 | Subcategorías de gastos | ❌ Categorías planas | `models/category.py` | **E1** (se desbloquea: ver abajo) |
| L3-6 | Categoría de comisiones bancarias | ❌ La comisión de terminal cae en 5700 Otros gastos. No hay cuenta de comisiones | `settlements.py:28` | **NP** |
| L3-7 | Editar fecha, monto y cuenta de lo pagado sin cancelar | ✅ En producción desde el 6-dic: «Corregir» en el detalle de la operación (reverso y reemisión con vista previa). Faltan por cobrar y por pagar ya devengados | `income/service.py:539`, `OperationsPage.tsx:660` | Respuesta + **G6** |
| L3-7b | (sigue de L3-7) Que se encuentre | 🟡 La acción está dentro del detalle, no en la fila | `OperationsPage.tsx` | **D** (S) |
| L3-8 | ¿Qué rango toma «este mes»? | 🟡 Es el mes a la fecha (1 al 8-dic). Inicio lo compara contra los mismos días del mes anterior (1–8 nov), pero **Reportes lo comparaba contra los 8 días pegados (23–30 nov)**: las dos pantallas no coincidían. Ninguna mostraba el rango | `dashboard/period.py:76,97`, `ReportsPage.tsx` | **D** (S) |

#### Respuestas que ya se pueden dar (borrador para La Fe)

- **L3-7.** Desde el 6-dic, en un gasto o ingreso pagado: abrir la operación → «Corregir» → fecha, monto, cuenta, concepto o IVA. Antes de guardar muestra las pólizas que se generan. No hace falta cancelar. Lo que todavía no se puede corregir así son las **cuentas por cobrar** (el caso de JATCO), que entran en esta ola.
- **L3-8.** «Este mes» va del día 1 a hoy y se compara contra los mismos días del mes anterior (hoy: 1–8 dic contra 1–8 nov). En Reportes la comparación tomaba los 8 días previos (23–30 nov); ya lo corregimos para que coincida con Inicio, y las dos pantallas muestran los rangos exactos. Para ver el mes completo anterior usen «Mes pasado».
- **L3-1.** La póliza no se movió porque es una cuenta por cobrar y Corregir todavía no las cubre. Se mueve con G6. Si no puede esperar, la movemos nosotros con la misma lógica (reverso y póliza nueva con folio de noviembre), mostrando primero una prueba que no guarda nada.

#### Lotes de la ola 3 (4 forks en paralelo)

| Lote | Tareas | Tam. | Territorio | Cierra |
|---|---|---|---|---|
| **G6** · Refechar y corregir lo devengado | G6a: `correct_receivable` (fecha, monto, cliente, concepto, IVA) y lo mismo para lo cobrado parcial, con reverso de la póliza de devengo en su fecha original y reemisión con folio del mes destino (`correction_of_id`, `reverse_for_edit`). Mismo guardián que G-núcleo (meses abiertos, sin fecha futura, CFDI timbrado bloquea monto). G6b: `POST /api/journal-entries/{id}/redate` para dueño, administrador y contador: solo pólizas de devengo o manuales sin movimiento de dinero conciliado; mueve el documento ligado. G6c: «Corregir» en el detalle de la cuenta por cobrar y «Cambiar fecha» en el diario, con vista previa | L | `receivables/*`, `services/reversals.py`, `accounting/router.py` (solo `redate`), `features/receivables/*`, `features/accounting/JournalEntry*` | L3-1, L3-7 |
| **NP** · NetPay al corte y comisiones | NP1: «Cerrar procesador al corte»: vista previa del saldo del procesador a la fecha de corte (movimientos ≤ corte) y póliza Dr 3901 / Cr 1110 en la fecha de corte, una sola vez por procesador, solo dueño, administrador y contador, reversible con su espejo. NP2: comisión pactada editable por procesador (`fee_rate`, días y banco) en Cuentas. NP3: cuenta **5910 Comisiones bancarias** y categoría «Comisiones bancarias». La comisión de terminal pasa a ella desde hoy, sin tocar lo ya asentado. NP4 (si Liza confirma): liquidar contra un depósito ya capturado en el banco, de modo que el renglón del estado de cuenta liga ese movimiento existente en vez de crear otro | M | `financial_accounts/settlements.py`, `financial_accounts/{router,schemas}.py` (edición), `opening/*` (solo NP1), `coa.py` (5910), `rules.py` (solo `processor_cutoff_close_entry`), `services/categories.py`, `AccountsPage.tsx`, `features/opening/*` | L3-2, L3-3, L3-6 |
| **D** · Disponible y lo que se ve | D1: `financial_accounts.counts_as_available` (default true) con la etiqueta «Cuenta de control»; las de control salen del Disponible de Inicio, Hoy, la cartera y el asistente, y se muestran aparte con aviso si tienen saldo. D2: los rangos exactos a la vista («1–8 dic contra 1–8 nov») en Inicio y Reportes. D3: «Corregir» como acción visible en la fila de lo pagado o cobrado | S–M | `models/financial_account.py`, `dashboard/{service,today}.py`, `portfolio/service.py`, `assistant` (solo la herramienta de saldos), `AccountsPage.tsx` (casilla), `features/dashboard/*`, `ReportsPage.tsx` (etiqueta), fila de `OperationsPage.tsx` | L3-4, L3-8 |
| **E1** · Subcategorías | `categories.parent_id` de un nivel; la hija hereda la cuenta del padre salvo que se elija otra; el filtro y los reportes por el padre incluyen a las hijas; selector agrupado en captura, importación y Corregir; CONTPAQi exporta la cuenta. La lista la captura La Fe en la app | M | `models/category.py`, `categories/*`, `services/categories.py` (consulta de hijas), `reports/*` (agrupado), `features/categories/*`, selector de categoría | L3-5 |

**Por qué E1 se desbloquea:** lo que la bloqueaba era la lista de Dirección. La función no depende de esa lista: La Fe da de alta sus subcategorías (como «Laboratorios de referencia») y heredan la cuenta del padre. Si Jessica pide una subcuenta por subcategoría, se elige en la misma pantalla.

**Archivos calientes en esta ola:** `rules.py` solo NP (una función nueva). `services/reversals.py` solo G6. `AccountsPage.tsx`: NP edita la sección de procesador y D agrega una casilla; se integra primero NP. `OperationsPage.tsx` solo D (fila).

**Decisiones contables que esta ola toma por defecto** (se confirman con Jessica antes del merge, ver §7):
- NP1: el saldo del procesador anterior al corte se cancela contra 3901 (apertura), no contra ventas. Las ventas de ago-oct se quedan como están.
- NP3: comisión sin IVA desglosado hasta que Jessica diga lo contrario.
- D1: la cuenta de control sigue en la balanza y en el balance. Solo sale del Disponible.

#### Ajustes al integrar (9-dic)

- Sólo dueño, administrador o contador marcan una cuenta de control (decisión de Dirección resuelta).
- Una cuenta de control no aparece como caja por cortar ni por entregar en Cortes.
- Inicio suma las subcategorías en su categoría; Análisis abre una categoría en sus subcategorías.
- Corregir una cuenta por cobrar pone al día su borrador de CFDI de un concepto (conserva serie y folio). Con renglones capturados a mano no se toca y la validación previa no deja timbrar hasta que cuadre.
- Respaldo previo al despliegue en el servidor: `/srv/backups/atlas_financials_predeploy_ola3_20261209_181353.dump`.

#### Después del despliegue

- ✅ La Fe movió JATCO al 30-nov con «Corregir» el 9-dic (Dr-2026-11-0131).
- Antes de cerrar NetPay al corte: confirmar que la apertura capturada de NetPay es $0 y que Jessica acepta la contrapartida 3901.
- Marcar «Diferencias de efectivo por identificar» como cuenta de control.
- La comisión de terminal ya va a 5910 desde el despliegue; si Jessica pide IVA desglosado, se ajusta hacia adelante.
- Cron de depreciación instalado en el host el 11-dic (ola 1, R1).

### Ola 4 · «Lista 4» de La Fe (10-dic) y lo bloqueado

El 10-dic La Fe mandó doce pendientes «para el proveedor». Todos los pidió **Abraham (CFO)**; **Liza es la dueña**. Las dudas de esta lista se le hacen a Abraham. Cotejados contra `main` (`ec4f812`).

| # | Punto | Estado en `main` | Lote |
|---|---|---|---|
| L4-1 | Archivar u ocultar una cuenta con movimientos | 🟡 La API aceptaba `active=false` sin validar; no había botón | **4a** |
| L4-2 | Editar sucursal y contribuyente de un gasto guardado | ❌ Corregir no los incluía | **4a** |
| L4-3 | Repartir un gasto entre varias sucursales | ❌ Necesita renglones de gasto | **E2** |
| L4-4 | Folio/UUID y XML de la factura dentro del gasto | ❌ El XML se adjunta pero no se lee | **E2** |
| L4-5 | Asientos contra patrimonio | 🟡 Las pólizas manuales ya aceptan 3100, 3200 y 3901 contra cuentas de detalle; no contra bancos ni cajas (los controla Movimientos) | **4b** (falta ejemplo) |
| L4-6 | Importar Por pagar, préstamos y gastos pendientes | 🟡 Por pagar y préstamos ya se importan (ola 2). Los gastos se importaban siempre como pagados | **4a** |
| L4-7 | Préstamos con amortización, interés, IVA y seguro | ❌ | **P** |
| L4-8 | Cierre que bloquee de verdad; solo Abraham y Liza reabren | 🟡 El motor ya impide asentar en un mes cerrado. Reabrían dueño, administrador y contador | **4a** |
| L4-9 | Separar ventas de débito y crédito | 🟡 Toronja trae las dos columnas y al importar se suman en una | **4b** |
| L4-10 | Corte por sucursal comparable con Toronja; resultados por sucursal | 🟡 El estado de resultados ya se filtra por sucursal. Falta comparar el corte contra Toronja | **I6** |
| L4-11 | «Registrar liquidación» sin crear el depósito | ❌ | **NP4** |
| L4-12 | Aviso antes de mantenimientos; excluir ingresos de reportes | 🟡 «Novedades» avisa después de desplegar. Excluir ya existe por proyecto, no por ingreso | **4a** (aviso) · **4b** (por ingreso) |

#### Lotes

| Lote | Tareas | Tam. | Estado |
|---|---|---|---|
| **4a** · Sin bloqueo | L4-1 archivar con saldo $0 y reactivar · L4-2 sucursal y contribuyente en Corregir (reverso y reemisión si está pagado) · L4-6 columna «Estado» y «Importar como pendientes» · L4-8 marca «puede reabrir periodos» por miembro y bloqueos de mes cerrado fuera del motor · L4-12 avisos previos (`avisos/*.json`, banda en la app) | S–M | ✅ Integrada el 10-dic (PR de la ola 4a) |
| **4b** · Respondida por Abraham el 10-dic | L4-5 regularizar una cuenta de control contra patrimonio · L4-9 débito y crédito identificados por sucursal · L4-12 excluir un ingreso suelto | S–M | ✅ Integrada el 10-dic |
| **P** · Préstamos completos | Folio del contrato, acreedor, IVA de intereses (1190), seguro, número de cuota, tabla con `payment_day`, cuotas próximas en Por pagar (solo lectura), revertir un pago y cancelar con póliza espejo | L | Jessica: IVA sobre interés y seguro |
| **NP4** · Liquidar contra depósito existente | El renglón del estado de cuenta liga el depósito ya capturado en vez de crear otro | M | Liza: ¿los depósitos de NetPay de nov-dic ya se capturaron? |
| **E2** · Renglones y XML recibido | `expense_lines` con sucursal por renglón (L4-3), lectura del CFDI recibido: UUID, RFC, conceptos, IVA (L4-4), póliza con varias bases | L | ✅ Ola 4d: conviven factura completa y renglones, sin esperar la decisión |
| **I6** · Cierre de caja de Toronja | Kind propio y comparación del corte por sucursal (L4-10) | M | Archivo real del mismo día que el de ventas |

#### Respuestas de Abraham (10-dic) que destraban la 4b

- **L4-5.** No es aportación ni retiro: es regularizar la apertura. Una diferencia de caja que quedó en una cuenta de control, cuando Jessica determine que corresponde a la apertura, se lleva contra la cuenta de patrimonio que ella indique, con una póliza en un mes abierto, sin simular depósito ni retiro, sin tocar meses cerrados y en la bitácora. → «Regularizar contra patrimonio» en la cuenta.
- **L4-9.** Un solo procesador (NetPay). Débito y crédito se identifican y reportan por separado por sucursal, desde la captura o el archivo de Toronja; el saldo de NetPay y la conciliación del depósito con su comisión no cambian; las liquidaciones no se separan por tarjeta. Los cobros por liga son otra forma de cobro, no una división de tarjeta. → forma de cobro en el ingreso y reporte «Ventas por unidad y forma de cobro».
- **L4-12.** El proyecto sirve para lo recurrente («Depósitos de nómina»). Además, excluir un ingreso puntual de ventas e ingresos operativos, reversible, sin borrar el movimiento ni cambiar saldos o contabilidad, y sin afectar ventas reales ni cuentas por cobrar (JATCO). → marca «Excluido de ventas» en el ingreso.

#### Respuestas de Abraham del 11-dic (NetPay y contabilidad) y ola 4c

**NetPay.**
- **Saldo previo al corte (L3-3): autorizado.** Los $1,006,555.93 de ago-oct ya están en las aperturas de Santander y Bancomer. Se cancelan contra 3901 y las ventas de ago-oct se quedan. Corte: 1-nov. Los $27,513.03 de noviembre los separa La Fe después; diciembre no se toca. Verificado en producción el 10-dic: la vista previa del cierre da exactamente $1,006,555.93 (saldo $1,151,675.86 menos $145,119.93 desde el corte) y el neto de noviembre $27,513.03; noviembre abierto, sin cierre previo.
- **Apertura de NetPay:** $0.00 (provisional).
- **Depósitos:** noviembre tiene 34 traspasos NetPay → banco por $283,774.23. En diciembre no hay traspasos ni liquidaciones desde NetPay. Falta cruzar el reporte de NetPay con los estados de cuenta de diciembre para no volver a cargar lo que ya esté en Atlas → se necesitan esos archivos (NP4 depende del cruce).
- **Ventas con tarjeta:** al bruto desde Toronja en NetPay. Transferencias de clientes a la cuenta bancaria de su sucursal.
- **IVA de la comisión:** editable por comisión según su comprobante (las seis de ago-oct ya tienen IVA 16 % separado) → **NP3b**.

**Contabilidad.**
- **Diferencias de efectivo por identificar:** surgió al cuadrar aperturas de cajas nov-dic (entraron $353,116, salieron $624,472). Ese efectivo no existe. **No regularizar todavía**: falta que Jessica diga cuenta de patrimonio y fecha; no asumir 3901.
- **Préstamos:** separar capital, interés, IVA y seguro **sin suponer un tratamiento único** → lote **P** con tratamiento configurable por préstamo.
- **Subcategorías:** se quedan con la cuenta del padre; subcuenta sólo si Jessica la pide. ✅ Resuelta.
- **IVA de un mes declarado:** mostrar el cambio, dejar rastro, no sustituir el original y no cambiar en silencio → confirmación explícita al tocar impuestos de un mes anterior.
- **Retenciones:** ver base, tasa y retención anterior y nueva antes de guardar; nunca recalcular en automático sin revisión.

| Lote 4c | Qué | Estado |
|---|---|---|
| **NP3b** | IVA de la comisión por liquidación (sin desglose, 16 %, 8 %), default por procesador (`fee_tax_rate`), corrección por reclasificación 5910↔1190 sin mover saldos | ✅ 11-dic |
| **P** | Préstamos con modos configurables (IVA del interés, seguro gasto o anticipado), folio, acreedor, cuota, tabla con `payment_day`, revertir pago, cancelar con espejo, cuotas próximas en Por pagar (solo lectura). Cuentas nuevas 1350 Pagos anticipados y 5920 Seguros (SAT por confirmar con Jessica) | ✅ 11-dic |
| **R4** | Corregir: comparación de impuestos antes/después, sin recálculo silencioso de retenciones, confirmación al tocar impuestos de un mes anterior | ✅ 11-dic |
| **NP1 en producción** | «Cerrar al corte» de NetPay: Dr-2026-11-0132 del 1-nov, Cargo 3901 / Abono 1110 por $1,006,555.93. NetPay queda en $145,119.93 (nov-dic) | ✅ Ejecutado el 10-dic con la función del producto, a nombre de la cuenta dueña, con respaldo `/srv/backups/atlas_financials_pre_netpay_corte_20261210_201126.dump` |
| **Reabrir periodos** | Abraham y Liza marcados; Jessica y la cuenta dueña ya no reabren | ✅ 10-dic, en el historial |
| **JATCO** | La Fe lo corrigió el 9-dic: reverso Dr-2026-12-0084, reemisión Dr-2026-11-0131 del 30-nov | ✅ |
| **NP4** | Liquidar contra el movimiento que ya está en el banco: si es traspaso desde NetPay sólo se asienta la comisión; si es una venta capturada en el banco (contada dos veces) se cancela con reverso y queda el traspaso. Cruce de solo lectura de entradas del banco (`/settlement-candidates`) para trabajar diciembre | ✅ Ola 4d (11-dic) |
| **E2** | Puntos 3 y 4: gasto repartido en renglones (categoría, unidad, proyecto por renglón; póliza por unidad) conviviendo con el gasto de factura completa; XML del CFDI recibido (UUID, RFC, folio, conceptos, IVA, retenciones), «Cargar XML», UUID duplicado → 409 | ✅ Ola 4d (11-dic) |

#### Decisiones por defecto de la 4a (se confirman con Abraham)

- **L4-1:** solo se archiva una cuenta con saldo $0. Los movimientos y los reportes no cambian; se reactiva cuando sea.
- **L4-8:** la marca la da el dueño o quien ya la tenga. En La Fe se marca a Abraham y Liza. Una empresa sin nadie marcado sigue como antes (cualquier rol contable reabre). Quitar la marca al último la regresa a esa regla.
- **L4-8:** el mes cerrado ahora también bloquea editar proveedor, concepto, referencia y notas de por pagar; cliente, concepto y notas de por cobrar; y abrir o contar un corte. El vencimiento de por pagar y por cobrar sigue editable.
- **L4-8, sin cambiar (a confirmar con Abraham):** cancelar un pendiente de un mes cerrado; datos CFDI de una por cobrar; confirmar la recepción de un corte; borradores de recurrentes.
- **L4-2:** en pantalla se llama «Unidad», como en el resto de la app. Vale también para ingresos. Con CFDI timbrado vigente no cambia el contribuyente (hay que cancelar el CFDI).
- **L4-6:** el efectivo siempre se importa pagado. Lo que se importa sin estado sigue entrando como pagado.

#### Decisiones por defecto de la 4b

- **L4-5:** el sentido lo dicta llevar la cuenta de dinero hacia $0; Jessica elige la cuenta de patrimonio. Caso La Fe: −$271,356.00 contra 3901 → Cargo 1100 / Abono 3901 por $271,356.00. Fecha en mes abierto, no antes del corte; motivo obligatorio; se deshace una vez con póliza espejo. No reescribe la apertura: noviembre no cambia. Disponible para cualquier cuenta de efectivo, banco u otra, sólo roles contables.
- **L4-9:** la forma de cobro vive en el movimiento (`payment_method`: TARJETA_DEBITO, TARJETA_CREDITO, PASARELA para liga). Lo importado de Toronja antes del 10-dic queda como «Tarjeta sin distinguir». Corregir conserva la forma.
- **L4-12:** sólo ingresos (no por cobrar ni sus cobros). No lo bloquea el mes cerrado porque no toca el libro. Se aplica donde ya se aplicaba la exclusión por proyecto: estado de resultados, Inicio, Análisis, venta por unidad y ventas por forma de cobro. Balanza, diario, balance y CONTPAQi no cambian.

#### Después del despliegue de la 4a

- Cuando Jessica confirme la cuenta, regularizar «Diferencias de efectivo por identificar» con «Regularizar contra patrimonio» (4b).
- Liza (dueña; en el sistema hoy es administradora) o la cuenta «Laboratorios La Fe» (rol dueño) marca a Abraham y a Liza en Configuración → Equipo → «Reabre periodos». Mientras nadie esté marcado, Jessica también puede reabrir.

### Calendario indicativo

| Semana | Ola | Entrega visible para La Fe |
|---|---|---|
| 1–6 dic | 1 y 2 | ✅ En producción (2026.12.06) |
| 9 dic ✅ | 3 | Corregir cuentas por cobrar y refechar pólizas (JATCO); procesador en $0 al corte; comisión editable y «Comisiones bancarias»; Disponible sin cuentas de control; subcategorías |
| 10–11 dic | 4a | Archivar cuentas; sucursal y contribuyente en Corregir; importar gastos pendientes; solo Abraham y Liza reabren periodos; avisos de mantenimiento |
| 4–15 ene | 4b y bloqueados | Préstamos completos; liquidar contra depósito existente; renglones y XML (según decisiones) |

Del 21-dic al 1-ene no se despliegan funciones nuevas, porque es el cierre de año: solo hotfix con motivo.

---

## 6. Migraciones (un solo head)

El head actual es `20261214_03` (ola 2 en producción). Se reserva el orden para que los forks no compitan. Si un lote se adelanta, al integrar se ajusta su `down_revision` y nunca se renumera lo ya desplegado.

| Revisión | Lote | Qué |
|---|---|---|
| `20261207_01` | G-núcleo | `journal_entries.correction_of_id` (FK a sí misma, nullable, indexada) |
| `20261207_02` | I-base | `vendors.aliases`, `projects.aliases` (JSON, default `[]`); `payables.reference` + índice (org, proveedor, referencia) |
| `20261207_03` | N | `users.last_seen_release` |
| `20261214_01` | C | `bank_statement_lines.resolution` (MATCH/TRANSFER/SETTLEMENT), `source_type`, `source_id` |
| `20261214_02` | R2+R3 | `projects.exclude_from_revenue` |
| `20261214_03` | R2+R3 | Cuenta 4300 por empresa; «Diferencias de caja» (ingreso) pasa a 4300 hacia adelante |
| `20261215_01` | D | `financial_accounts.counts_as_available` (default true) |
| `20261215_02` | NP | Cuenta 5910 Comisiones bancarias por empresa; `processor_cutoff_closes` (procesador, fecha, monto, póliza) |
| `20261215_03` | E1 | `categories.parent_id` |
| `20261216_01` | 4a | `organization_members.can_reopen_periods` |
| `20261217_01` | 4b | `incomes.exclude_from_revenue`, `exclude_reason` |
| `20261218_01` | NP3b | `financial_accounts.fee_tax_rate` |
| `20261219_01` | E2 | CFDI recibido en `expenses` (UUID con índice único parcial en PostgreSQL) y `expense_lines` |
| `20261219_02` | NP4 | Liga de la liquidación con el movimiento bancario existente |
| `20261218_02` | P | Préstamos completos (modos de IVA y seguro, cuotas, devengos); cuentas 1350 y 5920 |
| ~~`20270105_01`~~ | P | Columnas de préstamo y de pago (dinero con default 0) |
| `20270112_01` | E2 | `expense_lines`; UUID y RFC del emisor en el gasto |

---

## 7. Bloqueos y preguntas

_Reestructurado el 10-dic. Liza es la dueña y Abraham el CFO; las listas 3 y 4 las pidió Abraham: lo de producto va con él; lo contable con Jessica; los datos y archivos con Liza. Cada pregunta dice qué lote destraba._

### Abraham (CFO, pidió las listas)

| Pregunta | Destraba | Mientras tanto |
|---|---|---|
| **L4-12** ¿Quién recibe los avisos de mantenimiento además de verlos en la app, y por qué medio? ¿Confirman la ventana martes y jueves de 7:00 a 8:00? | 4a (aviso) | Banda en la app |
| **L4-1** ¿Archivar solo con saldo $0, o también con saldo y un aviso? | 4a | Solo con $0 |
| **L4-8** ¿Qué lograron mover con un mes cerrado? Con el caso concreto confirmamos que quedó cubierto | 4a | Auditamos los caminos de escritura |
| **L4-3/L4-4** ¿La categoría y la sucursal van por renglón de la factura o por factura completa? | E2 | — |
| ¿Quién puede corregir monto y fecha de lo pagado: cualquier capturista o solo dueño, administrador y contador? | — | Hoy: roles de escritura con motivo obligatorio |
| ¿Un ingreso con CFDI timbrado puede cambiar de monto? Propuesta: no; se cancela el CFDI | — | No se permite |

### Jessica (contabilidad)

| Pregunta | Destraba | Mientras tanto |
|---|---|---|
| **L3-3** ¿Cancelamos el saldo de NetPay anterior al corte contra 3901 y dejamos las ventas de ago-oct como están? | Cerrar NetPay al corte en producción | Desplegado; no se ha ejecutado |
| **L3-6** ¿La comisión de NetPay trae IVA desglosado? | Ajuste de NP3 hacia adelante | Ya va a 5910 sin IVA desde el 9-dic |
| **L3-4** ¿Qué originó «Diferencias de efectivo por identificar» (−$271,356.00) y contra qué se depura? | Depuración | Fuera del Disponible como cuenta de control |
| IVA de intereses: ¿sobre el interés nominal o el real? El seguro: ¿gasto del mes o pago anticipado? | P | — |
| Subcategorías: ¿subcuenta propia (5300-01) o la cuenta del padre? | — | Heredan la del padre; se puede elegir otra |
| ¿Acepta tres pólizas (original, espejo y reemisión) como forma de corregir? | — | Así funciona Corregir |
| Corregir la tasa de IVA en un mes ya declarado: ¿se permite o va con complementaria? | — | Se permite con el mes abierto |
| Si cambia la base de un gasto con retenciones, ¿cómo se recalculan? | — | — |

### Liza (datos y archivos)

| Pregunta | Destraba |
|---|---|
| **L3-2** ¿Los depósitos de NetPay de nov-dic ya se capturaron en el banco, o solo están en el estado de cuenta? | NP4 |
| ¿La apertura capturada de NetPay es $0? | Cerrar NetPay al corte |
| ¿Las cuentas por pagar y los préstamos a importar ya existían antes del corte o son nuevos? | Importación |
| ¿Las ventas con tarjeta se capturan en NetPay o directo en el banco? | NP4 |
| «Depósitos de nómina»: ¿ingreso real o dinero de paso? | L4-12 |

**Resueltas:** quién marca una cuenta de control (dueño, administrador o contador, 9-dic); la lista de subcategorías (La Fe las da de alta); quién reabre periodos (Abraham y Liza, 10-dic); L4-5, L4-9 y L4-12 (Abraham, 10-dic: ver Ola 4); por qué el corte al 1-dic (se atendió con «Cuadrar con el saldo de hoy»).

### Archivos que necesitamos
Que los manden tal como salen del sistema, sin abrirlos ni volver a guardarlos:
1. Gastos con IVA, proveedor y proyecto (1 a 2 semanas).
2. Cuentas por pagar.
3. Préstamos con su tabla del banco (P).
4. Cortes de un día.
5. El reporte de ventas de Toronja y el cierre de caja por sucursal del mismo día (I6, L4-10).
6. La lista de proveedores y proyectos con las abreviaturas que usan.
7. Un estado de cuenta real con depósitos de NetPay (NP4).

---

## 8. Errores encontrados en la revisión

| Error | Dónde | Lote |
|---|---|---|
| Cancelar fecha el reverso hoy, no en el mes de la operación (origen de los refechados del 3-dic) | `expenses/service.py:218`, `income/service.py:245`, `payables/service.py:266,295` | G-núcleo |
| La tabla de amortización ignora `payment_day` y usa el día de inicio | `loans/service.py:~74` | P (o hotfix S en la ola 1) |
| `cancel_loan` cancela sin póliza espejo (invariante 17); no se puede revertir un pago de préstamo | `loans/service.py:350` | P |
| `create_payable` y `create_loan` hacen commit dentro del servicio, lo que rompe el «todo o nada» de importar | `payables/service.py:113`, `loans/service.py:122` | I-kinds |
| Duplicados de importación solo contra otras importaciones, no contra lo vivo | `imports/service.py:150` | I-base |
| El sobrante de caja infla Ventas | `cash_cuts/service.py:43` | R2 |
| `cash_flow` suma `opening_balance` sin fecha: los periodos anteriores al corte salen mal | `reports/service.py:164-173` | R2+R3 |
| `reversal_of` no valida fecha futura | `rules.py:376` | G-núcleo |

---

## 9. Forma de trabajo y entrega

- **Ventana de despliegue desde ya.** Mientras llega el lote N, `main` solo recibe merges en la ventana acordada. Un hotfix fuera de ella lleva motivo y aviso a Liza.
- **Cada lote** sigue el ciclo: spec corta en `docs/superpowers/specs/` → fork con worktree → pruebas (tenant, partida doble, saldos, reportes contra el ledger, mes cerrado) → la sesión principal re-verifica `pytest`, `ruff`, `typecheck` y `build` → nota en `novedades/` → merge en la ventana.
- **Criterio de terminado común (además del de la ronda 2):** La Fe lo prueba en producción con un caso suyo. Los ejemplos: el gasto de $15,000 del 2-dic, el cobro del 15-dic y la póliza de JATCO.
- **Correcciones a datos de producción:** solo con la función del producto (G2, G3, G6) o, si urge antes, con un script que **revierta y reemita**, nunca que edite. Siempre con respaldo y bitácora.
