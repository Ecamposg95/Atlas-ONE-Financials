# Avisos previos

Avisos que la app enseña **antes** de que pase algo: un mantenimiento, un despliegue con la app detenida unos
minutos, un cambio que conviene saber con tiempo. Aparecen como una banda delgada arriba del contenido, para todo
usuario con sesión, mientras estén vigentes (`GET /api/releases/notices`). Cada usuario la puede cerrar; se
recuerda en su navegador por aviso.

«Novedades» (`novedades/`) cuenta lo que ya cambió; esto avisa de lo que va a pasar.

## Formato

Un archivo por aviso: `avisos/AAAA-MM-DD-<slug>.json`. La fecha del nombre es la del evento (por orden; no se
valida contra el contenido).

```json
{
  "titulo": "Mantenimiento el jueves 11",
  "mensaje": "El jueves 11 de diciembre, de 7:00 a 8:00, la app puede no responder unos minutos. Lo que capturen antes queda guardado.",
  "desde": "2026-12-09T07:00:00",
  "hasta": "2026-12-11T08:00:00"
}
```

| Campo | Regla |
|---|---|
| `titulo` | 1 a 120 caracteres |
| `mensaje` | 1 a 500 caracteres, en lenguaje de empresario |
| `desde` | Fecha-hora ISO desde la que se enseña. Sin zona se lee en hora del centro de México |
| `hasta` | Fecha-hora ISO hasta la que se enseña (inclusive); posterior a `desde`. Normalmente, el fin del mantenimiento |

Un archivo mal formado se omite y queda en el log (`avisos: se omite …`); `pytest` carga todos los de esta carpeta,
así que el error aparece en CI.

## Cómo publicar un aviso

Los avisos viajan en la imagen, igual que las novedades: **se suben en un despliegue anterior al mantenimiento**.

1. Crear el archivo con `desde` en cuanto se quiera avisar (por ejemplo, dos días antes) y `hasta` al final de la
   ventana.
2. Integrarlo a `main` en un despliegue previo (puede ir junto con otro cambio, o solo: un PR que sólo agrega un
   aviso no toca `app/` ni `frontend/src` y no pide nota de novedades).
3. Pasado `hasta`, el aviso deja de verse solo. Se puede borrar el archivo en cualquier despliegue posterior.
