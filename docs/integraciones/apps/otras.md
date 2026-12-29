# Apps del ecosistema que no se integran con Financials

_2026-12-15_

| App | Repositorio | Por qué no | Qué haría falta para reabrirlo |
|---|---|---|---|
| **Atlas Rmazh** (punto de venta anterior, DataXPOS) | `Atlas-Rmazh` | Decisión D4 del megaplan 09: sus tiendas se mudan a Atlas ONE; integrarlo sería trabajo doble. No tiene cola durable de eventos | Que la mudanza se cancele. Entonces seguiría `apps/atlas-one.md` con emisor propio (`rmazh`) y un ADR |
| **Atlas Print Agent** | `Print-Agent-AtlasONE` | Imprime tickets y etiquetas; no produce hechos financieros | Nada |
| **Atlas ONE conteo / IVA SAT** | `atlas-one-conteo`, `atlas-one-iva-sat` | Son ramas de trabajo de `atlas-one`, no apps separadas: lo que construyan llega a Financials por `apps/atlas-one.md` | Nada |

Si se crea una app nueva que deba avisar hechos con dinero (cobros, pagos, ventas, nómina, compras), se integra por el hub siguiendo [`../README.md`](../README.md): ADR que agrega su emisor, esquemas en `docs/contracts/eventos/`, y su guía en esta carpeta.
