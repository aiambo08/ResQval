# Despliegue en Railway

Un solo servicio construido con el `Dockerfile` del repositorio y un volumen montado en `/data`. Railway detecta el `Dockerfile` por sí mismo.

La configuración se hace en el panel de Railway. No hay `railway.toml`: Railway lo ha dejado obsoleto, los servicios nuevos ya no lo leen y deja de leerse del todo el 2027-01-01.

## Plan

Hace falta un plan con servicio siempre encendido y volumen persistente (Hobby o superior). En el plan gratuito el servicio se duerme, y entonces fallan el webhook de Telegram, los recordatorios y las caducidades. Consulta precios y límites actuales en [railway.com/pricing](https://railway.com/pricing).

## Pasos (una vez)

1. **Proyecto:** *New Project* → *Deploy from GitHub repo* → `aiambo08/ResQval` (rama `main`).
2. **Volumen:** en el lienzo del proyecto, *New → Volume* (o clic derecho sobre el servicio) → conéctalo al servicio con *mount path* `/data`.
   - Sin volumen, el servidor **se niega a arrancar** y lo explica en los registros. Así no se puede perder datos por descuido.
3. **Variables** del servicio:

   | Variable | Valor |
   |---|---|
   | `RESQVAL_OPERATORS` | `Nombre:director:<token>;Otra:operador:<token>`. Tokens de 24+ caracteres: `python -c "import secrets; print(secrets.token_urlsafe(24))"` |
   | `RESQVAL_TELEGRAM_BOT_TOKEN` | token del bot de producción (@BotFather) |
   | `RESQVAL_FESTIVAL_PATH` | opcional; vacío = recinto de ejemplo |

   - No hace falta poner `PORT`, `RESQVAL_DB_PATH` ni `RESQVAL_ENV`: los pone Railway o la imagen.
   - `RESQVAL_PUBLIC_URL` tampoco hace falta: se toma del dominio de Railway (`RAILWAY_PUBLIC_DOMAIN`). Defínela solo si usas un dominio propio.
4. **Ajustes → Deploy:**
   - *Healthcheck Path* `/healthz`.
   - *Restart Policy* `On Failure`.
   - 1 réplica (con volumen, Railway no admite más).
5. **Ajustes → Networking → Generate Domain.** Si te pide el puerto, usa el que aparezca en los registros (`Uvicorn running on http://0.0.0.0:<puerto>`).
6. **Comprueba:**
   - `https://<dominio>/healthz` responde `{"ok":true,"database":"ok",…}`.
   - En la sala, la cabecera muestra `@tu_bot` en azul (modo webhook).
   - Escribe al bot desde un móvil: el aviso aparece en la sala.
7. **Ensaya una restauración** ([RESTAURAR.md](RESTAURAR.md), «Rutina»).

## Copias de seguridad

- **Automáticas** cada hora si hubo cambios (`RESQVAL_BACKUP_INTERVAL_MINUTES`, 0 = desactivadas), en `/data/backups`, con rotación.
- **Fuera del servidor:** descárgalas desde la sala (**Copias**). Si el volumen se pierde, las copias guardadas dentro de él se pierden también.
- **Copias propias de Railway:** se pueden programar además en la pestaña *Backups* del volumen, según lo que permita tu plan.

## Actualizar

Cada `git push` a `main` despliega solo.

- Con volumen, Railway para la versión anterior antes de arrancar la nueva, así que hay **unos segundos sin servicio**. La sala muestra «Sin conexión» y se reconecta sola.
- Telegram reintenta lo que no pudo entregar.
- Si hay migraciones de base, se guarda antes una copia «Antes de actualizar la base».
- **Evita desplegar durante un incidente activo.**

## Telegram: producción y pruebas en local

Un bot solo puede entregar por un camino a la vez: el webhook de producción o el *long polling* local.

- Si arrancas en local con el **mismo** token que producción, el servidor local **no toca** el webhook. Muestra el bot en rojo con el motivo.
- Para probar en local, crea un **segundo bot** con @BotFather y pon su token en `backend/.env`.

## Variables de referencia

| Variable | Defecto | Para qué |
|---|---|---|
| `RESQVAL_BACKUP_INTERVAL_MINUTES` | `60` | Copias automáticas |
| `RESQVAL_RESTORE_FROM` | vacío | Restaurar al arrancar (ver RESTAURAR.md, caso B) |
| `RESQVAL_SESSION_HOURS` | `12` | Duración de la sesión de la sala |
