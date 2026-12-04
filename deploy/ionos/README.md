# Deploy de Atlas ONE Financials en IONOS (`atlas-prod-01`)

`https://financials.atlasone.com.mx` · contenedor `financials` en la red `edge`, detrás de Caddy · base
`atlas_financials` en el PostgreSQL compartido del servidor.

## Por qué así

El servidor es compartido: ahí viven el Postgres con todas las bases, Caddy y las demás apps de Atlas. El deploy
anterior entraba **como root** con una llave guardada en GitHub: quien pudiera leer ese secreto, o empujar un
workflow a cualquier rama, quedaba como root de todo. Con este esquema:

- La llave que guarda GitHub entra como `deploy` (sin root) y en el servidor **sólo puede ejecutar `entrada.sh`**.
- `entrada.sh` acepta un SHA de 40 caracteres que esté en `main`, y nada más.
- `entrada.sh`, `deploy.sh` y `docker-compose.yml` están **instalados en el servidor con dueño root**. Del commit
  sólo salen el `Dockerfile` y el código: un commit malicioso en `main` no puede cambiar cómo se despliega, montar
  el disco del servidor ni pedir privilegios.
- El contenedor corre sin root, sin capacidades, con disco de sólo lectura y con tope de CPU, memoria y procesos.
- Cada imagen lleva la etiqueta de su commit. Si la versión nueva no llega a estar sana, vuelve sola la anterior.

Lo que este esquema **no** evita: quien logre empujar a `main` despliega código dentro del contenedor, con acceso
a la base y los secretos de Financials. `main` debe tener reglas de rama (el repo es público: son gratis).

| Archivo | Qué hace | Dónde se instala |
|---|---|---|
| `entrada.sh` | Único comando de la llave de GitHub: valida el SHA y llama a `deploy.sh` | `/srv/apps/financials/entrada.sh` (root, 755) |
| `deploy.sh` | build → migración → cambio de contenedor → salud → vuelta atrás si falla | `/srv/apps/financials/deploy.sh` (root, 755) |
| `docker-compose.yml` | Cómo corre el contenedor: límites, sólo lectura, healthcheck | `/srv/apps/financials/docker-compose.yml` (root, 644) |

## Instalación (una vez, como root)

Los nombres de contenedores y la subred de `edge` hay que confirmarlos antes (`docker ps`,
`docker network inspect edge`). Con la subred confirmada, acotar los proxies de confianza a ella con
`FINANCIALS_FORWARDED_ALLOW_IPS` (por omisión se confía en los rangos privados de Docker).

1. Usuario `deploy` (si no existe ya por Cortex): sin contraseña, en el grupo `docker`.

   ```
   id deploy || useradd --create-home --shell /bin/bash --groups docker deploy
   ```

   El grupo `docker` equivale a root en el servidor. Por eso el control real es el comando forzado del paso 4, y por
   eso los tres archivos de arriba son de root y no del usuario `deploy`.

2. Carpetas. `src` y `estado` son de `deploy`; todo lo demás, de root.

   ```
   install -d -o root -g root -m 755 /srv/apps/financials
   install -d -o deploy -g deploy -m 700 /srv/apps/financials/estado
   chown root:deploy /srv/apps/financials/.env && chmod 640 /srv/apps/financials/.env
   rm -rf /srv/apps/financials/src                       # lo que subía la tarea vieja (sin .git)
   sudo -u deploy git clone https://github.com/Ecamposg95/Atlas-ONE-Financials.git /srv/apps/financials/src
   ```

3. Los tres archivos, desde el clon, **revisados antes de copiarlos**:

   ```
   cd /srv/apps/financials/src/deploy/ionos
   install -o root -g root -m 755 entrada.sh deploy.sh /srv/apps/financials/
   install -o root -g root -m 644 docker-compose.yml /srv/apps/financials/
   ```

   No se actualizan solos. Cuando cambien en el repo, se revisa el diff y se repite este paso.

4. Llave nueva para GitHub Actions (no reutilizar la de root):

   ```
   ssh-keygen -t ed25519 -N '' -C 'github-actions financials' -f /root/financials_deploy
   install -d -m 755 /etc/ssh/authorized_keys
   printf 'restrict,command="/srv/apps/financials/entrada.sh" %s\n' "$(cat /root/financials_deploy.pub)" \
     >> /etc/ssh/authorized_keys/deploy
   chown root:root /etc/ssh/authorized_keys/deploy && chmod 644 /etc/ssh/authorized_keys/deploy
   ```

   En `/etc/ssh/sshd_config.d/10-deploy.conf` (y `sshd -t && systemctl reload ssh`):

   ```
   Match User deploy
       AuthorizedKeysFile /etc/ssh/authorized_keys/%u
       PasswordAuthentication no
   ```

   Así el usuario `deploy` no puede editar su propio `authorized_keys` para quitarse el comando forzado. Si Cortex
   ya usa `/home/deploy/.ssh/authorized_keys`, mover esa línea al archivo nuevo en el mismo paso.

   La privada (`/root/financials_deploy`) va al secreto `IONOS_DEPLOY_KEY` del repo y se borra del servidor.

5. Primer deploy a mano, para dejar una imagen con etiqueta a la que volver:

   ```
   sudo -u deploy /srv/apps/financials/entrada.sh "$(git -C /srv/apps/financials/src rev-parse origin/main)"
   ```

6. Comprobar el candado, desde otra máquina y con la llave nueva:

   ```
   ssh -i financials_deploy deploy@74.208.190.44 id            # responde el error de entrada.sh, no `uid=`
   ssh -i financials_deploy deploy@74.208.190.44 0000000000000000000000000000000000000000   # "no está en main"
   ```

