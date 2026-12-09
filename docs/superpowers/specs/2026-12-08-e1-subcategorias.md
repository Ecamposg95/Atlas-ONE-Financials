# E1 · Subcategorías de un nivel (L3-5)

_Lote E1 de la ola 3 (ver `docs/lafe/BACKLOG_RONDA3.md`). Pedido de La Fe el 8-dic: subcategorías de gastos, por ejemplo «Laboratorios de referencia»._

## Decisión

`categories.parent_id` de **un solo nivel** (decisión del §4 del backlog: el árbol complica filtros, reportes y CONTPAQi). La lista la da de alta La Fe en la app; la función no espera la lista de Dirección.

## Reglas

| Regla | Dónde |
|---|---|
| La hija es de la misma empresa y del mismo tipo (gasto o ingreso) que el padre | `categories/service.py::_resolve_parent` |
| Un padre no tiene padre; una categoría con hijas no se vuelve hija; nadie es hija de sí misma | idem |
| Sólo se agregan hijas a un padre activo | idem |
| Sin cuenta elegida, la hija hereda `account_code` del padre (no la genérica). Puede elegir otra cuenta válida de su tipo | `create_category` |
| Mover de padre o volverla principal no toca pólizas: es agrupación. Queda en la bitácora («Categoría padre») | `update_category`, `change_log`, `history` |
| Un padre con hijas activas no se desactiva (mensaje con sus nombres). Una hija no se reactiva con el padre desactivado | `_assert_can_deactivate`, `update_category` |
| El nombre sigue siendo único por empresa y tipo (las importaciones resuelven por nombre sin ambigüedad) | `_assert_unique` (sin cambio) |

## Filtros y reportes

- `category_id` en gastos, ingresos y movimientos incluye a las hijas del padre (`services/categories.py::category_family_ids`). Una hija filtra sólo lo suyo.
- `GET /api/reports/category-series`: las hijas suman en su padre. Con `parent_id`, el desglose de ese padre en sus hijas más lo capturado directo en él. Las cifras salen de `expenses.subtotal` y cuadran con la balanza (prueba en `tests/test_subcategorias.py`).
- El estado de resultados, la balanza y CONTPAQi trabajan por cuenta contable: no cambian. Una hija con cuenta propia aparece en su cuenta.

## UI

- `lib/categories.ts`: `orderCategories` y `categoryOptions` ponen cada hija sangrada (`↳`, con espacios no separables) bajo su padre. Se usan en captura, Corregir (detalle y en lote), importación, por pagar/por cobrar, recurrentes y el filtro de categoría. No se usa `<optgroup>` porque el padre también se puede elegir.
- Configuración → Categorías: lista agrupada, «+ Subcategoría» en cada principal activa y el campo «Va dentro de (opcional)»; al elegir padre en un alta, la cuenta sigue a la del padre.

## Fuera de alcance

- Inicio (categorías del periodo) sigue por categoría hoja: territorio del lote D.
- Drill-down visual en Análisis: la API ya acepta `parent_id`; la pantalla muestra el agregado por padre.
- Subcuenta contable automática por subcategoría (pregunta a Jessica en §7).

## Migración

`20261215_03` agrega `categories.parent_id` (FK, índice, nullable). En la rama cuelga de `20261214_03`; al integrar se encadena después de `20261215_02` (NP).
