# Hoja de ruta

Cada fase termina con algo que funciona y tiene un criterio de «hecho» comprobable.

## Fase 0 — Esqueleto ✅

- Backend FastAPI con configuración tipada, SQLite con migraciones y `/healthz`.
- Sala React + Vite + TS servida por el propio backend (SPA en el mismo origen).
- Dockerfile multi-etapa, `railway.toml` y CI (lint, tests, build e imagen Docker con healthcheck).

**Hecho cuando:** la CI está en verde y `docker run` sirve la sala y `/healthz`.

## Fase 1 — Núcleo usable en local ✅

Entregado y verificado en navegador (alta, triaje, ofertas, ETA, llegada, aprobación grave, cierre, conflicto entre dos operadores, reinicio del servidor y caída/reconexión):

- **Modelo:** `zones`, `actors` (personal: roles, zona, disponibilidad, canal), `incidents` (texto, zona, prioridad, necesidades por rol, estado), `assignments` (oferta → aceptada → en camino → en el lugar → completada / rechazada / caducada), `approvals` (acciones graves con caducidad), `events` (auditoría) y `commands` (idempotencia). La tabla `deliveries` (outbox de mensajes) llega con Telegram en la fase 2.
- **Invariantes:**
  - Una persona no tiene dos asignaciones activas.
  - Una oferta reserva capacidad.
  - Aceptar, dar ETA, llegar y terminar son hechos distintos.
  - Evacuar, parar el espectáculo, pedir ayuda externa o cerrar una zona exige la aprobación de un operador con rol director; si nadie decide, caduca.
  - Una rectificación confirmada reduce la demanda sin retirar de golpe al equipo activo.
- **API:** `POST /api/commands` (idempotente por `command_id`, con `expected_version`), `GET /api/state`, `GET /api/stream` (SSE).
- **Acceso:** un token por operador (rol operador o director) que se canjea por una cookie de sesión HttpOnly; en la base de datos solo se guarda su hash.
- **Triaje:** reglas sencillas por palabras clave para el tipo, la gravedad y el rol necesario. Lo reescribimos simplificado.
- **Sala:** cola de incidentes por prioridad, detalle, personal, asignaciones y aprobaciones, con actualización en vivo y manejo del conflicto 409.
- **Tipos compartidos:** tipos TS generados desde `/openapi.json` (`npm run gen:api`, `openapi-typescript` vía npx); la CI comprueba que están al día.

**Hecho cuando:** un operador gestiona 3 incidentes simultáneos solo desde la sala, y reiniciar el servidor conserva todo el estado. ✅

Pendiente detectado, para fases siguientes:
- Usuarios de operador en base de datos (alta/baja sin reiniciar) en lugar de variables de entorno.
- ~~Cambiar el recinto desde la sala~~ (hecho en la fase 4).
- Purga/archivo de eventos antiguos y exportación del informe del evento.

## Fase 2 — Telegram ✅

Verificada con un bot real en el móvil (oferta → aceptación → ETA → llegada → nota → fin → cierre, y recordatorio → caducidad → aviso de llamada en la sala) y antes, de extremo a extremo, contra una Bot API simulada, con la sala en el navegador: invitación, aviso ciudadano con zona por botón, oferta, aceptación, ETA, llegada, nota, fin, recordatorio, caducidad, reoferta automática, rechazo, escalado a llamada, cierre con aviso al ciudadano y reintentos tras una caída de la API.

- **Recepción:** webhook en `/api/telegram/webhook` con el *secret token* (derivado del token del bot) si hay `RESQVAL_PUBLIC_URL`; *long polling* si no la hay (desarrollo local). Ambos pasan por el mismo manejador y cada update se procesa una sola vez.
- **Ciudadano:** texto o ubicación → aviso con origen Telegram; acuse, pregunta de zona con botones y ampliaciones en los 10 min siguientes (`/nuevo` para otro). Se le avisa al asignar personal y al cerrar. Límite de 5 avisos por hora.
- **Personal:** vinculación con invitación de un solo uso (48 h); tarjeta de la tarea editada en su sitio (Acepto / No puedo / ETA 2·5·10 / He llegado / Terminado); notas por texto; `/tarea`, `/disponible`, `/nodisponible`, `/salir`.
- **Escalado:** plazo de 90 s con recordatorio a los 45 s. Sin respuesta o con «No puedo», se ofrece sola a la siguiente persona vinculada y libre (la que antes llega primero, nunca a quien ya tuvo el aviso). Si no queda nadie, la sala pide llamar y da el teléfono de quien no contestó.
- **Permisos:** el personal solo responde a sus tareas (no puede cancelar); el ciudadano solo amplía o ubica sus avisos y no fija gravedad ni necesidades.
- **Outbox (`deliveries`):** mensajes encolados en la misma transacción que el cambio; orden por chat; reintentos con espera creciente (respeta `retry_after`); fallo definitivo visible en la sala.
- Corregido de paso: una tarea terminada cuenta como cubierta (el aviso queda «Atendido · por cerrar» en vez de «Sin cubrir»).

