# LaFe — Ronda 3: plan de trabajo

_Fuente: «Lista 2: áreas de oportunidad» de La Fe (16 puntos, 3-dic-2026) con tres capturas (gasto pagado que quieren cambiar de fecha y monto, aviso de ingreso cobrado con fecha futura, modal Corregir sin fecha). Cotejado el 4-dic-2026 contra `main` (`b79998d`) por cinco revisiones de diseño en paralelo (correcciones, IVA y captura, apertura y reportes, importación y caja, conciliación y préstamos) más lo aprendido en las correcciones manuales en producción del 3-dic. Sigue a [`BACKLOG_RONDA2.md`](BACKLOG_RONDA2.md), cuyos lotes A–F están en producción._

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
Ola 3 ─ G6 │ P │ E1 │ E2* │ I6*            (* bloqueado por decisión o archivo)
```

### Ola 1 · Núcleo (6 forks en paralelo)

| Lote | Tareas | Tam. | Territorio | Cierra |
|---|---|---|---|---|
| **G-núcleo** · Correcciones con reverso | G1: `reverse_for_edit` para gasto, ingreso y por pagar (filtro `entries=` para revertir solo el devengo); guardián común (ambos meses abiertos, sin fecha futura, sin movimiento en un estado de cuenta cerrado; si está abierto, se desliga). G2: gasto pagado corrige fecha, monto, cuenta y concepto con motivo, y al cancelar se elige `reversal_date` (original o hoy). G3: lo mismo en ingresos (resuelve el cobro del 15-dic). G7: `journal_entry` en la bitácora y reporte de huecos de folio | L | `services/reversals.py`, `expenses/*`, `income/*`, `services/change_log.py`, tests | R3-02 (API) |
| **B** · Buscar y ver | `q` busca en notas y, si parece monto, por importe exacto (mover `_amount` de `search/router.py` a `services/listing.py`); notas en gris bajo el concepto en la fila | S | `services/listing.py`, `{expenses,income}/listing.py`, `search/router.py`, fila de `OperationsPage.tsx` | R3-05 |
| **A1** · Cuadrar con el saldo de hoy | Vista previa y aplicación: apertura = real(D) − neto de movimientos entre el corte y D, asentada al corte contra 3901; si sale negativo, explica qué movimientos lo causan; mejorar el mensaje cuando se rechaza mover el corte | M | `opening/*`, `financial_accounts/router.py` (endpoint nuevo), `OpeningPage.tsx` | R3-01 |
| **I-base** · Registro de kinds | F1: `imports/kinds/` con interfaz `fields/required/classify/confirm`; resolvedores de proveedor y proyecto por nombre, RFC y alias (si hay dos coincidencias, error por ambiguo); IVA, notas, proveedor y proyecto en ingresos y gastos; duplicados también contra lo vivo. F2: alias en proveedores y proyectos | M | `imports/*`, `services/imports/resolvers.py`, `models/{contact,project}.py`, `contacts/*`, `projects/*` | R3-06 |
| **N** · Novedades y versión | `novedades/AAAA-MM-DD.json` en lenguaje de empresario; `GET /api/releases`; insignia y modal la primera vez (`users.last_seen_release`); versión CalVer + `GIT_SHA` en el pie; job de CI que exige una nota si se toca `app/` o `frontend/src` (o la etiqueta `sin-novedad`); deploy por ventana o `workflow_dispatch` con aprobador, y hotfix con motivo | M | `app/domains/releases/*`, `novedades/`, `app/main.py`, `Dockerfile`, `ci.yml`, `AppFooter.tsx`, `features/whats-new/*`, `models/user.py` | R3-16 |
| **R1** · Depreciación sola | `app/jobs/monthly_depreciation.py`: todas las empresas, pone al día los meses pendientes, un error de mes cerrado no detiene a las demás; cron del servidor el día 1 con la fecha de la empresa; documentado en `deploy/ionos/` | S | `app/jobs/*`, `deploy/ionos/README.md` | R3-15 |

### Ola 2 · Pantallas y extensiones (5 forks; empieza al integrar la ola 1)

| Lote | Tareas | Tam. | Territorio | Cierra |
|---|---|---|---|---|
| **G-UI+IVA** · Corregir completo | G5: fecha, monto y cuenta en Corregir con vista previa de las pólizas; el aviso de fecha futura lleva directo a corregir. G8: IVA 16 % y 8 % en Corregir y en lote (`TAX_OPTIONS`, tasa y tratamiento juntos) con `expense_vat_reclassification_entry` / `income_vat_reclassification_entry` (Dr, fecha de la operación). En v1 se bloquea si hay retenciones o CFDI timbrado | L | `OperationDetailModal.tsx`, `BulkCorrectionModal.tsx`, `OperationsPage.tsx` (aviso), `lib/taxes.ts`, `rules.py` (solo `*_vat_reclassification_entry`), `{expenses,income}/{service,schemas}.py` | R3-02 (UI), R3-03 |
| **G4** · Editar Por pagar | PATCH con monto (nunca menor a lo pagado; se recalcula IVA), fecha, proveedor y concepto; solo se reemite el devengo | M | `payables/*`, `features/debts/DebtDetailPanel.tsx` | R3-04 |
| **I-kinds** · Más archivos | F3: kinds de por pagar y préstamos (`build_payable` / `build_loan` sin commit; lo anterior al corte va contra apertura 3901, nunca a resultados). F4: cortes del día en lote (llama a `hand_over`) y pendientes con `?date=`. F5: importador con kinds de `GET /api/imports/kinds` y plantillas descargables | L | `imports/kinds/{payables,loans,cash_cuts}.py`, `payables/service.py` (solo `build_payable`), `loans/service.py` (solo `build_loan`), `cash_cuts/*`, `features/imports/*`, `CashPage.tsx` | R3-07, R3-08 |
| **C** · Conciliación que resuelve | Desde el renglón: crear traspaso (`create_transfer` + `match_line` en una transacción) o liquidación de NetPay (bruto = neto + comisión sugerida, confirmada por una persona); filtro «traspasos» en candidatos; `reset` revierte lo que el renglón creó; se documenta que la conciliación ya puede escribir al libro | M | `bank_reconciliation/*`, `models/bank_reconciliation.py`, `features/reconciliation/*` | R3-14 |
| **R2+R3** · Reportes | R2: cuenta 4300 Otros ingresos para el sobrante de caja. R3: `projects.exclude_from_revenue` y filtro `exclude_project_ids` en estado de resultados, Inicio y ventas (NOT EXISTS por origen, incluidos los reversos), con un renglón «Excluido: $X» para que cuadre con la balanza | M | `coa.py`, `cash_cuts/service.py:43`, `models/project.py`, `services/dimensions.py`, `reports/*`, `dashboard/*`, `analytics/series.py`, pantallas de reportes | R3-12, R3-13 |

### Ola 3 · Contabilidad avanzada y lo bloqueado

| Lote | Tareas | Tam. | Bloqueo |
|---|---|---|---|
| **G6** · Refechar póliza | `POST /journal-entries/{id}/redate` para dueño, administrador y contador: reverso con la fecha original + reemisión con folio del mes destino (`reissue_of`, `journal_entries.correction_of_id`); mueve el movimiento ligado. Sustituye a los scripts | L | — (JATCO espera esto o su equivalente) |
| **P** · Préstamos completos | Folio del contrato, acreedor, IVA de intereses (1190), seguro, número de cuota, tabla con `payment_day`, cuotas próximas en Por pagar (solo lectura), revertir un pago y cancelar con póliza espejo | L | Jessica: IVA sobre interés y seguro (decisión 4) |
| **E1** · Subcategorías | `categories.parent_id` de un nivel; hereda la cuenta del padre o elige otra; el filtro por el padre incluye a sus hijas | M | Dirección: lista de subcategorías (decisión 11) |
| **E2** · Renglones y XML recibido | `expense_lines`, lectura del CFDI recibido (UUID, RFC, conceptos, IVA), póliza con varias bases | L | Decisión 11 (renglón o factura). Va después de G-UI+IVA |
| **I6** · Cierre de caja de Toronja | Kind propio | M | Archivo real del mismo día que el de ventas, y saber cuál manda |

### Calendario indicativo

| Semana | Ola | Entrega visible para La Fe |
|---|---|---|
| 7–11 dic | 0 y 1 | Búsqueda por monto y en notas; «Cuadrar con el saldo de hoy»; Novedades; corregir fecha, monto y cuenta por API (con pantalla mínima si alcanza) |
| 14–18 dic | 2 | Corregir completo con IVA 16/8; editar Por pagar; importar por pagar, préstamos y cortes; conciliación con traspasos y NetPay |
| 4–15 ene | 3 | Refechar póliza; préstamos completos; subcategorías (si hay decisión) |

Del 21-dic al 1-ene no se despliegan funciones nuevas, porque es el cierre de año: solo hotfix con motivo.

---

## 6. Migraciones (un solo head)

El head actual es `20261130_03`. Se reserva el orden para que los forks no compitan. Si un lote se adelanta, al integrar se ajusta su `down_revision` y nunca se renumera lo ya desplegado.

| Revisión | Lote | Qué |
|---|---|---|
| `20261207_01` | G-núcleo | `journal_entries.correction_of_id` (FK a sí misma, nullable, indexada) |
| `20261207_02` | I-base | `vendors.aliases`, `projects.aliases` (JSON, default `[]`); `payables.reference` + índice (org, proveedor, referencia) |
| `20261207_03` | N | `users.last_seen_release` |
| `20261214_01` | C | `bank_statement_lines.resolution` (MATCH/TRANSFER/SETTLEMENT), `source_type`, `source_id` |
| `20261214_02` | R2+R3 | `projects.exclude_from_revenue` |
| `20261214_03` | R2+R3 | Cuenta 4300 por empresa; «Diferencias de caja» (ingreso) pasa a 4300 hacia adelante |
| `20270105_01` | P | Columnas de préstamo y de pago (dinero con default 0) |
| `20270105_02` | E1 | `categories.parent_id` |
| `20270112_01` | E2 | `expense_lines`; UUID y RFC del emisor en el gasto |

---

## 7. Bloqueos y preguntas

### Jessica (contabilidad)
- ¿Acepta tres pólizas (original, espejo y reemisión) como forma de corregir? ¿O prefiere anular conservando el folio?
- Corregir la tasa de IVA en un mes ya declarado: ¿se permite o se resuelve con complementaria?
- Si cambia la base de un gasto con retenciones, ¿cómo se recalculan las retenciones?
- Comisión de NetPay: ¿con IVA desglosado? ¿Abrimos una cuenta 5910 Comisiones bancarias?
- IVA de intereses: ¿sobre el interés nominal o el real? El seguro del préstamo: ¿gasto del mes o pago anticipado?
- Subcategorías: ¿llevan subcuenta propia (5300-01) o la cuenta del padre?

### Liza
- ¿Por qué quieren el corte al 1-dic? ¿Qué caja da negativo y por cuánto? (R3-01)
- Un ejemplo del concepto cortado a 30 caracteres y de dónde vino. (R3-05)
- ¿Las cuentas por pagar y los préstamos a importar ya existían antes del corte o son nuevos?
- ¿Las ventas con tarjeta se capturan en NetPay o directo en el banco?
- «Depósitos de nómina»: ¿es ingreso real o dinero de paso?

### Dirección (Liza y Abraham)
- ¿Quién puede corregir monto y fecha de lo pagado: cualquier capturista o solo dueño, administrador y contador? (decisión 2)
- ¿Un ingreso con CFDI timbrado puede cambiar de monto? Nuestra propuesta: no; se cancela el CFDI.
- La ventana de despliegue. Propuesta: martes y jueves de 7:00 a 8:00. ¿Quién recibe los avisos y por qué medio?
- Subcategorías que quieren y si la categoría va por renglón o por factura. (decisión 11)

### Archivos que necesitamos
Que los manden tal como salen del sistema, sin abrirlos ni volver a guardarlos:
1. Gastos con IVA, proveedor y proyecto (1 a 2 semanas).
2. Cuentas por pagar.
3. Préstamos con su tabla del banco.
4. Cortes de un día.
5. El reporte de ventas de Toronja y el cierre de caja por sucursal del mismo día.
6. La lista de proveedores y proyectos con las abreviaturas que usan.
7. Un estado de cuenta real con depósitos de NetPay.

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
