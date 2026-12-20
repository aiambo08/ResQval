"""Copias de seguridad de SQLite: creación consistente, validación, rotación e inspección.

Las copias se hacen con la API de backup de SQLite (consistente aunque haya escrituras en
curso), se verifican con `PRAGMA quick_check` y se guardan como ficheros autónomos (sin WAL)
en la carpeta `backups` junto a la base. El nombre codifica la hora (UTC) y el motivo:
`resqval-20261220T213000Z-auto.sqlite`.
"""

from __future__ import annotations

import calendar
import logging
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from resqval.domain import DomainError

log = logging.getLogger("resqval.backup")

NAME = re.compile(r"^resqval-(\d{8}T\d{6}Z)(?:-(\d+))?-([a-z0-9-]{1,30})\.sqlite$")
REASONS = {
    "auto": "Automática",
    "manual": "Manual",
    "antes-de-migrar": "Antes de actualizar la base",
    "antes-de-restaurar": "Antes de restaurar",
    "subida": "Subida desde fuera",
}
# Rotación: todas las automáticas de las últimas KEEP_RECENT; de las anteriores, una por día
# durante KEEP_DAYS. Las demás (manuales, de seguridad, subidas) se guardan KEEP_DAYS días y,
# como mínimo, las KEEP_OTHER más recientes de cada motivo.
KEEP_RECENT = 48
KEEP_DAYS = 30
KEEP_OTHER = 10
SQLITE_HEADER = b"SQLite format 3\x00"


@dataclass(frozen=True)
class BackupFile:
    name: str
    path: Path
    created_at: float
    reason: str
    size: int


def backup_name(now: float, reason: str, seq: int = 0) -> str:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
    suffix = f"-{seq}" if seq else ""
    return f"resqval-{stamp}{suffix}-{reason}.sqlite"


def parse_name(name: str) -> tuple[float, str] | None:
    match = NAME.match(name)
    if not match:
        return None
    created = calendar.timegm(time.strptime(match.group(1), "%Y%m%dT%H%M%SZ"))
    return float(created), match.group(3)


def list_backups(directory: Path) -> list[BackupFile]:
    if not directory.is_dir():
        return []
    found: list[BackupFile] = []
    for path in directory.iterdir():
        parsed = parse_name(path.name)
        if parsed is None or not path.is_file():
            continue
        found.append(BackupFile(path.name, path, parsed[0], parsed[1], path.stat().st_size))
    found.sort(key=lambda b: b.name, reverse=True)
    return found


def resolve(directory: Path, name: str) -> Path:
    """Ruta de una copia por su nombre; nunca sale de la carpeta (nada de `../`)."""
    if not NAME.match(name):
        raise DomainError("not_found", "No existe esa copia.", 404)
    path = directory / name
    if not path.is_file():
        raise DomainError("not_found", "No existe esa copia.", 404)
    return path


def write_backup(conn: sqlite3.Connection, directory: Path, now: float, reason: str) -> Path:
    """Copia consistente de `conn` (quien llama debe impedir escrituras concurrentes)."""
    directory.mkdir(parents=True, exist_ok=True)
    seq = 0
    while (final := directory / backup_name(now, reason, seq)).exists():
        seq += 1
    tmp = final.with_name(final.name + ".tmp")
    tmp.unlink(missing_ok=True)
    dest = sqlite3.connect(tmp)
    try:
        conn.backup(dest)
        # Fichero autónomo: sin WAL, se puede abrir en solo lectura o copiar tal cual.
        dest.execute("PRAGMA journal_mode = DELETE")
        status = dest.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        dest.close()
    if status != "ok":
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"La copia no pasó la verificación de integridad: {status}")
    os.replace(tmp, final)
    return final


@dataclass(frozen=True)
class Summary:
    schema: int
    incidents: int
    actors: int
    last_event_at: float | None


