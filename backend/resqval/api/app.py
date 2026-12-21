"""Aplicación FastAPI: API, tiempo real (SSE), salud y sala web (build estático)."""

from __future__ import annotations

import asyncio
import contextlib
import csv
import hmac
import io
import json
import logging
import secrets
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from resqval import __version__, osm, venue_build
from resqval import backup as bk
from resqval.auth import COOKIE_NAME, Operator, find_operator, invalid_credentials, parse_operators
from resqval.bot import Bot
from resqval.commands import Command, CommandResult
from resqval.config import Settings, get_settings
from resqval.db import available_migrations
from resqval.domain import DomainError
from resqval.festival import Festival, VenueOut, load_festival
from resqval.schemas import (
    BackupOut,
    CandidateOut,
    DemoIn,
    ErrorOut,
    IngestIn,
    IngestOut,
    LiveOut,
    LoginIn,
    RestoreOut,
    SessionOut,
    StateOut,
    TelegramOut,
    TriageIn,
    TriagePreview,
    VenueSourceIn,
)
from resqval.service import Service
from resqval.worker import WEBHOOK_PATH, TelegramRuntime

log = logging.getLogger("resqval")

# Prefijos que nunca deben caer en la página de la sala.
RESERVED_PREFIXES = ("api", "healthz", "docs", "redoc", "openapi.json", "assets")
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
MAINTENANCE_SECONDS = 2.0
STREAM_POLL_SECONDS = 0.5
STREAM_KEEPALIVE_SECONDS = 15.0
MAX_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_INGEST_BYTES = 4 * 1024 * 1024
SIMULATION_SECONDS = 1.0

ERRORS = {401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 409: {"model": ErrorOut}}


# ---------------------------------------------------------------------- dependencias
# A nivel de módulo: con `from __future__ import annotations`, FastAPI resuelve los tipos
# en los globales del módulo.


def service_dep(request: Request) -> Service:
    return request.app.state.service


def operator_dep(request: Request, service: Annotated[Service, Depends(service_dep)]) -> Operator:
    operator = _authenticate(request, service, request.app.state.operators)
    if operator is None:
        raise DomainError("unauthenticated", "Inicia sesión para continuar.", 401)
    if request.method in UNSAFE_METHODS:
        _check_origin(request)
    return operator


ServiceDep = Annotated[Service, Depends(service_dep)]
OperatorDep = Annotated[Operator, Depends(operator_dep)]


