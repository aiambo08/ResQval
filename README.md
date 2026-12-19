# ResQval

**Coordinación de incidentes para el puesto de mando de un festival.** ResQval recibe avisos, ayuda a asignar al personal adecuado, sigue cada compromiso (aceptado, en camino, en el lugar, resuelto) y deja rastro de los cambios de plan y de las decisiones que exigen aprobación humana.

> ResQval es la continuación, a título personal, de un proyecto desarrollado en equipo durante el hackathon HackSpain 2026.

> ⚠️ **En desarrollo. No usar con emergencias reales.** No sustituye a los servicios de emergencia ni a los protocolos del recinto.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 0 | Esqueleto: backend, sala web, base de datos con migraciones, Docker y CI | ✅ |
| 1 | Núcleo usable en local: incidentes, personal, asignaciones, aprobaciones y sala en tiempo real | ✅ |
| 2 | Telegram: avisos ciudadanos y personal con botones | ⏳ |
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
uv run resqval          # sin operadores configurados, muestra en el log un token temporal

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

La configuración se lee de variables `RESQVAL_*` o de `backend/.env` (ver [.env.example](.env.example)). Para varios operadores:

```sh
RESQVAL_OPERATORS="Ana:director:<token-largo>;Luis:operador:<otro-token>"
```

## Uso de la sala

1. **Entrar** con la credencial de operador. Solo el rol `director` aprueba acciones graves.
2. **Dar de alta al personal** de turno (*+ Alta*): nombre o indicativo, roles (sanitario, seguridad, bomberos, técnico, staff) y zona habitual.
3. **Registrar un aviso** (*+ Aviso* o tecla **N**). El triaje propone categoría, gravedad, riesgo vital, necesidades y zona mientras escribes; puedes corregir cualquier campo.
4. **Cubrir el aviso**: la sala muestra cuánta gente falta y quién está libre con ese rol (primero quien está en la zona). *Ofrecer* reserva a esa persona; la oferta caduca a los 3 min si no responde.
5. **Registrar cada hecho por separado**: ha aceptado → en camino (con ETA) → ha llegado → terminado. Si no puede, la necesidad vuelve a quedar sin cubrir.
6. **Acciones graves** (evacuar, parar el espectáculo, pedir ayuda externa, cerrar zona): se proponen y quedan pendientes hasta que dirección las aprueba o veta; caducan si nadie decide.
7. **Corregir y cerrar**: cada cambio pide motivo y queda en el historial. Al cerrar, quien está en el lugar queda como «completada» y el resto se cancela.

Dos operadores pueden trabajar a la vez: si ambos tocan lo mismo, el segundo recibe un aviso de conflicto y ve los datos actualizados, nunca se sobrescribe en silencio. Si el servidor se cae, la sala conserva lo último que sabía, indica «Sin conexión» y se reconecta sola.

## Pruebas

```sh
cd backend  && uv run pytest && uv run ruff check . && uv run ruff format --check .
cd frontend && npm run typecheck && npm run lint && npm test && npm run build
```

Los tipos TypeScript de la API se generan del backend: tras cambiar un modelo, ejecuta `npm run gen:api` en `frontend/`. La CI falla si no están al día.

La CI (GitHub Actions) ejecuta todo lo anterior, construye la imagen Docker y comprueba `/healthz`.

## Docker

```sh
docker build -t resqval .
docker run -p 8000:8000 -v resqval-data:/data -e RESQVAL_OPERATORS="Ana:director:<token>" resqval
```

En producción (`RESQVAL_ENV=production`, el valor de la imagen) el arranque falla si no hay operadores configurados, la cookie de sesión es `Secure` y `/docs` está desactivado.

## Licencia

Copyright © 2026 Aibo Ni. **Todos los derechos reservados.** El código es público solo para consulta; ver [LICENSE](LICENSE).