def inspect(path: Path, *, max_schema: int) -> Summary:
    """Valida que el fichero sea una base de ResQval utilizable y resume su contenido."""
    with path.open("rb") as fh:
        if fh.read(16) != SQLITE_HEADER:
            raise DomainError("invalid_backup", "El fichero no es una base de datos SQLite.")
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise DomainError("invalid_backup", f"No se puede abrir la copia: {exc}") from None
    try:
        status = conn.execute("PRAGMA quick_check").fetchone()[0]
        if status != "ok":
            raise DomainError("invalid_backup", f"La copia está dañada: {status}")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"schema_migrations", "incidents", "actors", "events"} <= tables:
            raise DomainError("invalid_backup", "El fichero no es una copia de ResQval.")
        schema = int(conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0])
        if schema > max_schema:
            raise DomainError(
                "invalid_backup",
                f"La copia es de una versión más nueva de ResQval (esquema {schema}).",
            )
        incidents = conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
        actors = conn.execute("SELECT COUNT(*) FROM actors").fetchone()[0]
        last = conn.execute("SELECT MAX(at) FROM events").fetchone()[0]
    except sqlite3.Error as exc:
        raise DomainError("invalid_backup", f"No se puede leer la copia: {exc}") from None
    finally:
        conn.close()
    return Summary(schema, incidents, actors, last)


def prune(directory: Path, now: float) -> list[str]:
    """Aplica la rotación. Devuelve los nombres borrados."""
    keep: set[str] = set()
    backups = list_backups(directory)  # de más reciente a más antigua
    autos = [b for b in backups if b.reason == "auto"]
    keep.update(b.name for b in autos[:KEEP_RECENT])
    days: set[str] = set()
    for b in autos:
        day = time.strftime("%Y%m%d", time.gmtime(b.created_at))
        if now - b.created_at <= KEEP_DAYS * 86400 and day not in days:
            days.add(day)
            keep.add(b.name)
    others: dict[str, int] = {}
    for b in backups:
        if b.reason == "auto":
            continue
        others[b.reason] = others.get(b.reason, 0) + 1
        if others[b.reason] <= KEEP_OTHER or now - b.created_at <= KEEP_DAYS * 86400:
            keep.add(b.name)
    removed = []
    for b in backups:
        if b.name not in keep:
            b.path.unlink(missing_ok=True)
            removed.append(b.name)
    return removed


RESTORED_MARKER = ".restaurada-al-arrancar"
LATEST = "ultima"


def _latest_valid(directory: Path, max_schema: int) -> tuple[Path, Summary]:
    for candidate in list_backups(directory):
        try:
            return candidate.path, inspect(candidate.path, max_schema=max_schema)
        except DomainError as exc:
            log.warning("Copia %s descartada: %s", candidate.name, exc.message)
    raise DomainError("not_found", "No hay ninguna copia válida.", 404)


def clear_restore_marker(directory: Path) -> None:
    """Arranque normal (sin la variable): la próxima restauración en frío vuelve a funcionar."""
    (directory / RESTORED_MARKER).unlink(missing_ok=True)


def restore_on_start(db_path: Path, directory: Path, name: str, *, max_schema: int) -> bool:
    """Restauración en frío (con el servidor parado): para cuando la base no deja arrancar.

    La base actual no se borra: sus ficheros se mueven tal cual a `rescate-<hora>/` dentro de
    la carpeta de copias. Una marca evita repetir la restauración en cada reinicio mientras
    la variable siga puesta. `name` puede ser `ultima`: la copia válida más reciente.
    Devuelve si restauró.
    """
    marker = directory / RESTORED_MARKER
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == name:
        log.warning(
            "RESQVAL_RESTORE_FROM=%s ya se restauró en un arranque anterior: no se repite. "
            "Quita la variable.",
            name,
        )
        return False
    if name == LATEST:
        source, summary = _latest_valid(directory, max_schema)
    else:
        source = resolve(directory, name)
        summary = inspect(source, max_schema=max_schema)
    now = time.time()
    rescue = directory / f"rescate-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(now))}"
    moved = []
    for suffix in ("", "-wal", "-shm", "-journal"):
        current = Path(f"{db_path}{suffix}")
        if current.exists():
            rescue.mkdir(parents=True, exist_ok=True)
            os.replace(current, rescue / current.name)
            moved.append(current.name)
    tmp = Path(f"{db_path}.restaurando")
    shutil.copyfile(source, tmp)
    conn = sqlite3.connect(tmp)
    try:
        # Lo pendiente de enviar en la copia es de otro momento: no se envía.
        has_outbox = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deliveries'"
        ).fetchone()
        if has_outbox:
            conn.execute("UPDATE deliveries SET status = 'superseded' WHERE status = 'pending'")
            conn.commit()
    finally:
        conn.close()
    os.replace(tmp, db_path)
    marker.write_text(name, encoding="utf-8")
    log.warning(
        "Restaurada al arrancar la copia %s (%d avisos, %d personas). Base anterior en %s",
        source.name,
        summary.incidents,
        summary.actors,
        rescue.name if moved else "(no había)",
    )
    return True
