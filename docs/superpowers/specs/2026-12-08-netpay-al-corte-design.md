# NP · NetPay al corte y comisiones (ronda 3, ola 3)

_Lote NP de [`BACKLOG_RONDA3.md`](../../lafe/BACKLOG_RONDA3.md) (Ola 3). Cierra L3-3 y L3-6 y la parte de configuración de L3-2. NP4 (liquidar contra un depósito ya capturado) queda en la ola 4, porque falta la respuesta de Liza._

## Problema

La Fe tiene $1,006,555.93 netos de ventas con tarjeta de ago-oct que aparecen en «Por recibir de procesadores». Ese dinero ya llegó al banco antes del corte y está en el saldo de apertura de los bancos. Por eso el activo se cuenta dos veces: una vez en 1110 Cobros en tránsito y otra en 1100. Tampoco sirve «Registrar liquidación», porque crea un depósito nuevo en el banco y duplica lo que ya trae la apertura.

## Diseño

### NP1 · Cerrar el procesador al corte

**Monto.** Es el saldo con el que el procesador **abre el día del corte**: la apertura capturada del procesador más todos sus movimientos anteriores al corte.

```
monto = saldo actual − Σ movimientos con fecha ≥ corte (sin ajustes de apertura)
```

- Lo del día del corte en adelante sigue por liquidar.
- Usamos «al iniciar el día del corte» y no «≤ corte» porque la apertura de una cuenta es su saldo al empezar ese día. Así lo calcula «Cuadrar con el saldo de hoy» (`opening_from_balance` cuenta desde el corte inclusive). Las ventas con tarjeta del mismo día del corte no están en la apertura del banco.

**Asiento.** Póliza de diario fechada en el corte (`rules.processor_cutoff_close_entry`, `source_type="processor_cutoff_close"`):

| Cuenta | Cargo | Abono |
|---|---|---|
| 3901 Saldos de apertura por identificar | monto | |
| 1110 Cobros en tránsito | | monto |

**Saldo.** El saldo se mueve con un movimiento `ADJUSTMENT` en el procesador, vía `record_transaction` (invariante 7), con `source_type="opening_adjustment"`. Además, `opening_balance` del procesador baja por el mismo monto, lo que puede dejarlo negativo. El motivo es que lo que se corrige es el **punto de partida** del procesador, no dinero que salió en el mes:

- Los flujos (Inicio, gráfica de entradas y salidas, flujo de efectivo) ya excluyen los ajustes de apertura. El cierre no aparece como una salida de un millón en noviembre.
- El flujo de efectivo suma `opening_balance` como saldo inicial. Con la apertura del procesador ya reducida, el inicio del periodo deja de contar dos veces lo cerrado (hay prueba).

**Reglas.**
- Solo procesadores (`type=PROCESSOR`).
- Solo dueño, administrador y contador (`ACCOUNTING_ROLES`).
- Motivo obligatorio (5 a 500 caracteres) y mes del corte abierto.
- Uno vigente por procesador: lock de la cuenta, re-check y error si ya hay uno `ACTIVE`.
- Si el monto es ≤ 0, no hay nada que cerrar.
- Con un cierre vigente se bloquea «Ajustar apertura» del procesador, porque ajustar sobre la apertura reducida volvería a contar el dinero. Primero se deshace el cierre.

**Deshacer.** Se emite la póliza espejo (`reversal_of`) y un movimiento `REVERSAL_IN` (también ajuste de apertura), ambos en la fecha del corte. `opening_balance` regresa y la fila queda `REVERSED` con motivo, fecha y usuario. No se deshace dos veces. Después se puede cerrar de nuevo.

**Tabla `processor_cutoff_closes`.** Columnas: `processor_account_id`, `cutoff_date`, `amount`, `reason`, `status` (ACTIVE/REVERSED), `journal_entry_id`, `transaction_id`, `reversed_*` y `reversal_entry_id`.