7. En GitHub: variable `DESPLIEGUE_SEGURO=true`. La tarea vieja deja de correr. Cuando un deploy completo haya
   pasado por la tarea nueva: borrar el secreto `IONOS_SSH_KEY`, **quitar esa llave del `authorized_keys` de root**
   y abrir un PR que elimine la tarea `deploy-root` de `ci.yml` y el bloque `build` del compose.

## Ventana de despliegue (R3-16)

Un cambio en la noche sin aviso le cae al cliente encima. Por eso el despliegue se puede sujetar a una ventana
acordada (propuesta: martes y jueves de 7:00 a 8:00) y cada cambio llega con su nota en `novedades/`, que la app
enseña al entrar.

- **Por omisión nada cambia:** sin la variable `DESPLIEGUE_AUTOMATICO`, un push a `main` despliega como siempre.
- **Activar la ventana:** en GitHub, *Settings → Secrets and variables → Actions → Variables*, crear
  `DESPLIEGUE_AUTOMATICO=false`. Desde ese momento los merges a `main` corren las pruebas y construyen la imagen,
  pero **no despliegan**.
- **Desplegar en la ventana:** *Actions → CI → Run workflow*, rama `main`, y escribir el **motivo** (por ejemplo
  «Ventana del martes 8-dic» o «Hotfix: no cargaba Caja; avisado a Liza»). Corren backend, frontend e imagen y, si
  pasan, el deploy del último commit de `main`. El motivo y quién lo lanzó quedan en el resumen de la corrida.
- **Hotfix fuera de la ventana:** el mismo «Run workflow», con el motivo y el aviso al cliente dicho en él.
- **Volver al despliegue automático:** borrar la variable o ponerla en cualquier valor distinto de `false`.
- `workflow_dispatch` sólo despliega desde `main`; en otra rama corre las pruebas y nada más. Para exigir un
  aprobador, crear un *environment* con revisores obligatorios y ponerlo en las tareas de deploy de `ci.yml`.

Las variables `DESPLIEGUE_SEGURO` y `DESPLIEGUE_IONOS` siguen eligiendo **cuál** tarea de deploy corre;
`DESPLIEGUE_AUTOMATICO` decide **cuándo**.

### Versión

La app se identifica como `AAAA.MM.DD · <sha corto>` en el pie y en `/api/health` (`version`, `git_sha`). Sale de
los build-args `APP_VERSION` y `GIT_SHA` del `Dockerfile`; CI los pasa en la tarea `imagen` y en la tarea vieja de
root. `deploy.sh` (instalado en el servidor) todavía construye sin ellos: entonces la versión es la fecha del build
y el SHA queda vacío. Para que el SHA salga también por la tarea segura, cambiar en `deploy.sh` la línea del build
por la siguiente y reinstalarlo (paso 3):

```
docker build --quiet --build-arg APP_VERSION="$(date +%Y.%m.%d)" --build-arg GIT_SHA="$SHA" -t "financials:$SHA" "$SRC"
```

## Operación

- **Deploy a mano** (como `deploy`): `/srv/apps/financials/entrada.sh <sha de main>`.
- **Volver a una versión anterior** (su imagen sigue ahí; se guardan 3), sin tocar la base:
  `sudo -u deploy /srv/apps/financials/deploy.sh <sha anterior> --sin-migracion`. La base no retrocede: por eso las
  migraciones son aditivas.
- **Logs**: `docker logs financials --tail 200`; los del deploy, en `/srv/apps/financials/estado/`.
- **Comando suelto**: `docker exec financials python -m <módulo>`.

## Depreciación automática

`app/jobs/monthly_depreciation.py` asienta la depreciación de todas las empresas: recorre las que tienen activos
por depreciar y pone al día, en orden, cada mes pendiente desde el último depreciado hasta el mes anterior al de
hoy **en la zona horaria de la empresa** (nunca el mes en curso). Cada empresa va en su propia transacción: si una
falla (por ejemplo, un mes cerrado) se revierte completa, queda en el log y las demás siguen. La corrida es del
sistema: las pólizas quedan sin usuario (`created_by` vacío).

Cron del host (como root, `crontab -e`):

```
0 6 1-3 * * docker exec financials python -m app.jobs.monthly_depreciation >> /var/log/financials-depreciacion.log 2>&1
```

Se corre los días 1, 2 y 3 a las 06:00 del servidor porque el job es **idempotente**: lo ya asentado se salta, así
que las corridas extra no duplican nada y cubren un día en que el contenedor estuviera caído o en deploy. A las
06:00 UTC ya es día 1 en México, así que el mes anterior ya terminó para la empresa.

- **Simular** sin escribir: `docker exec financials python -m app.jobs.monthly_depreciation --dry-run`.
- **Una empresa**: `--org <id>`. **Tope**: `--hasta AAAA-MM` (no pasa de ese mes).
- Imprime un resumen por empresa y sale con código 1 si alguna falló: revisar
  `/var/log/financials-depreciacion.log`. Una empresa con un mes cerrado sin depreciar se queda en error hasta
  que alguien reabra ese mes (con motivo) o lo resuelva a mano; el job no salta meses.

## Pendiente fuera de este repo

- **Respaldos.** `atlas_financials` entra en el dump nocturno del servidor (14 días, mismo disco). La contabilidad
  y los adjuntos deben conservarse 5 años (CFF art. 30): falta la copia externa con esa retención y una
  restauración probada. Plan en `atlas-cortex`, `docs/superpowers/` (pista de infraestructura, bloque S1).
- **Base**: `REVOKE ALL ON DATABASE atlas_financials FROM PUBLIC` y límite de conexiones del rol (bloque S3).