**Hecho cuando:** el recorrido real en el móvil (aviso → oferta → aceptación → cierre) se ve en la sala en vivo. ✅

Pendiente detectado:
- Notas de voz y fotos (hoy se responde que solo se admite texto y ubicación).
- Bloquear desde la sala un chat de ciudadano que abuse.

## Fase 3 — Despliegue

- Railway con volumen en `/data`, variables de entorno y webhook de Telegram apuntando al dominio público.
- Backup programado de SQLite (API de backup) y *runbook* de restauración de una página.

**Hecho cuando:** hay una URL pública estable y una restauración ensayada.

Estado: ⏸ en pausa (Railway es de pago) y código listo; falta crear el servicio en Railway y ensayar allí.

- Imagen apta para Railway:
  - sin `VOLUME` (Railway lo rechaza);
  - el entrypoint da `/data` al usuario sin privilegios;
  - sin volumen, el servidor no arranca.
- Configuración en el panel de Railway, sin `railway.toml` (obsoleto; ver [DESPLIEGUE.md](DESPLIEGUE.md)). `RESQVAL_PUBLIC_URL` se deduce de `RAILWAY_PUBLIC_DOMAIN`.
- Copias con la API de backup de SQLite:
  - cada hora si hubo cambios, con rotación (48 recientes + 1 diaria durante 30 días);
  - automáticas antes de migrar y de restaurar.
- Restauración:
  - en caliente desde la sala (dirección: crear, descargar, subir y restaurar; las sesiones se conservan);
  - en frío con `RESQVAL_RESTORE_FROM` (`ultima` o un nombre), que aparta la base dañada a `rescate-…/`.
  - Ambas ensayadas en local con la imagen real.
- Telegram:
  - el webhook se comprueba cada 5 min y sus errores se muestran en la sala;
  - el *polling* local no le quita el webhook a producción.
- Runbook: [RESTAURAR.md](RESTAURAR.md).

## Fase 4 — Plano vivo ✅

Objetivo: detectar antes, situar sin dudas y llegar antes. Detalle en [INGESTA.md](INGESTA.md).

- **Plano** en SVG, sin WebGL: vista cenital por plantas y 3D giratoria con las plantas separadas.
- **Recinto intercambiable** desde la sala: OpenStreetMap (contorno y puertas reales, sectores aproximados), GeoJSON propio o ejemplos.
- **Aviso en dos clics** sobre el plano, con envío opcional a quien antes llega. Alarma sonora, tiempo de espera y mediana de llegada.
- **Tiempo de llegada** por el recorrido real: pasos entre zonas, escaleras y densidad de público.
- **Posición del personal** en vivo por Telegram o por un pase con localizador.
- **Aforo por zona, mapa de calor, alertas y previsión**, con filtro de duplicados y lecturas erróneas.
- **QR por zona** para avisar o fichar.

**Hecho cuando:** con público simulado, la sala avisa de la aglomeración antes de que llegue al límite, y un aviso marcado en el plano llega a la persona más rápida en dos clics. ✅

Pendiente detectado:
- Probar con posiciones reales: ubicación en directo de Telegram en un recinto de verdad y un lote de pases.
- Validar los límites de densidad con un plan de autoprotección real.
- Importar IMDF, el estándar de planos de interior de estadios y aeropuertos.
- Formulario web público para avisar sin Telegram.

## Fase 5 — Escalado por llamada

- En el núcleo: botón «llamar» (`tel:`) y registro manual del resultado.
- Opcional: adaptador de voz automática (Twilio u otro) detrás de la interfaz `Channel`, solo con números en lista blanca.

## Fase 6 — Valor añadido

- Triaje con LLM para texto libre y transcripción de notas de voz (Whisper local).
- Localizador en cada pase. El GPS falla bajo las gradas y no da la planta: hay que comparar balizas BLE, UWB y lectores RFID en los accesos de cada sector, y hacer antes la evaluación de impacto (EIPD).
- Compromisos y cambios de plan con historial visible; informe post-evento.
