# G6 · Refechar y corregir lo devengado (ronda 3, ola 3)

**Cierra:** L3-1 (póliza JATCO Dr-2026-12-0003 al 30-nov) y la parte de L3-7 que faltaba (cuentas por cobrar).

## Problema

Una cuenta por cobrar se contabiliza al emitirse: Dr 1200 contra ingreso más el IVA pendiente (póliza de Diario). Hoy solo se editan sus datos de CFDI. Monto, fecha y cliente «se corrigen cancelando», y cancelar fecha el reverso hoy. Por eso la póliza de JATCO sigue en diciembre.

## G6a · Corregir una cuenta por cobrar

`PATCH /api/receivables/{id}` acepta, además de los datos de CFDI: `date`, `amount`, `tax_rate`, `customer_id`, `description`, `due_date`, `notes` y `reason`.
`POST /api/receivables/{id}/correction-preview` aplica la corrección y la deshace, y devuelve las pólizas que nacerían (mismo formato que la vista previa de G5).

- **Fecha, monto o IVA** reemiten el devengo:
  - Espejo de la póliza de Diario viva en **su fecha original**.
  - Póliza nueva con los datos corregidos, con folio del mes de la fecha nueva y `correction_of_id` a la original.
  - Los cobros y su dinero no se tocan.
  - Piden motivo (3 o más letras).
- **Guardián** (`assert_correctable`):
  - el mes de lo que se revierte y el de la fecha nueva deben estar abiertos;
  - sin fecha futura;
  - la fecha nueva no puede ser posterior al primer cobro vivo.
- **Cobros parciales:**
  - el monto nuevo no baja de lo cobrado;
  - si queda igual a lo cobrado, el IVA es el ya cobrado y no queda IVA pendiente;
  - el IVA nuevo no baja del ya cobrado;
  - con cobros, la tasa no cambia (hay que revertir los cobros primero).
- **CFDI timbrado vigente** (`fiscal_documents` con UUID, no cancelado): bloquea monto, IVA y cliente. Fecha y concepto se permiten.
- **Solo dato, sin póliza:** cliente, concepto, vencimiento y notas. El concepto también va a la póliza reemitida si hay una.
- La bitácora registra la operación (`UPDATE` con motivo) y las pólizas (`REVERSE` y la reemisión).

## G6b · Refechar una póliza

`POST /api/accounting/journal-entries/{id}/redate` con `{date, reason, dry_run}`. Solo dueño, administrador o contador (el router de Contabilidad ya lo exige). Con `dry_run=true` (por omisión) solo muestra las pólizas que nacerían.

| Póliza | Qué hace |
|---|---|
| Manual (`source_type=manual`) | Espejo en su fecha + la misma póliza (cuentas, cargos, abonos, referencia, unidad y entidad) en la fecha nueva, con `correction_of_id` |
| Devengo de cuenta por cobrar | Delegado a G6a con `date` |
| Apertura, cierre anual, reversos, ya revertidas | Rechazo con su motivo |
| De operaciones con dinero (Ingreso, Egreso, traspasos…) o devengo de por pagar | Rechazo que indica dónde se corrige: Corregir del gasto o ingreso, o Editar de la cuenta por pagar |

Mismo guardián: meses abiertos, sin fecha futura.

## G6c · Pantallas

- **Detalle de la cuenta por cobrar:** botón «Corregir». El formulario lleva concepto, cliente, monto, IVA, fecha, vencimiento y notas. Si cambia algo contable pide motivo y muestra la vista previa de las pólizas.
- **Diario:** acción «Cambiar fecha» en pólizas manuales y de devengo de por cobrar. Pide la fecha nueva y el motivo, muestra la vista previa y luego confirma.

## Aceptación (JATCO)

Una cuenta por cobrar de $23,200.00 del 2-dic pasa al 30-nov con una sola llamada:
- el espejo queda en diciembre con su propio folio;
- la reemisión toma el siguiente folio de noviembre;
- no se edita ninguna póliza en sitio y el reporte de folios no muestra huecos;
- la balanza, la 1200 y el ingreso de noviembre cuadran.

## Fuera de alcance

- Cambiar la categoría de la cuenta por cobrar.
- Refechar pólizas de operaciones con dinero (ya existe Corregir) y del devengo de por pagar (ya existe Editar).
- Regenerar un CFDI en borrador después de cambiar el monto.
