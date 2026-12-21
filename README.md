# ResQval

**Coordinación de incidentes para el puesto de mando de un festival o un estadio.** ResQval recibe avisos, ayuda a asignar al personal adecuado, sigue cada compromiso (aceptado, en camino, en el lugar, resuelto) y deja rastro de los cambios de plan y de las decisiones que exigen aprobación humana. Todo sobre el plano del recinto, en 2D o 3D, con el tiempo de llegada de cada persona y un mapa de calor del público.

> ResQval es la continuación, a título personal, de un proyecto desarrollado en equipo durante el hackathon HackSpain 2026.

> ⚠️ **En desarrollo. No usar con emergencias reales.** No sustituye a los servicios de emergencia ni a los protocolos del recinto.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 0 | Esqueleto: backend, sala web, base de datos con migraciones, Docker y CI | ✅ |
| 1 | Núcleo usable en local: incidentes, personal, asignaciones, aprobaciones y sala en tiempo real | ✅ |
| 2 | Telegram: avisos ciudadanos y personal con botones | ✅ |
| 3 | Despliegue en Railway con volumen y backups | ⏸ listo, en pausa |
| 4 | Plano vivo: 2D/3D, tiempos de llegada, aforo, mapa de calor y alertas | ✅ |
| 5 | Escalado por llamada (manual; voz automática opcional) | — |
| 6 | Triaje con IA, informes post-evento, pases con localizador | — |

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
3. **Registrar un aviso**: pulsa en el plano donde ocurre y elige qué pasa. Dos clics, y quien antes puede llegar recibe la tarea. También con *+ Aviso* o la tecla **N**. El triaje propone categoría, gravedad, riesgo vital, necesidades y zona mientras escribes; puedes corregir cualquier campo.
4. **Cubrir el aviso**: *Enviar a quien antes llega* lo ofrece a la persona libre más rápida con ese rol; o elige tú de la lista, ordenada por tiempo de llegada. La oferta reserva a esa persona y caduca a los 3 min si no responde. En el plano se ve quién va, por dónde anda y cuánto le queda.
5. **Registrar cada hecho por separado**: ha aceptado → en camino (con ETA) → ha llegado → terminado. Si no puede, la necesidad vuelve a quedar sin cubrir.
6. **Acciones graves** (evacuar, parar el espectáculo, pedir ayuda externa, cerrar zona): se proponen y quedan pendientes hasta que dirección las aprueba o veta; caducan si nadie decide.
7. **Corregir y cerrar**: cada cambio pide motivo y queda en el historial. Al cerrar, quien está en el lugar queda como «completada» y el resto se cancela.

## Plano, aforo y mapa de calor

- **Recinto** (dirección): busca un estadio real por su nombre, sube el plano oficial en GeoJSON o usa un ejemplo. Vista cenital por plantas o 3D giratoria.
- **Aforo**: personas por zona, tendencia y punto más lleno. Avisa cuando una zona llega a su límite y, antes, cuando va camino de llegar.
- **Demostración**: *Aforo → Ver una demostración* simula público, personal y una aglomeración, con lecturas repetidas y erróneas incluidas. Siempre rotulado «DATOS SIMULADOS».
- **Carteles QR** por zona: el público avisa con un toque y el aviso llega ya situado; el personal los usa para fichar en su zona.

Formato de los datos, filtros de calidad, límites y privacidad: [docs/INGESTA.md](docs/INGESTA.md).

## Trabajo simultáneo y cortes

Dos operadores pueden trabajar a la vez: si ambos tocan lo mismo, el segundo recibe un aviso de conflicto y ve los datos actualizados, nunca se sobrescribe en silencio. Si el servidor se cae, la sala conserva lo último que sabía, indica «Sin conexión» y se reconecta sola.

## Telegram

1. Crea un bot con [@BotFather](https://t.me/BotFather) (`/newbot`) y copia su token.
2. Ponlo en `backend/.env`: `RESQVAL_TELEGRAM_BOT_TOKEN=<token>`.
3. Arranca el backend. Sin `RESQVAL_PUBLIC_URL` el bot funciona por *long polling*: no hace falta una URL pública, basta con el ordenador conectado a internet. La cabecera de la sala muestra `@tu_bot` en azul cuando está conectado.

**Personal.** En la sala, abre a la persona y pulsa *Invitar por Telegram*. Comparte el enlace `t.me/…?start=…` (caduca en 48 h, un solo uso). Al abrirlo y pulsar *Iniciar* queda vinculada. Desde entonces:

- *Ofrecer* le envía una tarjeta con **✅ Acepto / ❌ No puedo**. La misma tarjeta se va actualizando: ETA de 2, 5 o 10 min → **He llegado** → **Terminado**.
- Tiene 90 s para responder, con un recordatorio a los 45 s. Si no responde o dice *No puedo*, la tarea se ofrece sola a la siguiente persona vinculada y libre con ese rol (primero la que antes llega). Si no queda nadie, la sala lo indica y muestra el teléfono para llamar.
- Si comparte su **ubicación en directo** con el bot, la sala la ve moverse por el plano.
- Lo que escribe durante una tarea llega a la sala como nota; sin tarea, como aviso nuevo. Comandos: `/tarea`, `/disponible`, `/nodisponible`, `/salir`.

**Ciudadanos.** Cualquiera que escriba al bot crea un aviso (máximo 5 por hora). Recibe un acuse y, si no se detecta la zona, botones para elegirla. Puede enviar su ubicación. Lo que escriba en los 10 minutos siguientes amplía el mismo aviso (`/nuevo` para empezar otro). Se le avisa cuando hay personal asignado y cuando se cierra.

Cada mensaje se guarda en la misma transacción que el cambio que lo provoca y se entrega con reintentos. Si Telegram falla, la sala lo muestra («no se pudo entregar») y pide confirmar por teléfono.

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

En producción (`RESQVAL_ENV=production`, el valor de la imagen) el arranque falla si no hay operadores configurados, la cookie de sesión es `Secure` y `/docs` está desactivado. El contenedor arranca como root solo para dar `/data` al usuario sin privilegios y la aplicación corre como ese usuario.

## Despliegue y copias de seguridad

- Railway: [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md).
- Copias automáticas cada hora en `/data/backups`. Dirección las gestiona desde la sala (botón **Copias**: crear, descargar, subir y restaurar).
- Si algo va mal: [docs/RESTAURAR.md](docs/RESTAURAR.md).

## Licencia

Copyright © 2026 Aibo Ni. **Todos los derechos reservados.** El código es público solo para consulta; ver [LICENSE](LICENSE).
