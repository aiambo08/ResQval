# Arquitectura

## Principios

1. **Una sola autoridad.** Solo el backend cambia el estado. Los canales (Telegram, llamadas) entregan mensajes y traen hechos («ha aceptado», «llega en 5 min»), pero nunca deciden ni guardan estado propio.
2. **Cada fase deja algo usable de verdad**, aunque sea en modo manual.
3. **Proveedores detrás de interfaces.** Cada canal implementa `Channel.send()`, y sus respuestas entran como comandos normales. Hay un canal falso para tests.
4. **Sin secretos en el repositorio**, y unas 10 variables de entorno como máximo.
5. **Coste cero por defecto.** Telegram es gratis; la voz automática es opcional y desacoplada.

## Componentes

```
backend/                  Python 3.13 · FastAPI · SQLite
  resqval/
    config.py             configuración tipada (RESQVAL_*, PORT)
    db.py                 conexión SQLite (WAL) y migraciones numeradas
    migrations/NNNN_*.sql esquema versionado
    domain.py             vocabulario y máquina de estados de las asignaciones
    triage.py             triaje por reglas (categoría, gravedad, necesidades, zona)
    festival.py           recinto: zonas, plantas, enlaces y límites (JSON; ejemplo en data/)
    geo.py                geometría: localizar un punto y tiempos de llegada
    venue_build.py        recinto desde GeoJSON, OpenStreetMap o de ejemplo; osm.py, las consultas
    crowd.py              posiciones en vivo: calidad de los datos, aforo y alertas (en memoria)
    simulator.py          público y personal simulados para la demostración
    auth.py               operadores, roles y sesiones
    commands.py           comandos de escritura (pydantic, discriminados por `type`)
    service.py            única autoridad: aplica cada comando en una transacción
    schemas.py            modelos de lectura (estado de la sala)
    api/app.py            rutas, /healthz, SSE, webhook de Telegram y servicio de la sala (SPA)
    channels/             interfaz Channel; telegram.py (Bot API, httpx2) y fake.py (tests)
    messages.py           textos y botones del personal y los ciudadanos (sin E/S)
    bot.py                update de Telegram → comandos + respuestas, en una transacción
    worker.py             outbox (entregas con reintentos) y recepción por polling/webhook
frontend/                 React · Vite · TypeScript · TanStack Query · Tailwind
  src/api/                tipos generados desde el OpenAPI del backend
  src/hooks/live.ts       estado en vivo (SSE → recarga) y envío de comandos
  src/lib/plan.ts         proyección 2D/3D y escala del mapa de calor
  src/components/         plano, cola, detalle, personal, aforo, decisiones graves, registro
Dockerfile                multi-etapa: build de Node → imagen Python que sirve todo
docker/entrypoint.sh      da /data al usuario sin privilegios y baja de root (setpriv)
docs/DESPLIEGUE.md        Railway paso a paso; docs/RESTAURAR.md, runbook de restauración
```

## Flujo de datos

```
Telegram ─webhook o polling─► bot.py ──► comando ──► dominio ──► SQLite
                                                                   │
                                                           eventos + outbox
                                                                   │
                          SSE /api/stream ◄── revisión ────────────┤
                          (la sala invalida sus consultas)         ▼
                                                     worker ──► Telegram (ofertas, avisos)
```

Las posiciones van por un camino aparte, porque son miles por segundo y prescindibles:

```
pases ──/api/ingest/positions─┐
personal ──ubicación Telegram─┼─► crowd.py (memoria) ──► GET /api/live cada 2 s ──► plano
                              │        └─ aforo por minuto y alarmas ──► SQLite
simulador (demostración) ─────┘
```

## Decisiones

