# Deploy a IONOS

Esta carpeta trae lo que el deploy ejecuta en el servidor:

| Archivo | Qué hace |
|---|---|
| `entrada.sh` | Punto de entrada del usuario `deploy`: sólo acepta el SHA de un commit de `main` y llama a `deploy.sh`. |
| `deploy.sh` | Construye la imagen de ese commit, migra, levanta el contenedor y vuelve a la imagen anterior si la salud falla. |
| `docker-compose.yml` | Servicio `financials` en la red `edge`, con límites y sistema de archivos de sólo lectura. |

La guía de instalación en el servidor, la ventana de despliegue y la vuelta atrás manual
viven en el repositorio privado `Ecamposg95/atlas-infra`, en
`apps/financials/instalacion-deploy.md`.

Qué tarea de `.github/workflows/ci.yml` despliega y con qué variables del repo está
explicado en la cabecera de ese archivo.