def create_app(settings: Settings | None = None, *, background: bool = True) -> FastAPI:
    """`background=False` (tests, exportar el esquema): sin mantenimiento ni Telegram activo."""
    settings = settings or get_settings()
    operators = parse_operators(settings)
    secure_cookie = settings.env == "production"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if name := settings.restore_from.strip():
            try:
                bk.restore_on_start(
                    Path(settings.db_path),
                    settings.backup_dir,
                    name,
                    max_schema=max(v for v, _, _ in available_migrations()),
                )
            except DomainError as exc:
                raise RuntimeError(f"RESQVAL_RESTORE_FROM={name}: {exc}") from None
        else:
            bk.clear_restore_marker(settings.backup_dir)
        service = Service(
            settings.db_path, load_festival(settings.festival_path), backup_dir=settings.backup_dir
        )
        service.demo_allowed = settings.demo_allowed
        bot = Bot(service)
        app.state.service = service
        app.state.bot = bot
        if settings.telegram_enabled:
            mode = "webhook" if settings.public_url else "polling"
            service.telegram = TelegramOut(enabled=True, mode=mode)
        task = (
            asyncio.create_task(_maintenance_loop(service, settings.backup_interval_minutes * 60))
            if background
            else None
        )
        demo = asyncio.create_task(_simulation_loop(service)) if background else None
        runtime = None
        if background and settings.telegram_enabled:
            runtime = TelegramRuntime(settings, service, bot)
            runtime.start()
        try:
            yield
        finally:
            if runtime:
                await runtime.stop()
            for running in filter(None, (task, demo)):
                running.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await running
            service.close()

    app = FastAPI(
        title="ResQval",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.env != "production" else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.operators = operators

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            {"ok": False, "error": exc.code, "message": exc.message}, status_code=exc.status
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ())[1:])
        message = (
            f"Dato no válido en «{where}»: {first.get('msg', '')}"
            if where
            else "Petición no válida."
        )
        return JSONResponse(
            {"ok": False, "error": "invalid_request", "message": message}, status_code=422
        )

    # ------------------------------------------------------------------ sistema

    @app.get("/healthz", tags=["sistema"])
    def healthz(service: ServiceDep) -> JSONResponse:
        """Comprueba que el proceso responde y que la base de datos es legible."""
        try:
            schema = service.ping()
        except sqlite3.Error:
            return JSONResponse({"ok": False, "database": "unavailable"}, status_code=503)
        return JSONResponse({"ok": True, "database": "ok", "schema": schema})

    @app.get("/api/version", tags=["sistema"])
    def version() -> dict[str, str]:
        return {"name": "resqval", "version": __version__, "env": settings.env}

    # ------------------------------------------------------------------ sesión

    @app.post("/api/session", tags=["sesión"], responses=ERRORS)
    def login(
        body: LoginIn, request: Request, response: Response, service: ServiceDep
    ) -> SessionOut:
        _check_origin(request)
        operator = find_operator(operators, body.token.strip())
        if operator is None:
            raise invalid_credentials()
        session = secrets.token_urlsafe(32)
        service.create_session(operator, session, settings.session_hours)
        response.set_cookie(
            COOKIE_NAME,
            session,
            max_age=settings.session_hours * 3600,
            httponly=True,
            secure=secure_cookie,
            samesite="strict",
            path="/",
        )
        log.info("Sesión iniciada: %s", operator.name)
        return SessionOut(operator_id=operator.id, name=operator.name, role=operator.role)

    @app.get("/api/session", tags=["sesión"], responses=ERRORS)
    def session(operator: OperatorDep) -> SessionOut:
        return SessionOut(operator_id=operator.id, name=operator.name, role=operator.role)

    @app.delete("/api/session", tags=["sesión"], status_code=204)
    def logout(request: Request, service: ServiceDep) -> Response:
        _check_origin(request)
        token = request.cookies.get(COOKIE_NAME)
        if token:
            service.delete_session(token)
        response = Response(status_code=204)
        response.delete_cookie(COOKIE_NAME, path="/", secure=secure_cookie, samesite="strict")
        return response

    # ------------------------------------------------------------------ operación

    @app.get("/api/state", tags=["operación"], responses=ERRORS)
    def state(_: OperatorDep, service: ServiceDep) -> StateOut:
        return service.snapshot()

    @app.post("/api/commands", tags=["operación"], responses={**ERRORS, 422: {"model": ErrorOut}})
    def command(cmd: Command, operator: OperatorDep, service: ServiceDep) -> CommandResult:
        return service.execute(cmd, operator)

    @app.post("/api/triage", tags=["operación"], responses=ERRORS)
    def triage_preview(body: TriageIn, _: OperatorDep, service: ServiceDep) -> TriagePreview:
        """Propuesta del triaje para un texto, sin crear nada (vista previa en la sala)."""
        return service.preview_triage(body.text)

    @app.get("/api/incidents/{incident_id}/candidates", tags=["operación"], responses=ERRORS)
    def candidates(incident_id: int, _: OperatorDep, service: ServiceDep) -> list[CandidateOut]:
        return service.candidates(incident_id)

    @app.get("/api/stream", tags=["operación"], responses=ERRORS)
    async def stream(request: Request, _: OperatorDep, service: ServiceDep) -> StreamingResponse:
        """SSE: emite `revision` cada vez que cambia el estado; la sala recarga /api/state."""
        token = request.cookies.get(COOKIE_NAME)

        async def events() -> AsyncIterator[str]:
            sent = -1
            idle = 0.0
            checked = 0.0
            yield "retry: 2000\n\n"
            while not await request.is_disconnected():
                if service.revision != sent:
                    sent = service.revision
                    idle = 0.0
                    yield f"event: revision\ndata: {sent}\n\n"
                elif idle >= STREAM_KEEPALIVE_SECONDS:
                    idle = 0.0
                    yield ": keepalive\n\n"
                if token and checked >= 30:
                    checked = 0.0
                    valid = await run_in_threadpool(service.session_operator_id, token)
                    if valid is None:
                        yield "event: logout\ndata: expired\n\n"
                        return
                await asyncio.sleep(STREAM_POLL_SECONDS)
                idle += STREAM_POLL_SECONDS
                checked += STREAM_POLL_SECONDS

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/live", tags=["plano"], responses=ERRORS)
    def live(_: OperatorDep, service: ServiceDep) -> LiveOut:
        """Público, personal en el plano y alertas. La sala lo consulta cada 2 s."""
        return service.live()

    # ------------------------------------------------------------------ recinto

    def director(operator: Operator) -> Operator:
        if not operator.is_director:
            raise DomainError("director_required", "Solo dirección puede hacer eso.", 403)
        return operator

    @app.get("/api/venue", tags=["plano"], responses=ERRORS)
    def venue(_: OperatorDep, service: ServiceDep) -> VenueOut:
        return VenueOut.of(service.festival)

    @app.put("/api/venue", tags=["plano"], responses=ERRORS)
    def set_venue(body: Festival, operator: OperatorDep, service: ServiceDep) -> VenueOut:
        service.set_venue(body, director(operator))
        return VenueOut.of(service.festival)

    @app.post("/api/venue/preview", tags=["plano"], responses=ERRORS)
    async def preview_venue(body: VenueSourceIn, operator: OperatorDep) -> VenueOut:
        """Interpreta un origen (ejemplo, fichero u OpenStreetMap) sin aplicar nada."""
        director(operator)
        if body.source == "sample":
            sample = venue_build.sample_stadium if body.sample == "estadio" else load_festival
            return VenueOut.of(await run_in_threadpool(sample))
        if body.source == "file":
            parsed = await run_in_threadpool(venue_build.parse_venue, body.data, body.name)
            return VenueOut.of(parsed)
        if body.osm is None:
            raise DomainError("invalid_venue", "Falta el recinto de OpenStreetMap.")
        place = body.osm
        elements = await osm.fetch_elements(place.bounds)
        stadium = await run_in_threadpool(
            lambda: venue_build.stadium_from_osm(
                elements, place.osm_type, place.osm_id, tiers=body.tiers, sectors=body.sectors
            )
        )
        return VenueOut.of(stadium)

    @app.get("/api/venue/search", tags=["plano"], responses=ERRORS)
    async def search_venue(
        q: Annotated[str, Query(min_length=3, max_length=100)], operator: OperatorDep
    ) -> list[osm.OsmPlace]:
        """Busca un estadio o recinto por su nombre en OpenStreetMap."""
        director(operator)
        return await osm.search(q)

    # ------------------------------------------------------------------ datos en vivo

    @app.post("/api/ingest/positions", tags=["ingesta"], responses=ERRORS)
    async def ingest(request: Request, service: ServiceDep) -> IngestOut:
        """Lecturas de pases o sensores: `{"readings": [{"id", "t", "lat", "lon", …}]}`.

        Autenticación propia (`Authorization: Bearer <RESQVAL_INGEST_TOKEN>`): la pasarela de
        sensores no es un operador y no puede hacer nada más. Ver docs/INGESTA.md.
        """
        if not settings.ingest_token:
            raise DomainError("ingest_disabled", "La ingesta no está activada.", 404)
        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(token.encode(), settings.ingest_token.encode()):
            raise DomainError("unauthenticated", "Token de ingesta incorrecto.", 401)
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > MAX_INGEST_BYTES:
                raise DomainError("too_large", "El lote supera 4 MB: divídelo.", 413)

        def process() -> dict[str, int]:
            try:
                batch = IngestIn.model_validate(json.loads(raw))
            except ValueError:
                raise DomainError(
                    "invalid_request", "Se espera {readings: […]}, con 10 000 como máximo."
                ) from None
            return service.crowd.ingest(batch.readings)

        return IngestOut(result=await run_in_threadpool(process))

    @app.post("/api/demo", tags=["plano"], responses=ERRORS, status_code=204)
    def demo(body: DemoIn, operator: OperatorDep, service: ServiceDep) -> Response:
        """Arranca o para el público simulado (solo si la demostración está permitida)."""
        director(operator)
        if body.running:
            service.start_simulation(body.people)
        else:
            service.stop_simulation()
        return Response(status_code=204)

    @app.get("/api/occupancy.csv", tags=["plano"], responses=ERRORS)
    def occupancy(_: OperatorDep, service: ServiceDep) -> Response:
        """Aforo por zona y minuto, para analizarlo después del evento."""
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["hora_utc", "zona_id", "zona", "personas", "densidad_pico_m2"])
        for at, zone_id, name, people, peak in service.occupancy_rows():
            # Una hoja de cálculo ejecutaría como fórmula un nombre que empiece por «=».
            safe = f"'{name}" if name[:1] in "=+-@" else name
            when = datetime.fromtimestamp(at, UTC).isoformat()
            writer.writerow([when, zone_id, safe, people, peak])
        return Response(
            "\ufeff" + out.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="aforo.csv"'},
        )

    # ------------------------------------------------------------------ copias de seguridad

    def backup_out(b: bk.BackupFile) -> BackupOut:
        return BackupOut(
            name=b.name,
            created_at=b.created_at,
            reason=b.reason,
            reason_label=bk.REASONS.get(b.reason, b.reason),
            size=b.size,
        )

    @app.get("/api/backups", tags=["copias"], responses=ERRORS)
    def list_backups(operator: OperatorDep, service: ServiceDep) -> list[BackupOut]:
        director(operator)
        return [backup_out(b) for b in service.list_backups()]

    @app.post("/api/backups", tags=["copias"], responses=ERRORS)
    def create_backup(operator: OperatorDep, service: ServiceDep) -> BackupOut:
        director(operator)
        return backup_out(service.create_backup("manual"))

    @app.get("/api/backups/{name}", tags=["copias"], responses=ERRORS)
    def download_backup(name: str, operator: OperatorDep, service: ServiceDep) -> FileResponse:
        director(operator)
        return FileResponse(
            service.backup_path(name),
            media_type="application/vnd.sqlite3",
            filename=name,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/backups/upload", tags=["copias"], responses=ERRORS)
    async def upload_backup(
        request: Request, operator: OperatorDep, service: ServiceDep
    ) -> BackupOut:
        """Sube un fichero .sqlite (cuerpo binario) como copia. No restaura nada todavía."""
        director(operator)
        if service.backup_dir is None:
            raise DomainError("backups_disabled", "Esta instalación no guarda copias.", 409)
        service.backup_dir.mkdir(parents=True, exist_ok=True)
        tmp = service.backup_dir / f"subida-{secrets.token_hex(8)}.part"
        size = 0
        try:
            with tmp.open("wb") as fh:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise DomainError("too_large", "El fichero supera 512 MB.", 413)
                    fh.write(chunk)
            if size == 0:
                raise DomainError("invalid_backup", "El fichero está vacío.")
            return backup_out(await run_in_threadpool(service.import_backup, tmp))
        finally:
            tmp.unlink(missing_ok=True)

    @app.post("/api/backups/{name}/restore", tags=["copias"], responses=ERRORS)
    def restore_backup(name: str, operator: OperatorDep, service: ServiceDep) -> RestoreOut:
        director(operator)
        previous, summary = service.restore_backup(name, operator)
        return RestoreOut(
            restored=name,
            previous_state_backup=previous,
            incidents=summary.incidents,
            actors=summary.actors,
            last_event_at=summary.last_event_at,
        )

    # ------------------------------------------------------------------ Telegram

    @app.post(WEBHOOK_PATH, include_in_schema=False)
    async def telegram_webhook(request: Request) -> JSONResponse:
        """Updates de Telegram. Solo se aceptan con el secreto registrado en setWebhook."""
        if not settings.telegram_enabled:
            raise DomainError("not_found", "Telegram no está activado.", 404)
        secret = request.headers.get("x-telegram-bot-api-secret-token", "")
        if not hmac.compare_digest(secret.encode(), settings.telegram_webhook_secret.encode()):
            raise DomainError("forbidden", "Secreto del webhook incorrecto.", 403)
        try:
            update = await request.json()
        except ValueError:
            return JSONResponse({})
        if not isinstance(update, dict):
            return JSONResponse({})
        answer = await run_in_threadpool(request.app.state.bot.handle_safe, update)
        if answer is None:
            return JSONResponse({})
        # Telegram admite responder al webhook con una llamada: ahorra una petición.
        return JSONResponse(
            {
                "method": "answerCallbackQuery",
                "callback_query_id": answer.callback_id,
                "text": answer.text,
            }
        )

    @app.api_route(
        "/api/{rest:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse(
            {"ok": False, "error": "not_found", "message": f"Ruta /api/{rest} desconocida."},
            status_code=404,
        )

    _mount_frontend(app, settings.static_dir)
    return app


async def _maintenance_loop(service: Service, backup_interval: float) -> None:
    """Caduca ofertas y propuestas vencidas aunque nadie envíe comandos; copias periódicas."""
    while True:
        await asyncio.sleep(MAINTENANCE_SECONDS)
        try:
            await run_in_threadpool(service.maintain)
        except Exception:  # noqa: BLE001 — el bucle no debe morir por un fallo puntual
            log.exception("Fallo en el mantenimiento periódico")
        try:
            await run_in_threadpool(service.record_occupancy)
        except Exception:  # noqa: BLE001
            log.exception("Fallo al guardar el aforo")
        try:
            await run_in_threadpool(service.backup_if_due, backup_interval)
        except Exception:  # noqa: BLE001
            log.exception("Fallo en la copia de seguridad periódica")


async def _simulation_loop(service: Service) -> None:
    while True:
        await asyncio.sleep(SIMULATION_SECONDS)
        if service.simulator is None:
            continue
        try:
            await run_in_threadpool(service.simulate)
        except Exception:  # noqa: BLE001
            log.exception("Fallo en la simulación: se detiene")
            service.stop_simulation()


def _authenticate(request: Request, service: Service, operators: list[Operator]) -> Operator | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return find_operator(operators, header[7:].strip())
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    operator_id = service.session_operator_id(token)
    return next((op for op in operators if op.id == operator_id), None)


def _check_origin(request: Request) -> None:
    """Defensa CSRF: si el navegador declara Origin, debe ser el mismo host."""
    origin = request.headers.get("origin")
    if not origin:
        return
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    if urlsplit(origin).netloc != host:
        raise DomainError("bad_origin", "Origen de la petición no permitido.", 403)


def _mount_frontend(app: FastAPI, static_dir: Path | None) -> None:
    """Sirve el build de Vite: /assets como ficheros y el resto como SPA (index.html)."""
    if static_dir is None:
        return
    root = Path(static_dir).resolve()
    index = root / "index.html"
    if not index.is_file():
        return
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        first = path.split("/", 1)[0]
        if first in RESERVED_PREFIXES:
            raise HTTPException(status_code=404)
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
