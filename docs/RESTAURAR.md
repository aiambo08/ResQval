# Restaurar ResQval (runbook)

Las copias viven en el volumen, en `/data/backups`:

- **Automática:** cada hora, si hubo cambios. Se guardan todas las de las últimas 48 y una por día durante 30 días.
- **Antes de migrar:** al actualizar la base.
- **Antes de restaurar:** al restaurar otra copia.
- **Manual:** cuando lo pidas.

Cada copia es un único fichero `.sqlite` verificado.

**Regla de oro:** restaurar nunca destruye nada. Antes se guarda el estado actual, y para deshacer basta con restaurar esa copia.

---

## A. La sala funciona, pero los datos están mal (error humano, borrado, prueba olvidada)

1. Entra con un token de **dirección** → botón **Copias** (arriba a la derecha).
2. Elige la copia anterior al problema → **Restaurar…** → **Sí, restaurar**.
3. Todas las salas abiertas se recargan solas. El aviso verde indica el nombre de la copia del estado anterior, que es tu «deshacer».

Lo que ocurrió después de la copia desaparece de la sala. Revisa el registro y vuelve a anotar a mano lo imprescindible. Los mensajes de Telegram pendientes se descartan, y los ya enviados no se retiran.

## B. La sala no arranca (base dañada; en los registros aparece `file is not a database` o similar)

1. Railway → servicio → **Variables** → añade `RESQVAL_RESTORE_FROM` = `ultima` (o el nombre exacto de una copia, por ejemplo `resqval-20261220T213000Z-auto.sqlite`). Guarda: Railway vuelve a desplegar.
2. En **Deployments → Logs** debe aparecer `Restaurada al arrancar la copia … Base anterior en rescate-…`.
3. **Quita la variable** en cuanto arranque (otro despliegue). Mientras siga puesta no se repite la restauración, pero conviene no dejarla.

La base dañada no se borra: queda en `/data/backups/rescate-<hora>/` por si hiciera falta analizarla.

## C. Se perdió el volumen (la sala arranca vacía, sin copias)

1. Busca la última copia **descargada** fuera del servidor (ver «Rutina»).
2. Sala → **Copias** → **Subir copia…** → elige el `.sqlite`. Se verifica y se añade a la lista, pero aún no restaura nada.
3. **Restaurar…** sobre la copia subida (como en A).

Sin copia descargada, este caso no tiene arreglo. Por eso existe la rutina.

---

## Rutina (dirección)

- **Antes del evento y cada noche:** **Copias** → **Hacer copia ahora** → **Descargar**. Guárdala fuera del servidor (portátil y nube).
- **Una vez antes de cada evento, ensaya la restauración:**
  1. Haz una copia.
  2. Crea un aviso «ENSAYO».
  3. Restaura la copia (el aviso desaparece).
  4. Restaura la copia «Antes de restaurar» (el aviso vuelve).
  5. Cierra el aviso.

## Comprobaciones tras cualquier restauración

- `https://<dominio>/healthz` responde `{"ok":true,…}`.
- La cabecera de la sala muestra el bot en azul. Si aparece en rojo, pasa el ratón por encima para ver el error.
- Los avisos abiertos y el personal son los esperados. Si una tarea quedó en un estado imposible de confirmar, confírmala por teléfono.
