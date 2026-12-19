"""Aplicación FastAPI: API, salud y sala web (build estático del frontend)."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from resqval import __version__
from resqval.config import Settings, get_settings
from resqval.db import connect, migrate, schema_version

# Prefijos que nunca deben caer en la página de la sala.
RESERVED_PREFIXES = ("api", "healthz", "docs", "redoc", "openapi.json", "assets")


class Database:
    """Conexión única protegida por un candado: el MVP tiene un único proceso escritor."""

    def __init__(self, path: Path | str) -> None:
        self.conn: sqlite3.Connection = connect(path)
        self.lock = threading.Lock()
        with self.lock:
            migrate(self.conn)

    def close(self) -> None:
        with self.lock:
            self.conn.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.db = Database(settings.db_path)
        try:
            yield
        finally:
            app.state.db.close()

    app = FastAPI(
        title="ResQval",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if settings.env != "production" else None,
        redoc_url=None,
    )
    app.state.settings = settings

    @app.get("/healthz", tags=["sistema"])
    def healthz(request: Request) -> JSONResponse:
        """Comprueba que el proceso responde y que la base de datos es legible."""
        db: Database = request.app.state.db
        try:
            with db.lock:
                db.conn.execute("SELECT 1").fetchone()
                version = schema_version(db.conn)
        except sqlite3.Error:
            return JSONResponse({"ok": False, "database": "unavailable"}, status_code=503)
        return JSONResponse({"ok": True, "database": "ok", "schema": version})

    @app.get("/api/version", tags=["sistema"])
    def version() -> dict[str, str]:
        return {"name": "resqval", "version": __version__, "env": settings.env}

    _mount_frontend(app, settings.static_dir)
    return app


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