**API.**
- `GET /api/accounts/{id}/cutoff-close`: vista previa (monto, apertura, anterior al corte, desde el corte, saldo de hoy, `can_close`, cierre vigente). No escribe.
- `POST /api/accounts/{id}/cutoff-close` `{reason}`.
- `POST /api/accounts/{id}/cutoff-close/{close_id}/reverse` `{reason}`.

**UI.** En Cuentas, la tarjeta del procesador tiene el botón «Configurar». El modal muestra la fecha de corte, lo que traía al corte, lo cobrado desde el corte y lo que queda por liquidar hoy. Tiene un campo de motivo y el botón «Quitar $X al corte», con confirmación. Si ya hay un cierre, lo muestra con «Deshacer cierre».

### NP2 · Comisión pactada editable

El `PATCH /api/accounts/{id}` ya aceptaba `fee_rate`, `settlement_days` y `settlement_account_id`. Faltaba la pantalla. El mismo modal «Configurar» los edita (en porcentaje, de 0 a 100) para quien tiene permiso de escribir. La comisión pactada es la que la conciliación y «Registrar liquidación» usan para sugerir la comisión.

### NP3 · 5910 Comisiones bancarias

- Cuenta 5910 «Comisiones bancarias» (EXPENSE, hija de 5000, código agrupador SAT 701.10). Se siembra en empresas nuevas (`DEFAULT_CHART`) y la migración `20261215_02` la crea en las existentes. Si una empresa ya usa el 5910 para otra cosa, se respeta.
- Categoría de gasto «Comisiones bancarias» en 5910, editable (no es de módulo), para lo que cobra el banco.
- La comisión de terminal (categoría de módulo «Comisiones de terminal») pasa de 5700 a 5910 **hacia adelante**. Lo ya asentado en 5700 no se reescribe (invariante 17).

## Migración

`20261215_02`: tabla, cuenta y categorías. Su `down_revision` es `20261214_03` en esta rama. **Al integrar, se ajusta a `20261215_01` (lote D)** para mantener un solo head. Se probó la subida, la bajada y la nueva subida en PostgreSQL 17 con una empresa normal y otra que ya usaba el 5910.

## Decisiones contables tomadas por defecto (pendientes de Jessica)

1. **Contra qué se cancela.** El saldo del procesador anterior al corte se cancela contra 3901 (apertura), no contra ventas. Las ventas de ago-oct se quedan como están en resultados. Si Jessica prefiere otra contrapartida, se cambia solo `processor_cutoff_close_entry`.
2. **Alcance del monto.** Se cierra **todo** el saldo con el que el procesador abre el día del corte, incluida su apertura capturada si la hubiera. La vista previa separa las dos partes. En La Fe la apertura capturada del procesador es $0 (hay que confirmarlo en producción antes de aplicar).
3. **Comisión sin IVA desglosado.** La comisión de terminal y la de banco van completas a 5910. Si la comisión de NetPay trae IVA acreditable, hace falta separar 1190.
4. **Código SAT 701.10.** Confirmar que el código agrupador de comisiones bancarias de su catálogo es 701.10.

## Fuera de alcance

- **NP4**, liquidar contra un depósito ya registrado. Espera a que Liza confirme si los depósitos de NetPay de nov-dic se capturaron en el banco.
- Reclasificar las comisiones viejas de 5700 a 5910. Si se quiere, se hace con una póliza de diario.

## Pruebas

En `tests/test_netpay_al_corte.py`:
- Caso de aceptación con $1,006,555.93 antes del corte y $68,863.43 después: el procesador queda en $68,863.43, 3901 baja $1,006,555.93, ventas sin cambio y póliza Dr-AAAA-MM del corte.
- Una sola vez por procesador; espejo al deshacer; no se deshace dos veces; se puede volver a cerrar.
- No aparece como salida y el flujo de efectivo cuadra.
- Bloquea ajustar la apertura del procesador cerrado.
- Validaciones: sin saldo, no procesador, sin motivo.
- Mes cerrado.
- Aislamiento por tenant (404).
- Roles (MEMBER 403, ACCOUNTANT sí).
- Comisión editable.
- La comisión de liquidación va a 5910.
- Siembra de la cuenta y la categoría.
