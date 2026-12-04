# Novedades

Notas de versión que la app enseña en «Novedades» (`GET /api/releases`). Las lee el cliente, no el equipo: se
escriben en lenguaje de empresario, en español, sin nombres de tablas, endpoints ni cuentas contables.

## Formato

Un archivo por cambio: `novedades/AAAA-MM-DD-<slug>.json` (slug en minúsculas, números y guiones).

```json
{
  "fecha": "2026-12-07",
  "titulo": "Buscar por monto",
  "modulo": "Gastos",
  "cambios": [
    "Escriban un monto en la búsqueda y aparecen las operaciones con ese importe exacto.",
    "Las notas de cada operación se ven en gris debajo del concepto."
  ]
}
```

| Campo | Regla |
|---|---|
| `fecha` | `AAAA-MM-DD`, igual a la del nombre del archivo. Es el día en que se publica (la ventana de despliegue) |
| `titulo` | 1 a 200 caracteres. Qué puede hacer ahora el cliente, no qué hicimos nosotros |
| `modulo` | 1 a 80 caracteres. Como se llama en el menú: Gastos, Caja, Por pagar, Inicio… (o «Varios», «General») |
| `cambios` | De 1 a 50 frases, cada una de hasta 500 caracteres |

- La app agrupa por fecha, la más nueva primero. Un usuario ve como «sin leer» lo que tenga fecha posterior a la
  última que marcó como vista (`users.last_seen_release`). Por eso la fecha es la de publicación: una nota fechada
  antes de la última publicada nunca se verá como nueva.
- Un archivo mal formado se omite y queda en el log (`novedades: se omite …`); no tumba la API. `pytest` revisa
  todos los archivos de esta carpeta, así que el error aparece en CI antes de llegar a producción.
- Los campos de más se ignoran.

## Cuándo es obligatoria

El job `novedades` de CI falla si un pull request toca `app/` o `frontend/src` y no agrega ningún
`novedades/*.json`. Para un cambio que el cliente no nota (refactor, pruebas, infraestructura), poner la etiqueta
`sin-novedad` al PR.

Los archivos viajan dentro de la imagen de Docker: lo que se despliega es lo que se anuncia.
