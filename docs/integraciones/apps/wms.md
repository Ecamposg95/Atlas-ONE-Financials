# Guía de integración · WMS (`wms.atlasone`) y Financials

_2026-12-15 · Para quien trabaja en `wms.atlasone` (Node + TypeScript en `server/`, Vite en `src/`). Estado: **no requiere trabajo en el WMS** para la primera etapa._

## Decisión

El WMS **no se conecta directo a Financials.** El inventario es de Atlas ONE (ADR-010) y el WMS ya lo respeta: sus ajustes por conteo se aplican en Atlas ONE con `/inventory/adjust` (`server/src/ajustes-atlas.ts`, verificado el 2026-12-15, commit `a98d4dd`), que es la única parte del WMS que cambia la existencia del core.

Por lo tanto:

1. El efecto contable de un ajuste (merma, sobrante) lo avisa **Atlas ONE** a Financials, con el costo que Atlas ONE conoce, en un evento futuro `pos.inventario.ajustado` (sin esquema todavía; ver `apps/atlas-one.md` paso 7 y el megaplan 12 §F6).
2. El WMS no necesita conexión, secreto ni cola hacia Financials.

## Lo único que el WMS debe garantizar

- Que cada ajuste que manda a Atlas ONE lleve la **referencia única** que ya usa (conteo + producto) y un motivo claro (`merma`, `sobrante`, `daño`, `caducidad`), porque Atlas ONE la propagará al evento y Financials la usará como clave de idempotencia y para elegir la cuenta **[contador]**.
- Que no aplique dos veces el mismo ajuste (ya lo cuida con el renglón apartado antes de llamar).

## Si algún día el WMS opera inventario propio

Si el WMS llega a ser dueño de existencias que Atlas ONE no conoce (por ejemplo, un almacén de terceros), se reabre esta decisión con un ADR, se agrega el emisor `wms` al hub y esta guía se reescribe siguiendo `apps/atlas-one.md`.
