# Ola 3 · Lote D — Disponible y lo que se ve

_Ronda 3, Lista 3 de La Fe (8-dic-2026): puntos L3-4, L3-7 y L3-8. Plan: `docs/lafe/BACKLOG_RONDA3.md`, ola 3._

## Problema

1. **L3-4.** La cuenta puente «Diferencias de efectivo por identificar» (−$271,356.00) es tipo efectivo y suma al
   Disponible, que queda en −$181,306.87. Es un activo en los libros, pero no es dinero que se pueda gastar.
2. **L3-8.** La Fe no sabe qué rango toma «este mes». Inicio compara 1–8 dic contra 1–8 nov
   (`dashboard/period.py::previous_period`), pero Reportes comparaba contra los 8 días pegados (23–30 nov) y decía
   «periodo anterior de la misma duración».
3. **L3-7.** Corregir lo pagado ya existe (ola 2), pero vive dentro del detalle: la fila solo decía «Detalle».

## Diseño

### D1 · Cuenta de control

- Columna `financial_accounts.counts_as_available` (boolean, no nulo, default true; migración `20261215_01`).
- Solo aplica a efectivo, bancos y otras. En un procesador o una tarjeta se ignora (queda en true).
- `available_condition()` / `control_condition()` en el modelo son el único filtro SQL del Disponible. Los usan:
  `dashboard.available_cash` (Inicio, cartera y la herramienta `dashboard` del asistente), `control_total` (nuevo,
  `summary.control_total`), `reports.cash_projection` (saldo de partida) y `reports.cash_series` (curva y
  sparklines).
- Inicio «Hoy» (`money_panel`): la cuenta de control no entra en ningún renglón, ni en `total`, ni en `available`,
  ni en el cierre del día anterior. Va en `money.control = {total, accounts[]}` (null si no hay).
- `FinancialAccountRead.available` es false en una cuenta de control. La herramienta `list_accounts` del
  asistente devuelve `counts_as_available` y su descripción dice que no se sume.
- No cambia nada contable: la cuenta sigue en la balanza, el balance, el diario y CONTPAQi, y sus movimientos
  siguen igual. Marcar o desmarcar queda en la bitácora (`record_change` del PATCH).
- UI (Cuentas): casilla «Cuenta de control» al dar de alta; en cada tarjeta, «Es cuenta de control» / «Contar en el
  Disponible», con confirmación; grupo y tarjeta de total «Cuentas de control · Fuera del Disponible». En Inicio,
  un recuadro aparte con aviso si tiene saldo y liga a Cuentas.

### D2 · Rangos a la vista

- `previousPeriod()` en `features/dashboard/period.ts` replica la regla de `period.py` (verificada contra el backend
  con 7 casos). Reportes la usa en vez de su cálculo propio: «Este mes» se compara contra los mismos días del mes
  anterior, igual que Inicio.
- Reportes muestra el rango junto al selector («1 – 8 dic 2026») y en el estado de resultados «1 – 8 dic 2026
  comparado con 1 – 8 nov 2026». Inicio ya lo mostraba en «Resultados del periodo».

### D3 · Corregir en la fila

- En Ingresos y Gastos, lo pagado o cobrado muestra «Corregir» en lugar de «Detalle» a quien puede escribir. Abre
  el mismo detalle, donde ya está el formulario de corrección. Sin cambios en `OperationDetailModal`.

## Fuera de alcance

- Cortes de caja: una cuenta de efectivo marcada como control sigue apareciendo en «cajas por entregar»
  (`cash_cuts/service.py:448,484`). Territorio de otro lote.
- El flujo de efectivo contable (`reports.cash_flow`) sale del libro (1100) y sigue incluyendo la cuenta de control.
- Depurar el saldo de la cuenta puente: es decisión de Jessica (§7).

## Pruebas

`tests/test_cuentas_de_control.py`: default, el caso de La Fe (−271,356.00), Hoy/resumen/proyección/serie/cartera,
balanza intacta, desmarcar, alta como control, procesador y tarjeta ignoran la marca, herramienta del asistente.
