# ResQval

**Coordinación de incidentes para el puesto de mando de un festival.** ResQval recibe avisos, ayuda a asignar al personal adecuado, sigue cada compromiso (aceptado, en camino, en el lugar, resuelto) y deja rastro de los cambios de plan y de las decisiones que exigen aprobación humana.

> ResQval es la continuación, a título personal, de un proyecto desarrollado en equipo durante el hackathon HackSpain 2026.

> ⚠️ **En desarrollo. No usar con emergencias reales.** No sustituye a los servicios de emergencia ni a los protocolos del recinto.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 0 | Esqueleto: backend, sala web, base de datos con migraciones, Docker y CI | ✅ |
| 1 | Núcleo usable en local: incidentes, personal, asignaciones, aprobaciones y sala en tiempo real | ⏳ |
| 2 | Telegram: avisos ciudadanos y personal con botones | — |
| 3 | Despliegue en Railway con volumen y backups | — |
| 4 | Escalado por llamada (manual; voz automática opcional) | — |
| 5 | Triaje con IA, plano del recinto, informes post-evento | — |

Detalle en [docs/ROADMAP.md](docs/ROADMAP.md) y arquitectura en [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md).

## Arquitectura

```
 Ciudadano / Personal ──Telegram──►┐
                                   │  FastAPI (Python 3.13)
 Operadores ──navegador──► sala ◄──┤  · única autoridad del estado
              (React + Vite, servida  · SQLite (WAL) con migraciones
               por el propio backend) · SSE para tiempo real
                                   └► Railway: 1 servicio + volumen /data
```

## Desarrollo local

Requisitos: Python 3.13 con [uv](https://docs.astral.sh/uv/) y Node 24.

```sh
# Backend (http://127.0.0.1:8000, documentación de la API en /docs)
cd backend
uv sync
uv run resqval

# Sala con recarga en caliente (http://localhost:5173), en otra terminal
cd frontend
npm install
npm run dev
```

Vite reenvía `/api` y `/healthz` al backend. Para servir la sala compilada desde el backend:

```sh
cd frontend && npm run build
cd ../backend && RESQVAL_STATIC_DIR=../frontend/dist uv run resqval
```

La configuración se lee de variables `RESQVAL_*` o de `backend/.env` (ver [.env.example](.env.example)).

## Pruebas

```sh
cd backend  && uv run pytest && uv run ruff check . && uv run ruff format --check .
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
```

La CI (GitHub Actions) ejecuta todo lo anterior, construye la imagen Docker y comprueba `/healthz`.

## Docker

```sh
docker build -t resqval .
docker run -p 8000:8000 -v resqval-data:/data resqval
```

## Licencia

Copyright © 2026 Aibo Ni. **Todos los derechos reservados.** El código es público solo para consulta; ver [LICENSE](LICENSE).