| Tema | Decisión | Motivo |
|---|---|---|
| Interfaz | SPA React + Vite + TS servida por FastAPI | Paneles en vivo, conflictos de versión, plano interactivo; un solo despliegue y un solo origen. Next.js descartado: tendría servidor propio y crearía una segunda autoridad |
| Base de datos | SQLite (WAL) con tablas normalizadas | Basta para un evento y un servidor; se puede consultar con SQL; Postgres solo si hay varias réplicas |
| Migraciones | Ficheros SQL numerados aplicados al arrancar | Sin dependencias y fáciles de revisar |
| Tiempo real | SSE + recarga del estado por revisión | Más simple que WebSocket y suficiente (servidor → sala) |
| Canal principal | Bot de Telegram (webhook directo) | Gratis, notificaciones push, botones, ubicación |
| Voz | Fuera del núcleo. Escalado a llamada manual; adaptador opcional | Ninguna telefonía real es gratuita de forma sostenida |
| Concurrencia | `command_id` idempotente + `expected_version` (409 si es antigua) | Dos operadores no se pisan y los reintentos no duplican efectos |
| Hosting | Railway: 1 réplica + volumen, configurado en el panel | SQLite admite un único escritor. Sin `railway.toml`: Railway lo retira (no se lee en servicios nuevos; fin el 2027-01-01) y su sustituto exige npm y CLI para un solo servicio |
| Copias | API de backup de SQLite en el propio proceso, cada hora si hubo cambios, a `/data/backups` con rotación; antes de migrar y de restaurar | Consistentes sin parar el servicio y sin cron externo; restaurar nunca destruye (siempre hay copia del estado anterior) |
| Restauración | En caliente desde la sala (dirección) y en frío con `RESQVAL_RESTORE_FROM` | La sala cubre el error humano; la variable, la base dañada que no deja arrancar |
| Arranque seguro | En Railway, sin volumen o con la base fuera de él, el servidor no arranca | Un despliegue sin volumen perdería todo en el siguiente |
| Telegram local vs. producción | El *polling* local no borra un webhook ajeno | Probar en local con el bot de producción lo dejaría mudo sin avisar |
| Caducidades | Bucle de mantenimiento cada 2 s en el propio proceso (y antes de cada comando) | Ofertas y aprobaciones caducan aunque nadie toque la sala; sin cron externo |
| Acceso | Token por operador → cookie HttpOnly `SameSite=strict`; Bearer para scripts; comprobación de `Origin` | Sin cuentas que gestionar todavía; la base de datos solo guarda hashes |
| Autores por Telegram | Cada update entra como comando con autor «personal» o «ciudadano»; el servicio limita qué puede hacer cada uno | La autoridad sigue siendo una: el bot no decide, solo traduce |
| Recepción de Telegram | Webhook con URL pública; *long polling* sin ella | Probar con un móvil real en local sin túneles ni despliegue |
| Entregas | Outbox transaccional (`deliveries`), un mensaje pendiente por chat a la vez, tarjeta editada en su sitio | Ningún mensaje se pierde ni se envía por un cambio que se deshizo; el orden por chat se respeta |
| Escalado | Recordatorio a mitad de plazo y reoferta automática solo dentro de una cadena que abrió un operador | El sistema nunca asigna el primer recurso por su cuenta; solo evita que una tarea se quede parada |
| Posiciones en vivo | En memoria, fuera de SQLite y de la revisión; la sala consulta `/api/live` | Guardarlas haría recargar la sala sin parar y crearía un historial de movimientos de personas que no hace falta |
| Plano | SVG propio con proyección lineal; el 3D es una axonometría por plantas | Sin WebGL ni librerías de mapas, funciona sin internet y en cualquier portátil. Un modelo 3D real no aporta a quien decide y tapa sectores |
| Tiempo de llegada | Dijkstra entre los pasos de zonas contiguas y las escaleras, frenado por la densidad | La línea recta engaña en un estadio: el sector de encima está a dos minutos, no a cinco metros |
| Enviar a quien antes llega | Solo cuando un operador lo pide (botón o casilla al registrar) | Mantiene el principio de que el sistema no asigna por su cuenta |
| Datos dudosos | Un salto se retiene hasta confirmarse; una densidad imposible se marca pero se alerta | Un falso positivo cuesta una comprobación; un falso negativo puede costar una vida |
| Fuente de recintos | OpenStreetMap para arrancar y GeoJSON oficial para operar | OSM no tiene sectores ni plantas; ninguna API pública los ofrece |
