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
- Editor del recinto desde la sala (hoy las zonas vienen de un JSON).
- Purga/archivo de eventos antiguos y exportación del informe del evento.

## Fase 2 — Telegram

- Webhook directo al backend (`/api/telegram/webhook`), autenticado con el secret token de Telegram.
- **Ciudadano:** envía un aviso en texto, con ubicación o zona; recibe acuse y preguntas de aclaración.
- **Personal:** alta con un código de invitación; recibe ofertas con botones (Acepto / No puedo / ETA / He llegado / Terminado).
- **Escalado:** sin respuesta en 60–90 s, se reenvía, se pasa al siguiente candidato y se propone una llamada manual en la sala.

**Hecho cuando:** el recorrido real en el móvil (aviso → oferta → aceptación → cierre) se ve en la sala en vivo.

## Fase 3 — Despliegue

- Railway con volumen en `/data`, variables de entorno y webhook de Telegram apuntando al dominio público.
- Backup programado de SQLite (API de backup) y *runbook* de restauración de una página.

**Hecho cuando:** hay una URL pública estable y una restauración ensayada.

## Fase 4 — Escalado por llamada

- En el núcleo: botón «llamar» (`tel:`) y registro manual del resultado.
- Opcional: adaptador de voz automática (Twilio u otro) detrás de la interfaz `Channel`, solo con números en lista blanca.

## Fase 5 — Valor añadido

- Triaje con LLM para texto libre y transcripción de notas de voz (Whisper local).
- Plano del recinto (imagen con zonas, react-leaflet).
- Compromisos y cambios de plan con historial visible; informe post-evento.
