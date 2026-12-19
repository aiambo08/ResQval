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
    festival.py           recinto y zonas (JSON; hay uno de ejemplo en data/)
    auth.py               operadores, roles y sesiones
    commands.py           comandos de escritura (pydantic, discriminados por `type`)
    service.py            única autoridad: aplica cada comando en una transacción
    schemas.py            modelos de lectura (estado de la sala)
    api/app.py            rutas, /healthz, SSE y servicio de la sala (SPA)
    channels/             (fase 2) telegram.py, fake.py; (fase 4) voz opcional
    worker.py             (fase 2) outbox: entregas con reintentos
frontend/                 React · Vite · TypeScript · TanStack Query · Tailwind
  src/api/                tipos generados desde el OpenAPI del backend
  src/hooks/live.ts       estado en vivo (SSE → recarga) y envío de comandos
  src/components/         cola, detalle, personal, decisiones graves, registro
Dockerfile                multi-etapa: build de Node → imagen Python que sirve todo
railway.toml              1 servicio, healthcheck /healthz, volumen en /data
```

## Flujo de datos (objetivo de la fase 2)

```
Telegram ──webhook──► POST /api/telegram/webhook ──► comando ──► dominio ──► SQLite
                                                                   │
                                                           eventos + outbox
                                                                   │
                          SSE /api/stream ◄── revisión ────────────┤
                          (la sala invalida sus consultas)         ▼
                                                     worker ──► Telegram (ofertas, avisos)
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
| Hosting | Railway: 1 réplica + volumen | SQLite admite un único escritor |
| Caducidades | Bucle de mantenimiento cada 2 s en el propio proceso (y antes de cada comando) | Ofertas y aprobaciones caducan aunque nadie toque la sala; sin cron externo |
| Acceso | Token por operador → cookie HttpOnly `SameSite=strict`; Bearer para scripts; comprobación de `Origin` | Sin cuentas que gestionar todavía; la base de datos solo guarda hashes |
