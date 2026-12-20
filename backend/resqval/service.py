"""Autoridad única del estado operativo: aplica comandos con sus invariantes sobre SQLite."""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from resqval import backup as bk
from resqval import commands as c
from resqval import messages as msg
from resqval.auth import CITIZEN, SALA, STAFF, Operator, hash_token
from resqval.channels import Message
from resqval.db import available_migrations, connect, migrate, schema_version
from resqval.domain import (
    ACTIVE_ASSIGNMENT,
    APPROVAL_LABELS,
    DEFAULT_APPROVAL_TTL_SECONDS,
    DEFAULT_OFFER_TTL_SECONDS,
    INVITE_TTL_SECONDS,
    LIFE_THREAT_APPROVAL_TTL_SECONDS,
    ROLE_LABELS,
    TELEGRAM_OFFER_TTL_SECONDS,
    ApprovalStatus,
    AssignmentAction,
    AssignmentStatus,
    Category,
    CloseReason,
    DomainError,
    Role,
    conflict,
    next_status,
    not_found,
)
from resqval.festival import Festival
from resqval.schemas import (
    ActorOut,
    ApprovalOut,
    AssignmentOut,
    CandidateOut,
    Coverage,
    EventOut,
    IncidentOut,
    StateOut,
    TelegramOut,
    TriageOut,
    TriagePreview,
    ZoneOut,
)
from resqval.triage import SEVERITY_LABELS, ZoneRef, triage

log = logging.getLogger("resqval.service")

ACTIVE_SQL = "('offered', 'accepted', 'en_route', 'on_scene')"
# Lo que cubre una necesidad: lo activo y lo ya terminado.
COVERING_SQL = "('offered', 'accepted', 'en_route', 'on_scene', 'completed')"
MAX_DELIVERY_ATTEMPTS = 8
BACKUP_RETRY_SECONDS = 300
COMMITTED = {AssignmentStatus.accepted, AssignmentStatus.en_route, AssignmentStatus.on_scene}
RECENT_SECONDS = 12 * 3600
CLOSE_LABELS = {
    CloseReason.resolved: "resuelto",
    CloseReason.false_alarm: "falsa alarma",
    CloseReason.duplicate: "duplicado",
}
ACTION_LABELS = {
    AssignmentAction.accept: "acepta",
    AssignmentAction.decline: "rechaza",
    AssignmentAction.en_route: "en camino",
    AssignmentAction.arrive: "llega al lugar",
    AssignmentAction.complete: "termina",
    AssignmentAction.cancel: "cancelada",
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class Delivery:
    """Un mensaje del outbox listo para entregar. `targets`: copias ya enviadas a editar."""

    id: int
    address: str
    mode: str
    message: Message
    targets: list[str]


class Service:
    def __init__(
        self,
        db_path: Path | str,
        festival: Festival,
        *,
        clock: Callable[[], float] = time.time,
        backup_dir: Path | None = None,
    ) -> None:
        self.conn = connect(db_path)
        self.lock = threading.RLock()
        self.clock = clock
        self.festival = festival
        in_memory = str(db_path) == ":memory:"
        self.backup_dir = backup_dir or (None if in_memory else Path(db_path).parent / "backups")
        self._last_backup_at = 0.0
        self._last_backup_revision: int | None = None
        with self.lock:
            existed = self._backup_before_migrating()
            migrate(self.conn)
            self._sync_zones()
            self.revision = self._read_revision()
        if not existed:
            self._last_backup_revision = self.revision  # base nueva: nada que copiar aún
        if self.backup_dir is not None and (on_disk := bk.list_backups(self.backup_dir)):
            self._last_backup_at = on_disk[0].created_at
        self._zone_refs = [ZoneRef(z.id, z.name, tuple(z.aliases)) for z in festival.zones]
        self.telegram = TelegramOut(enabled=False)

    def _backup_before_migrating(self) -> bool:
        """Si la base ya existía y hay migraciones pendientes, se copia antes de tocarla.

        Devuelve si la base ya existía.
        """
        exists = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not exists or self.backup_dir is None:
            return bool(exists)
        current = schema_version(self.conn)
        if any(version > current for version, _, _ in available_migrations()):
            path = bk.write_backup(self.conn, self.backup_dir, self.clock(), "antes-de-migrar")
            log.info("Copia previa a la migración: %s", path.name)
        return True

    # ------------------------------------------------------------------ infraestructura

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    @contextmanager
    def _tx(self) -> Iterator[float]:
        """Transacción de escritura; si cambia algo, sube la revisión global."""
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                before = self.conn.total_changes
                yield self.clock()
                if self.conn.total_changes != before:
                    self.conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self.revision = self._read_revision()

    def _read_revision(self) -> int:
        return int(self.conn.execute("SELECT value FROM revision WHERE id = 1").fetchone()[0])

    def _sync_zones(self) -> None:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute("UPDATE zones SET active = 0")
            for position, zone in enumerate(self.festival.zones):
                self.conn.execute(
                    "INSERT INTO zones (id, name, kind, aliases, position, active)"
                    " VALUES (?, ?, ?, ?, ?, 1)"
                    " ON CONFLICT (id) DO UPDATE SET name = excluded.name, kind = excluded.kind,"
                    " aliases = excluded.aliases, position = excluded.position, active = 1",
                    (zone.id, zone.name, zone.kind, _json(zone.aliases), position),
                )
            self.conn.execute("COMMIT")
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise

    def ping(self) -> int:
        with self.lock:
            self.conn.execute("SELECT 1").fetchone()
            return int(
                self.conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                ).fetchone()[0]
            )

    # ------------------------------------------------------------------ sesiones

    def create_session(self, operator: Operator, token: str, hours: int) -> None:
        with self._tx() as now:
            self.conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            self.conn.execute(
                "INSERT INTO sessions (token_hash, operator_id, created_at, expires_at)"
                " VALUES (?, ?, ?, ?)",
                (hash_token(token), operator.id, now, now + hours * 3600),
            )

    def session_operator_id(self, token: str) -> str | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT operator_id FROM sessions WHERE token_hash = ? AND expires_at > ?",
                (hash_token(token), self.clock()),
            ).fetchone()
        return row[0] if row else None

    def delete_session(self, token: str) -> None:
        with self._tx():
            self.conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))

    # ------------------------------------------------------------------ comandos

    def execute(self, command: c._Command, operator: Operator) -> c.CommandResult:
        with self.lock:
            previous = self._previous_result(command, operator)
            if previous is not None:
                return c.CommandResult(**{**previous, "duplicate": True, "revision": self.revision})
            with self._tx() as now:
                self._expire(now)
                result = self._apply(command, operator, now)
            return c.CommandResult(revision=self.revision, **result)

    @contextmanager
    def unit(self) -> Iterator[Unit]:
        """Una transacción para varias operaciones (la usa el bot: comando + respuesta)."""
        with self._tx() as now:
            self._expire(now)
            yield Unit(self, now)

    def _previous_result(self, command: c._Command, operator: Operator) -> dict | None:
        row = self.conn.execute(
            "SELECT content_hash, result FROM commands WHERE id = ?", (command.command_id,)
        ).fetchone()
        if not row:
            return None
        if row["content_hash"] != self._content_hash(command, operator):
            raise conflict(
                "command_id_reused", "Ese identificador de comando ya se usó con otro contenido."
            )
        return json.loads(row["result"])

    @staticmethod
    def _content_hash(command: c._Command, operator: Operator) -> str:
        content = command.model_dump(mode="json", exclude={"command_id"})
        return hashlib.sha256(_json([operator.id, content]).encode()).hexdigest()

    def _apply(self, command: c._Command, operator: Operator, now: float) -> dict[str, Any]:
        """Aplica un comando dentro de la transacción en curso y lo registra (idempotencia)."""
        self._authorize(command, operator)
        handler = getattr(self, f"_cmd_{command.type}")  # type: ignore[attr-defined]
        result: dict[str, Any] = handler(command, operator, now)
        self.conn.execute(
            "INSERT INTO commands (id, operator, content_hash, result, at) VALUES (?, ?, ?, ?, ?)",
            (
                command.command_id,
                operator.id,
                self._content_hash(command, operator),
                _json(result),
                now,
            ),
        )
        return result

    def maintain(self) -> bool:
        """Caduca ofertas y aprobaciones, envía recordatorios y purga. True si cambió algo."""
        before = self.revision
        with self._tx() as now:
            self._expire(now)
            self.conn.execute("DELETE FROM telegram_updates WHERE at < ?", (now - 2 * 86400,))
        return self.revision != before

    # --- permisos según el autor

    def _authorize(self, cmd: c._Command, op: Operator) -> None:
        """La sala puede todo (salvo lo reservado a dirección); Telegram, solo lo suyo."""
        if op.kind == SALA:
            return
        denied = DomainError("forbidden", "No tienes permiso para esa acción.", 403)
        if isinstance(cmd, c.CreateIncident):
            if any(v is not None for v in (cmd.category, cmd.severity, cmd.life_threat, cmd.needs)):
                raise denied
            return
        if op.kind == CITIZEN:
            if isinstance(cmd, c.LinkTelegram):
                return
            if isinstance(cmd, c.AddNote | c.UpdateIncident):
                row = self.conn.execute(
                    "SELECT reporter_chat_id, zone_id FROM incidents WHERE id = ?",
                    (cmd.incident_id,),
                ).fetchone()
                if not row or row["reporter_chat_id"] != op.chat_id:
                    raise denied
                if isinstance(cmd, c.UpdateIncident):
                    allowed = {"latitude", "longitude", "location_detail", "zone_id"}
                    touched = set(cmd.model_dump(exclude_defaults=True)) - {
                        "command_id",
                        "type",
                        "incident_id",
                        "expected_version",
                    }
                    if touched - allowed or cmd.clear_zone:
                        raise denied
                    if cmd.zone_id is not None and row["zone_id"] is not None:
                        raise denied
                return
            raise denied
        if op.kind == STAFF:
            if isinstance(cmd, c.UpdateAssignment):
                row = self.conn.execute(
                    "SELECT actor_id FROM assignments WHERE id = ?", (cmd.assignment_id,)
                ).fetchone()
                if row and row["actor_id"] == op.actor_id and cmd.action != AssignmentAction.cancel:
                    return
            elif isinstance(cmd, c.AddNote):
                row = self.conn.execute(
                    "SELECT 1 FROM assignments WHERE incident_id = ? AND actor_id = ?",
                    (cmd.incident_id, op.actor_id),
                ).fetchone()
                if row:
                    return
            elif isinstance(cmd, c.UpdateActor):
                touched = set(cmd.model_dump(exclude_defaults=True)) - {
                    "command_id",
                    "type",
                    "actor_id",
                    "expected_version",
                }
                if cmd.actor_id == op.actor_id and touched <= {"available"}:
                    return
            elif isinstance(cmd, c.UnlinkTelegram):
                if cmd.actor_id == op.actor_id:
                    return
            elif isinstance(cmd, c.LinkTelegram):
                return
            raise denied
        raise denied

    # --- incidentes

    def _cmd_create_incident(self, cmd: c.CreateIncident, op: Operator, now: float) -> dict:
        self._check_zone(cmd.zone_id)
        proposal = triage(f"{cmd.text} {cmd.location_detail}", self._zone_refs)
        zone_id = cmd.zone_id or proposal.zone_id
        category = cmd.category or proposal.category
        needs = cmd.needs if cmd.needs is not None else proposal.needs
        severity = cmd.severity or proposal.severity
        life = cmd.life_threat if cmd.life_threat is not None else proposal.life_threat
        if life:
            severity = 4
        triage_doc = {
            "explanation": proposal.explanation,
            "matches": proposal.matches,
            "suggested_category": proposal.category.value,
            "suggested_severity": proposal.severity,
            "suggested_life_threat": proposal.life_threat,
        }
        source = "sala" if op.kind == SALA else "telegram"
        reporter = cmd.reporter.strip() or ("" if op.kind == SALA else op.name)
        cur = self.conn.execute(
            "INSERT INTO incidents (text, zone_id, location_detail, category, severity,"
            " life_threat, needs, triage, status, reporter, source, reporter_chat_id,"
            " created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)",
            (
                cmd.text.strip(),
                zone_id,
                cmd.location_detail.strip(),
                category.value,
                severity,
                int(life),
                _json(self._clean_needs(needs)),
                _json(triage_doc),
                reporter,
                source,
                op.chat_id if op.kind == CITIZEN else None,
                now,
                now,
            ),
        )
        iid = int(cur.lastrowid or 0)
        vital = " · RIESGO VITAL" if life else ""
        via = " por Telegram" if source == "telegram" else ""
        self._event(
            now,
            op,
            "incident.created",
            iid,
            f"Aviso #{iid}{via} ({category.value}, gravedad {SEVERITY_LABELS[severity]}{vital})",
        )
        return {"incident_id": iid}

    def _cmd_update_incident(self, cmd: c.UpdateIncident, op: Operator, now: float) -> dict:
        inc = self._incident(cmd.incident_id, cmd.expected_version, must_be_open=True)
        changes: dict[str, Any] = {}
        if cmd.clear_zone:
            changes["zone_id"] = None
        elif cmd.zone_id is not None:
            self._check_zone(cmd.zone_id)
            changes["zone_id"] = cmd.zone_id
        if cmd.location_detail is not None:
            changes["location_detail"] = cmd.location_detail.strip()
        if cmd.category is not None:
            changes["category"] = cmd.category.value
        if cmd.life_threat is not None:
            changes["life_threat"] = int(cmd.life_threat)
        if cmd.severity is not None:
            changes["severity"] = cmd.severity
        if cmd.needs is not None:
            changes["needs"] = _json(self._clean_needs(cmd.needs))
        if cmd.latitude is not None and cmd.longitude is not None:
            changes["latitude"] = cmd.latitude
            changes["longitude"] = cmd.longitude
        elif (cmd.latitude is None) != (cmd.longitude is None):
            raise DomainError("invalid_location", "Faltan la latitud o la longitud.")
        # Con riesgo vital la gravedad es siempre crítica.
        if changes.get("life_threat", inc["life_threat"]):
            changes["severity"] = 4
        changes = {k: v for k, v in changes.items() if inc[k] != v}
        if not changes:
            return {"incident_id": inc["id"]}
        sets = ", ".join(f"{k} = ?" for k in changes)
        self.conn.execute(
            f"UPDATE incidents SET {sets}, version = version + 1, updated_at = ? WHERE id = ?",
            (*changes.values(), now, inc["id"]),
        )
        if "latitude" in changes or "longitude" in changes:
            changes.pop("longitude", None)
            changes["latitude"] = (cmd.latitude, cmd.longitude)
        described = ", ".join(self._describe_change(k, v) for k, v in changes.items())
        why = f" — {cmd.reason.strip()}" if cmd.reason.strip() else ""
        self._event(now, op, "incident.updated", inc["id"], f"Cambio: {described}{why}")
        return {"incident_id": inc["id"]}

    def _cmd_add_note(self, cmd: c.AddNote, op: Operator, now: float) -> dict:
        self._incident(cmd.incident_id)
        self._event(now, op, "incident.note", cmd.incident_id, cmd.text.strip())
        return {"incident_id": cmd.incident_id}

    def _cmd_close_incident(self, cmd: c.CloseIncident, op: Operator, now: float) -> dict:
        inc = self._incident(cmd.incident_id, cmd.expected_version, must_be_open=True)
        duplicate_of = None
        if cmd.reason == CloseReason.duplicate:
            if cmd.duplicate_of is None or cmd.duplicate_of == inc["id"]:
                raise DomainError("duplicate_of_required", "Indica de qué aviso es duplicado.")
            self._incident(cmd.duplicate_of)
            duplicate_of = cmd.duplicate_of
        # Al cerrar, quien está en el lugar termina y el resto de compromisos se cancela.
        for row in self._active_assignments(incident_id=inc["id"]):
            status = (
                AssignmentStatus.completed
                if row["status"] == AssignmentStatus.on_scene
                else AssignmentStatus.cancelled
            )
            self._end_assignment(row, status, "incidente cerrado", now)
        self.conn.execute(
            "UPDATE incidents SET status = 'closed', close_reason = ?, duplicate_of = ?,"
            " closed_at = ?, updated_at = ?, version = version + 1 WHERE id = ?",
            (cmd.reason.value, duplicate_of, now, now, inc["id"]),
        )
        extra = f" (de #{duplicate_of})" if duplicate_of else ""
        note = f" — {cmd.note.strip()}" if cmd.note.strip() else ""
        self._event(
            now,
            op,
            "incident.closed",
            inc["id"],
            f"Cerrado: {CLOSE_LABELS[cmd.reason]}{extra}{note}",
        )
        if inc["reporter_chat_id"] is not None:
            self._enqueue(inc["reporter_chat_id"], msg.citizen_closed(inc["id"]), now)
        return {"incident_id": inc["id"]}

    def _cmd_reopen_incident(self, cmd: c.ReopenIncident, op: Operator, now: float) -> dict:
        inc = self._incident(cmd.incident_id, cmd.expected_version)
        if inc["status"] != "closed":
            raise conflict("incident_open", "El aviso ya está abierto.")
        self.conn.execute(
            "UPDATE incidents SET status = 'open', close_reason = NULL, duplicate_of = NULL,"
            " closed_at = NULL, updated_at = ?, version = version + 1 WHERE id = ?",
            (now, inc["id"]),
        )
        why = f" — {cmd.reason.strip()}" if cmd.reason.strip() else ""
        self._event(now, op, "incident.reopened", inc["id"], f"Reabierto{why}")
        return {"incident_id": inc["id"]}

    # --- personal

    def _cmd_create_actor(self, cmd: c.CreateActor, op: Operator, now: float) -> dict:
        self._check_zone(cmd.zone_id)
        roles = sorted({r.value for r in cmd.roles})
        cur = self.conn.execute(
            "INSERT INTO actors (name, roles, zone_id, phone, available, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cmd.name.strip(), _json(roles), cmd.zone_id, cmd.phone, int(cmd.available), now, now),
        )
        aid = int(cur.lastrowid or 0)
        labels = ", ".join(ROLE_LABELS[Role(r)] for r in roles)
        self._event(now, op, "actor.created", None, f"Alta de {cmd.name.strip()} ({labels})")
        return {"actor_id": aid}

    def _cmd_update_actor(self, cmd: c.UpdateActor, op: Operator, now: float) -> dict:
        actor = self._actor(cmd.actor_id, cmd.expected_version)
        changes: dict[str, Any] = {}
        if cmd.name is not None:
            changes["name"] = cmd.name.strip()
        if cmd.roles is not None:
            changes["roles"] = _json(sorted({r.value for r in cmd.roles}))
        if cmd.clear_zone:
            changes["zone_id"] = None
        elif cmd.zone_id is not None:
            self._check_zone(cmd.zone_id)
            changes["zone_id"] = cmd.zone_id
        if cmd.phone is not None:
            changes["phone"] = cmd.phone or None
        if cmd.available is not None:
            changes["available"] = int(cmd.available)
        changes = {k: v for k, v in changes.items() if actor[k] != v}
        if not changes:
            return {"actor_id": actor["id"]}
        sets = ", ".join(f"{k} = ?" for k in changes)
        self.conn.execute(
            f"UPDATE actors SET {sets}, version = version + 1, updated_at = ? WHERE id = ?",
            (*changes.values(), now, actor["id"]),
        )
        if "available" in changes:
            state = "disponible" if changes["available"] else "no disponible"
            self._event(now, op, "actor.availability", None, f"{actor['name']}: {state}")
        if set(changes) - {"available"}:
            self._event(now, op, "actor.updated", None, f"Datos de {actor['name']} actualizados")
        return {"actor_id": actor["id"]}

    def _cmd_invite_actor(self, cmd: c.InviteActor, op: Operator, now: float) -> dict:
        actor = self._actor(cmd.actor_id)
        code = secrets.token_urlsafe(9)  # 12 caracteres [A-Za-z0-9_-], válidos en /start
        self.conn.execute(
            "UPDATE actors SET invite_code = ?, invite_expires_at = ?, version = version + 1,"
            " updated_at = ? WHERE id = ?",
            (code, now + INVITE_TTL_SECONDS, now, actor["id"]),
        )
        self._event(now, op, "actor.invited", None, f"Invitación de Telegram para {actor['name']}")
        return {"actor_id": actor["id"]}

    def _cmd_unlink_telegram(self, cmd: c.UnlinkTelegram, op: Operator, now: float) -> dict:
        actor = self._actor(cmd.actor_id)
        if actor["telegram_chat_id"] is None and actor["invite_code"] is None:
            return {"actor_id": actor["id"]}
        chat = actor["telegram_chat_id"]
        self.conn.execute(
            "UPDATE actors SET telegram_chat_id = NULL, invite_code = NULL,"
            " invite_expires_at = NULL, version = version + 1, updated_at = ? WHERE id = ?",
            (now, actor["id"]),
        )
        if chat is not None:
            self._enqueue(chat, msg.plain("Te has desvinculado de ResQval. Hasta pronto."), now)
        self._event(now, op, "actor.unlinked", None, f"{actor['name']}: Telegram desvinculado")
        return {"actor_id": actor["id"]}

    def _cmd_link_telegram(self, cmd: c.LinkTelegram, op: Operator, now: float) -> dict:
        actor = self.conn.execute(
            "SELECT * FROM actors WHERE invite_code = ? AND invite_expires_at > ?",
            (cmd.code, now),
        ).fetchone()
        if not actor:
            raise DomainError(
                "invalid_invite",
                "Ese código de invitación no es válido o ha caducado. Pide uno nuevo en la sala.",
            )
        # Un chat solo puede representar a una persona.
        self.conn.execute(
            "UPDATE actors SET telegram_chat_id = NULL, version = version + 1, updated_at = ?"
            " WHERE telegram_chat_id = ? AND id <> ?",
            (now, cmd.chat_id, actor["id"]),
        )
        self.conn.execute(
            "UPDATE actors SET telegram_chat_id = ?, invite_code = NULL, invite_expires_at = NULL,"
            " version = version + 1, updated_at = ? WHERE id = ?",
            (cmd.chat_id, now, actor["id"]),
        )
        self.conn.execute("DELETE FROM telegram_chats WHERE chat_id = ?", (cmd.chat_id,))
        roles = [Role(r) for r in json.loads(actor["roles"])]
        self._enqueue(cmd.chat_id, msg.staff_welcome(actor["name"], roles, self.festival.name), now)
        self._event(now, None, "actor.linked", None, f"{actor['name']} vinculado/a por Telegram")
        return {"actor_id": actor["id"]}

    # --- asignaciones

    def _cmd_offer(self, cmd: c.Offer, op: Operator, now: float) -> dict:
        inc = self._incident(cmd.incident_id, must_be_open=True)
        actor = self._actor(cmd.actor_id)
        if cmd.role.value not in json.loads(actor["roles"]):
            raise DomainError(
                "role_mismatch", f"{actor['name']} no tiene el rol {ROLE_LABELS[cmd.role]}."
            )
        if not actor["available"]:
            raise conflict("actor_unavailable", f"{actor['name']} no está disponible.")
        asg_id = self._insert_offer(inc["id"], actor, cmd.role, now, cmd.ttl_seconds, auto=False)
        via = " por Telegram" if actor["telegram_chat_id"] is not None else ""
        self._event(
            now,
            op,
            "assignment.offered",
            inc["id"],
            f"Tarea ofrecida a {actor['name']} ({ROLE_LABELS[cmd.role]}){via}",
        )
        return {"incident_id": inc["id"], "assignment_id": asg_id, "actor_id": actor["id"]}

    def _insert_offer(
        self,
        incident_id: int,
        actor: sqlite3.Row,
        role: Role,
        now: float,
        ttl: int | None,
        *,
        auto: bool,
    ) -> int:
        telegram = actor["telegram_chat_id"] is not None
        if ttl is None:
            ttl = TELEGRAM_OFFER_TTL_SECONDS if telegram else DEFAULT_OFFER_TTL_SECONDS
        try:
            cur = self.conn.execute(
                "INSERT INTO assignments (incident_id, actor_id, role, status, offered_at,"
                " expires_at, channel, auto) VALUES (?, ?, ?, 'offered', ?, ?, ?, ?)",
                (
                    incident_id,
                    actor["id"],
                    role.value,
                    now,
                    now + ttl,
                    "telegram" if telegram else None,
                    int(auto),
                ),
            )
        except sqlite3.IntegrityError:
            raise conflict("actor_busy", f"{actor['name']} ya tiene una tarea activa.") from None
        asg_id = int(cur.lastrowid or 0)
        self._notify_assignment(asg_id, now, mode="send")
        return asg_id

    def _cmd_update_assignment(self, cmd: c.UpdateAssignment, op: Operator, now: float) -> dict:
        row = self.conn.execute(
            "SELECT a.*, ac.name AS actor_name FROM assignments a"
            " JOIN actors ac ON ac.id = a.actor_id WHERE a.id = ?",
            (cmd.assignment_id,),
        ).fetchone()
        if not row:
            raise not_found("esa asignación")
        if row["version"] != cmd.expected_version:
            raise self._stale()
        current = AssignmentStatus(row["status"])
        new = next_status(current, cmd.action)
        if cmd.action == AssignmentAction.en_route and cmd.eta_minutes is None:
            raise DomainError("eta_required", "Indica el tiempo estimado de llegada (minutos).")
        stamps = {
            AssignmentStatus.accepted: "accepted_at",
            AssignmentStatus.en_route: "en_route_at",
            AssignmentStatus.on_scene: "on_scene_at",
        }
        if new in ACTIVE_ASSIGNMENT:
            fields = ["status = ?", "expires_at = NULL", "version = version + 1"]
            values: list[Any] = [new.value]
            if new in stamps and new != current:
                fields.append(f"{stamps[new]} = ?")
                values.append(now)
            if cmd.eta_minutes is not None and cmd.action == AssignmentAction.en_route:
                fields.append("eta_minutes = ?")
                values.append(cmd.eta_minutes)
            self.conn.execute(
                f"UPDATE assignments SET {', '.join(fields)} WHERE id = ?", (*values, row["id"])
            )
            self._notify_assignment(row["id"], now)
        else:
            self._end_assignment(row, new, cmd.reason.strip(), now)
        label = ACTION_LABELS[cmd.action]
        eta = f" (ETA {cmd.eta_minutes} min)" if cmd.action == AssignmentAction.en_route else ""
        why = f" — {cmd.reason.strip()}" if cmd.reason.strip() else ""
        self._event(
            now,
            op,
            f"assignment.{cmd.action.value}",
            row["incident_id"],
            f"{row['actor_name']}: {label}{eta}{why}",
        )
        if new == AssignmentStatus.accepted:
            self._notify_citizen_help(row["incident_id"], row["id"], now)
        if new == AssignmentStatus.declined and row["channel"] == "telegram":
            self._escalate(row, now)
        return {"incident_id": row["incident_id"], "assignment_id": row["id"]}

    # --- aprobaciones

    def _cmd_propose_approval(self, cmd: c.ProposeApproval, op: Operator, now: float) -> dict:
        life = False
        if cmd.incident_id is not None:
            life = bool(self._incident(cmd.incident_id, must_be_open=True)["life_threat"])
        self._check_zone(cmd.zone_id)
        ttl = LIFE_THREAT_APPROVAL_TTL_SECONDS if life else DEFAULT_APPROVAL_TTL_SECONDS
        cur = self.conn.execute(
            "INSERT INTO approvals (incident_id, kind, zone_id, reason, status, proposed_by,"
            " created_at, expires_at) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)",
            (
                cmd.incident_id,
                cmd.kind.value,
                cmd.zone_id,
                cmd.reason.strip(),
                op.name,
                now,
                now + ttl,
            ),
        )
        aid = int(cur.lastrowid or 0)
        self._event(
            now,
            op,
            "approval.proposed",
            cmd.incident_id,
            f"Propuesta: {APPROVAL_LABELS[cmd.kind]} — {cmd.reason.strip()}",
        )
        result = {"approval_id": aid}
        if cmd.incident_id is not None:
            result["incident_id"] = cmd.incident_id
        return result

    def _cmd_decide_approval(self, cmd: c.DecideApproval, op: Operator, now: float) -> dict:
        if not op.is_director:
            raise DomainError(
                "director_required", "Solo un operador con rol de dirección puede decidir.", 403
            )
        row = self.conn.execute(
            "SELECT * FROM approvals WHERE id = ?", (cmd.approval_id,)
        ).fetchone()
        if not row:
            raise not_found("esa propuesta")
        if row["version"] != cmd.expected_version:
            raise self._stale()
        if row["status"] != ApprovalStatus.pending:
            raise conflict("approval_closed", "La propuesta ya no está pendiente.")
        status = ApprovalStatus.approved if cmd.approved else ApprovalStatus.rejected
        self.conn.execute(
            "UPDATE approvals SET status = ?, decided_by = ?, decision_note = ?, decided_at = ?,"
            " version = version + 1 WHERE id = ?",
            (status.value, op.name, cmd.note.strip(), now, row["id"]),
        )
        verdict = "APROBADA" if cmd.approved else "VETADA"
        note = f" — {cmd.note.strip()}" if cmd.note.strip() else ""
        label = APPROVAL_LABELS[row["kind"]]
        self._event(
            now, op, f"approval.{status.value}", row["incident_id"], f"{label}: {verdict}{note}"
        )
        result = {"approval_id": row["id"]}
        if row["incident_id"]:
            result["incident_id"] = row["incident_id"]
        return result

    # ------------------------------------------------------------------ reglas auxiliares

    def _expire(self, now: float) -> None:
        # Recordatorio a mitad de plazo: una copia nueva de la tarjeta (suena en el móvil).
        for row in self.conn.execute(
            "SELECT a.*, ac.name AS actor_name FROM assignments a JOIN actors ac"
            " ON ac.id = a.actor_id WHERE a.status = 'offered' AND a.channel = 'telegram'"
            " AND a.reminded_at IS NULL AND a.expires_at > ?"
            " AND a.offered_at + (a.expires_at - a.offered_at) / 2 <= ?",
            (now, now),
        ).fetchall():
            self.conn.execute(
                "UPDATE assignments SET reminded_at = ? WHERE id = ?", (now, row["id"])
            )
            self._notify_assignment(row["id"], now, mode="send", reminder=True)
            self._event(
                now,
                None,
                "assignment.reminded",
                row["incident_id"],
                f"{row['actor_name']}: sin respuesta, recordatorio enviado",
            )
        for row in self.conn.execute(
            "SELECT a.*, ac.name AS actor_name FROM assignments a JOIN actors ac"
            " ON ac.id = a.actor_id WHERE a.status = 'offered' AND a.expires_at <= ?",
            (now,),
        ).fetchall():
            self._end_assignment(row, AssignmentStatus.expired, "sin respuesta", now)
            self._event(
                now,
                None,
                "assignment.expired",
                row["incident_id"],
                f"{row['actor_name']}: oferta caducada sin respuesta",
            )
            if row["channel"] == "telegram":
                self._escalate(row, now, no_response=True)
        for row in self.conn.execute(
            "SELECT * FROM approvals WHERE status = 'pending' AND expires_at <= ?", (now,)
        ).fetchall():
            self.conn.execute(
                "UPDATE approvals SET status = 'expired', decided_at = ?, version = version + 1"
                " WHERE id = ?",
                (now, row["id"]),
            )
            self._event(
                now,
                None,
                "approval.expired",
                row["incident_id"],
                f"{APPROVAL_LABELS[row['kind']]}: propuesta caducada sin decisión",
            )

    def _end_assignment(
        self, row: sqlite3.Row, status: AssignmentStatus, reason: str, now: float
    ) -> None:
        self.conn.execute(
            "UPDATE assignments SET status = ?, ended_at = ?, end_reason = ?, expires_at = NULL,"
            " version = version + 1 WHERE id = ?",
            (status.value, now, reason, row["id"]),
        )
        self._notify_assignment(row["id"], now)

    def _escalate(self, ended: sqlite3.Row, now: float, *, no_response: bool = False) -> None:
        """Una oferta por Telegram sin respuesta o rechazada pasa a la siguiente persona libre.

        Solo se ofrece a quien tiene Telegram (si no, nadie le avisaría) y no ha tenido ya
        este aviso. Si no queda nadie, la sala lo indica para llamar a mano.
        """
        inc = self.conn.execute(
            "SELECT * FROM incidents WHERE id = ?", (ended["incident_id"],)
        ).fetchone()
        role = Role(ended["role"])
        if inc is None or inc["status"] != "open":
            return
        needed = json.loads(inc["needs"]).get(role.value, 0)
        active = self.conn.execute(
            "SELECT COUNT(*) FROM assignments WHERE incident_id = ? AND role = ?"
            f" AND status IN {COVERING_SQL}",
            (inc["id"], role.value),
        ).fetchone()[0]
        if active >= needed:
            return
        candidates = [
            a
            for a in self.conn.execute(
                "SELECT * FROM actors ac WHERE ac.available = 1"
                " AND ac.telegram_chat_id IS NOT NULL"
                f" AND NOT EXISTS (SELECT 1 FROM assignments a WHERE a.actor_id = ac.id"
                f"   AND (a.status IN {ACTIVE_SQL} OR a.incident_id = ?))"
                " ORDER BY ac.name COLLATE NOCASE",
                (inc["id"],),
            ).fetchall()
            if role.value in json.loads(a["roles"])
        ]
        candidates.sort(key=lambda a: inc["zone_id"] is None or a["zone_id"] != inc["zone_id"])
        if not candidates:
            # El teléfono solo sirve para quien no contestó; quien dijo «no puedo» ya respondió.
            who = self.conn.execute(
                "SELECT phone FROM actors WHERE id = ?", (ended["actor_id"],)
            ).fetchone()
            phone = ""
            if no_response and who and who["phone"]:
                phone = f"; {ended['actor_name']} no contestó: tel. {who['phone']}"
            self._event(
                now,
                None,
                "escalation.manual",
                inc["id"],
                f"Nadie más libre por Telegram como {ROLE_LABELS[role]}: llamar a mano{phone}",
            )
            return
        nxt = candidates[0]
        self._insert_offer(inc["id"], nxt, role, now, None, auto=True)
        self._event(
            now,
            None,
            "assignment.offered",
            inc["id"],
            f"Oferta automática a {nxt['name']} ({ROLE_LABELS[role]}) tras {ended['actor_name']}",
        )

    def _notify_assignment(
        self, asg_id: int, now: float, *, mode: str = "edit", reminder: bool = False
    ) -> None:
        """Encola la tarjeta de la tarea para quien la tiene, si se le avisa por Telegram."""
        row = self.conn.execute(
            "SELECT a.*, ac.telegram_chat_id, i.text, i.category, i.severity, i.life_threat,"
            " i.zone_id, i.location_detail, i.latitude, i.longitude"
            " FROM assignments a JOIN actors ac ON ac.id = a.actor_id"
            " JOIN incidents i ON i.id = a.incident_id WHERE a.id = ?",
            (asg_id,),
        ).fetchone()
        if row is None or row["channel"] != "telegram" or row["telegram_chat_id"] is None:
            return
        ttl = None
        if row["expires_at"] is not None:
            ttl = int(round(row["expires_at"] - row["offered_at"]))
        card = msg.assignment_card(
            msg.CardData(
                assignment_id=row["id"],
                incident_id=row["incident_id"],
                status=AssignmentStatus(row["status"]),
                role=Role(row["role"]),
                ttl_seconds=ttl,
                eta_minutes=row["eta_minutes"],
                end_reason=row["end_reason"],
                category=Category(row["category"]),
                severity=row["severity"],
                life_threat=bool(row["life_threat"]),
                zone_name=self.festival.zone_name(row["zone_id"]) if row["zone_id"] else None,
                location_detail=row["location_detail"],
                text=row["text"],
                latitude=row["latitude"],
                longitude=row["longitude"],
            ),
            reminder=reminder,
        )
        self._enqueue(
            row["telegram_chat_id"],
            card,
            now,
            mode=mode,
            topic=f"assignment:{row['id']}",
            assignment_id=row["id"],
        )

    def _notify_citizen_help(self, incident_id: int, asg_id: int, now: float) -> None:
        """La primera aceptación de un aviso se comunica a quien lo envió por Telegram."""
        inc = self.conn.execute(
            "SELECT reporter_chat_id FROM incidents WHERE id = ?", (incident_id,)
        ).fetchone()
        if inc is None or inc["reporter_chat_id"] is None:
            return
        earlier = self.conn.execute(
            "SELECT 1 FROM assignments WHERE incident_id = ? AND id <> ?"
            " AND accepted_at IS NOT NULL",
            (incident_id, asg_id),
        ).fetchone()
        if not earlier:
            self._enqueue(inc["reporter_chat_id"], msg.citizen_help_coming(incident_id), now)

    def _enqueue(
        self,
        chat_id: int | str,
        message: Message,
        now: float,
        *,
        mode: str = "send",
        topic: str | None = None,
        assignment_id: int | None = None,
    ) -> None:
        """Encola un mensaje en el outbox, dentro de la transacción en curso.

        Para una tarjeta (`topic`), lo pendiente se sustituye por el contenido más reciente
        en vez de acumular ediciones; si nunca llegó a enviarse, se envía de nuevo.
        """
        address = str(chat_id)
        payload = message.to_json()
        if topic is not None and mode == "edit":
            pending = self.conn.execute(
                "SELECT id, mode FROM deliveries WHERE topic = ? AND status = 'pending'", (topic,)
            ).fetchall()
            if pending:
                self.conn.execute(
                    "UPDATE deliveries SET message = ? WHERE topic = ? AND status = 'pending'",
                    (payload, topic),
                )
            if any(p["mode"] == "edit" for p in pending):
                return
            sent = self.conn.execute(
                "SELECT 1 FROM deliveries WHERE topic = ? AND status = 'sent'"
                " AND external_id IS NOT NULL",
                (topic,),
            ).fetchone()
            if not sent:
                if pending:
                    return  # el envío pendiente ya lleva el contenido nuevo
                mode = "send"
        self.conn.execute(
            "INSERT INTO deliveries (channel, address, mode, topic, message, status,"
            " next_attempt_at, assignment_id, created_at)"
            " VALUES ('telegram', ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (address, mode, topic, payload, now, assignment_id, now),
        )

    def _active_assignments(self, *, incident_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            f"SELECT * FROM assignments WHERE incident_id = ? AND status IN {ACTIVE_SQL}",
            (incident_id,),
        ).fetchall()

    def _incident(
        self, iid: int, expected_version: int | None = None, *, must_be_open: bool = False
    ) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM incidents WHERE id = ?", (iid,)).fetchone()
        if not row:
            raise not_found(f"el aviso #{iid}")
        if expected_version is not None and row["version"] != expected_version:
            raise self._stale()
        if must_be_open and row["status"] != "open":
            raise conflict("incident_closed", f"El aviso #{iid} está cerrado.")
        return row

    def _actor(self, aid: int, expected_version: int | None = None) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM actors WHERE id = ?", (aid,)).fetchone()
        if not row:
            raise not_found("esa persona")
        if expected_version is not None and row["version"] != expected_version:
            raise self._stale()
        return row

    def _check_zone(self, zone_id: str | None) -> None:
        if zone_id is None:
            return
        row = self.conn.execute(
            "SELECT 1 FROM zones WHERE id = ? AND active = 1", (zone_id,)
        ).fetchone()
        if not row:
            raise DomainError("unknown_zone", f"La zona «{zone_id}» no existe en este recinto.")

    @staticmethod
    def _clean_needs(needs: dict[Role, int]) -> dict[str, int]:
        return {Role(k).value: int(v) for k, v in sorted(needs.items()) if int(v) > 0}

    @staticmethod
    def _stale() -> DomainError:
        return conflict(
            "version_conflict", "Otro operador lo ha cambiado. Revisa los datos actualizados."
        )

    def _describe_change(self, key: str, value: Any) -> str:
        if key == "severity":
            return f"gravedad {SEVERITY_LABELS[value]}"
        if key == "life_threat":
            return "riesgo vital" if value else "sin riesgo vital"
        if key == "category":
            return f"categoría {value}"
        if key == "zone_id":
            return f"zona {self.festival.zone_name(value)}" if value else "sin zona"
        if key == "needs":
            parts = [f"{ROLE_LABELS[Role(r)]} ×{n}" for r, n in json.loads(value).items()]
            return "necesidades " + (", ".join(parts) or "ninguna")
        if key == "location_detail":
            return f"ubicación «{value}»"
        if key == "latitude":
            return f"coordenadas {value[0]:.5f}, {value[1]:.5f}"
        return key

    def _event(
        self, now: float, op: Operator | None, kind: str, incident_id: int | None, summary: str
    ) -> None:
        self.conn.execute(
            "INSERT INTO events (at, operator, kind, incident_id, summary) VALUES (?, ?, ?, ?, ?)",
            (now, op.name if op else "sistema", kind, incident_id, summary),
        )

    # ------------------------------------------------------------------ copias de seguridad

    @property
    def max_schema(self) -> int:
        return max(version for version, _, _ in available_migrations())

    def create_backup(self, reason: str = "manual") -> bk.BackupFile:
        if self.backup_dir is None:
            raise DomainError("backups_disabled", "Esta instalación no guarda copias.", 409)
        with self.lock:
            now = self.clock()
            path = bk.write_backup(self.conn, self.backup_dir, now, reason)
            self._last_backup_at = now
            self._last_backup_revision = self.revision
        log.info("Copia de seguridad creada: %s", path.name)
        return next(b for b in bk.list_backups(self.backup_dir) if b.name == path.name)

    def backup_if_due(self, interval_seconds: float) -> bk.BackupFile | None:
        """Copia automática si pasó el intervalo y hubo cambios desde la última."""
        if self.backup_dir is None or interval_seconds <= 0:
            return None
        now = self.clock()
        if now - self._last_backup_at < interval_seconds:
            return None
        if self._last_backup_revision == self.revision:
            return None  # sin cambios: el reloj no se toca y el próximo cambio se copia ya
        try:
            made = self.create_backup("auto")
        except Exception:
            # Reintento en 5 min, no en cada vuelta del mantenimiento (p. ej., disco lleno).
            self._last_backup_at = now - interval_seconds + BACKUP_RETRY_SECONDS
            raise
        removed = bk.prune(self.backup_dir, now)
        if removed:
            log.info("Rotación de copias: %d borradas", len(removed))
        return made

    def list_backups(self) -> list[bk.BackupFile]:
        return bk.list_backups(self.backup_dir) if self.backup_dir else []

    def backup_path(self, name: str) -> Path:
        if self.backup_dir is None:
            raise DomainError("not_found", "No existe esa copia.", 404)
        return bk.resolve(self.backup_dir, name)

    def import_backup(self, tmp_path: Path) -> bk.BackupFile:
        """Valida un fichero subido y lo guarda como copia «subida» (no restaura nada)."""
        if self.backup_dir is None:
            raise DomainError("backups_disabled", "Esta instalación no guarda copias.", 409)
        bk.inspect(tmp_path, max_schema=self.max_schema)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        now = self.clock()
        seq = 0
        while (final := self.backup_dir / bk.backup_name(now, "subida", seq)).exists():
            seq += 1
        tmp_path.replace(final)
        return next(b for b in bk.list_backups(self.backup_dir) if b.name == final.name)

    def restore_backup(self, name: str, operator: Operator) -> tuple[str, bk.Summary]:
        """Sustituye todo el estado por el de una copia, en caliente.

        Antes se guarda una copia del estado actual (deshacer = restaurar esa). Se conservan
        las sesiones abiertas de la sala; los mensajes pendientes de la copia se descartan
        (se habrían enviado ya o serían de un estado antiguo).
        """
        if not operator.is_director:
            raise DomainError("director_required", "Solo dirección puede restaurar copias.", 403)
        path = self.backup_path(name)
        summary = bk.inspect(path, max_schema=self.max_schema)
        with self.lock:
            safety = self.create_backup("antes-de-restaurar")
            sessions = self.conn.execute("SELECT * FROM sessions").fetchall()
            previous_revision = self.revision
            source = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
            try:
                source.backup(self.conn)
            finally:
                source.close()
            self.conn.execute("PRAGMA journal_mode = WAL")
            migrate(self.conn)
            self._sync_zones()
            with self._tx() as now:
                self.conn.execute("DELETE FROM sessions")
                self.conn.executemany(
                    "INSERT INTO sessions (token_hash, operator_id, created_at, expires_at)"
                    " VALUES (?, ?, ?, ?)",
                    [tuple(r) for r in sessions],
                )
                self.conn.execute(
                    "UPDATE deliveries SET status = 'superseded' WHERE status = 'pending'"
                )
                # La revisión nunca retrocede: la sala de todos los operadores se recarga.
                self.conn.execute(
                    "UPDATE revision SET value = MAX(value, ?) + 1 WHERE id = 1",
                    (previous_revision,),
                )
                self._event(
                    now,
                    operator,
                    "system.restored",
                    None,
                    f"Restaurada la copia {name}. Copia del estado anterior: {safety.name}",
                )
            self._last_backup_revision = None
        log.warning("Copia restaurada por %s: %s (anterior: %s)", operator.name, name, safety.name)
        return safety.name, summary

    # ------------------------------------------------------------------ outbox

    def set_telegram_status(self, status: TelegramOut) -> None:
        """Lo actualiza el proceso de Telegram; la sala lo ve en el siguiente refresco."""
        if status == self.telegram:
            return
        self.telegram = status
        with self._tx():
            self.conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")

    def due_deliveries(self, limit: int = 20) -> list[Delivery]:
        """El mensaje pendiente más antiguo de cada chat (así se respeta el orden por chat)."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM deliveries WHERE id IN (SELECT MIN(id) FROM deliveries"
                " WHERE status = 'pending' GROUP BY address) AND next_attempt_at <= ?"
                " ORDER BY id LIMIT ?",
                (self.clock(), limit),
            ).fetchall()
            result: list[Delivery] = []
            for row in rows:
                targets: list[str] = []
                if row["mode"] == "edit" and row["topic"]:
                    targets = [
                        r[0]
                        for r in self.conn.execute(
                            "SELECT external_id FROM deliveries WHERE topic = ? AND status = 'sent'"
                            " AND external_id IS NOT NULL AND id < ? ORDER BY id",
                            (row["topic"], row["id"]),
                        )
                    ]
                result.append(
                    Delivery(
                        id=row["id"],
                        address=row["address"],
                        mode=row["mode"],
                        message=Message.from_json(row["message"]),
                        targets=targets,
                    )
                )
            return result

    def delivery_sent(
        self, delivery_id: int, external_id: str | None, gone: list[str] | None = None
    ) -> None:
        with self._tx() as now:
            row = self.conn.execute(
                "SELECT topic FROM deliveries WHERE id = ?", (delivery_id,)
            ).fetchone()
            self.conn.execute(
                "UPDATE deliveries SET status = 'sent', external_id = ?, sent_at = ?,"
                " attempts = attempts + 1, last_error = '' WHERE id = ? AND status = 'pending'",
                (external_id, now, delivery_id),
            )
            # Copias que ya no existen en el chat: no se vuelven a intentar editar.
            for ext in gone or []:
                self.conn.execute(
                    "UPDATE deliveries SET external_id = NULL WHERE topic = ? AND external_id = ?",
                    (row["topic"] if row else None, ext),
                )

    def delivery_failed(
        self,
        delivery_id: int,
        error: str,
        *,
        permanent: bool = False,
        retry_after: float | None = None,
    ) -> None:
        with self._tx() as now:
            row = self.conn.execute(
                "SELECT d.*, ac.name AS actor_name, a.incident_id FROM deliveries d"
                " LEFT JOIN assignments a ON a.id = d.assignment_id"
                " LEFT JOIN actors ac ON ac.id = a.actor_id WHERE d.id = ?",
                (delivery_id,),
            ).fetchone()
            if not row or row["status"] != "pending":
                return
            attempts = row["attempts"] + 1
            error = error[:300]
            if permanent or attempts >= MAX_DELIVERY_ATTEMPTS:
                self.conn.execute(
                    "UPDATE deliveries SET status = 'failed', attempts = ?, last_error = ?"
                    " WHERE id = ?",
                    (attempts, error, delivery_id),
                )
                log.warning("Entrega %s fallida definitivamente: %s", delivery_id, error)
                if row["assignment_id"] is not None:
                    self._event(
                        now,
                        None,
                        "delivery.failed",
                        row["incident_id"],
                        f"No se pudo avisar a {row['actor_name']} por Telegram ({error}):"
                        " llamar a mano",
                    )
                return
            delay = retry_after if retry_after is not None else min(60.0, 2.0**attempts)
            self.conn.execute(
                "UPDATE deliveries SET attempts = ?, last_error = ?, next_attempt_at = ?"
                " WHERE id = ?",
                (attempts, error, now + delay, delivery_id),
            )

    # ------------------------------------------------------------------ consultas

    def snapshot(self) -> StateOut:
        with self.lock:
            now = self.clock()
            since = now - RECENT_SECONDS
            q = self.conn.execute
            incidents = q(
                "SELECT * FROM incidents WHERE status = 'open' OR closed_at >= ?"
                " ORDER BY id DESC LIMIT 300",
                (since,),
            ).fetchall()
            ids = [r["id"] for r in incidents]
            marks = ",".join("?" * len(ids)) or "NULL"
            assignments = q(
                "SELECT a.*, ac.name AS actor_name FROM assignments a JOIN actors ac"
                f" ON ac.id = a.actor_id WHERE a.incident_id IN ({marks})"
                f" OR a.status IN {ACTIVE_SQL} ORDER BY a.id",
                ids,
            ).fetchall()
            actors = q("SELECT * FROM actors ORDER BY name COLLATE NOCASE").fetchall()
            approvals = q(
                "SELECT * FROM approvals WHERE status = 'pending' OR decided_at >= ?"
                " ORDER BY id DESC LIMIT 100",
                (since,),
            ).fetchall()
            events = q("SELECT * FROM events ORDER BY id DESC LIMIT 300").fetchall()
            zones = q("SELECT * FROM zones WHERE active = 1 ORDER BY position").fetchall()
            asg_ids = [a["id"] for a in assignments]
            delivery: dict[int, str] = {}
            if asg_ids:
                for d in q(
                    "SELECT assignment_id, status FROM deliveries WHERE status <> 'superseded'"
                    f" AND assignment_id IN ({','.join('?' * len(asg_ids))}) ORDER BY id",
                    asg_ids,
                ):
                    if delivery.get(d["assignment_id"]) != "pending":
                        delivery[d["assignment_id"]] = d["status"]
            revision = self.revision
            telegram = self.telegram

        active_by_actor = {
            a["actor_id"]: a["id"] for a in assignments if a["status"] in ACTIVE_ASSIGNMENT
        }
        by_incident: dict[int, list[sqlite3.Row]] = {}
        for a in assignments:
            by_incident.setdefault(a["incident_id"], []).append(a)

        return StateOut(
            revision=revision,
            server_time=now,
            festival=self.festival.name,
            telegram=telegram,
            zones=[ZoneOut(id=z["id"], name=z["name"], kind=z["kind"]) for z in zones],
            actors=[
                ActorOut(
                    id=a["id"],
                    name=a["name"],
                    roles=json.loads(a["roles"]),
                    zone_id=a["zone_id"],
                    phone=a["phone"],
                    available=bool(a["available"]),
                    active_assignment_id=active_by_actor.get(a["id"]),
                    telegram_linked=a["telegram_chat_id"] is not None,
                    invite_code=a["invite_code"] if (a["invite_expires_at"] or 0) > now else None,
                    invite_expires_at=a["invite_expires_at"]
                    if (a["invite_expires_at"] or 0) > now
                    else None,
                    version=a["version"],
                )
                for a in actors
            ],
            incidents=[self._incident_out(i, by_incident.get(i["id"], [])) for i in incidents],
            assignments=[self._assignment_out(a, delivery.get(a["id"])) for a in assignments],
            approvals=[ApprovalOut(**dict(a)) for a in approvals],
            events=[EventOut(**dict(e)) for e in events],
        )

    @staticmethod
    def _incident_out(row: sqlite3.Row, assignments: list[sqlite3.Row]) -> IncidentOut:
        needs = {Role(k): v for k, v in json.loads(row["needs"]).items()}
        coverage: dict[Role, Coverage] = {}
        for role in sorted(set(needs) | {Role(a["role"]) for a in assignments}):
            mine = [a for a in assignments if a["role"] == role.value]
            coverage[role] = Coverage(
                needed=needs.get(role, 0),
                offered=sum(a["status"] == AssignmentStatus.offered for a in mine),
                committed=sum(a["status"] in COMMITTED for a in mine),
                done=sum(a["status"] == AssignmentStatus.completed for a in mine),
            )
        uncovered = 0
        if row["status"] == "open":
            uncovered = sum(
                max(0, cov.needed - cov.offered - cov.committed - cov.done)
                for cov in coverage.values()
            )
        tri = json.loads(row["triage"])
        return IncidentOut(
            id=row["id"],
            text=row["text"],
            zone_id=row["zone_id"],
            location_detail=row["location_detail"],
            category=Category(row["category"]),
            severity=row["severity"],
            life_threat=bool(row["life_threat"]),
            needs=needs,
            coverage=coverage,
            uncovered=uncovered,
            triage=TriageOut(**tri) if tri else None,
            status=row["status"],
            close_reason=row["close_reason"],
            duplicate_of=row["duplicate_of"],
            reporter=row["reporter"],
            source=row["source"],
            reporter_on_telegram=row["reporter_chat_id"] is not None,
            latitude=row["latitude"],
            longitude=row["longitude"],
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            closed_at=row["closed_at"],
        )

    @staticmethod
    def _assignment_out(row: sqlite3.Row, delivery: str | None) -> AssignmentOut:
        data = dict(row)
        data["auto"] = bool(data["auto"])
        return AssignmentOut(**data, delivery=delivery)

    def preview_triage(self, text: str) -> TriagePreview:
        result = triage(text, self._zone_refs)
        return TriagePreview(
            category=result.category,
            severity=result.severity,
            life_threat=result.life_threat,
            needs=result.needs,
            zone_id=result.zone_id,
            explanation=result.explanation,
            matches=result.matches,
        )

    def candidates(self, incident_id: int) -> list[CandidateOut]:
        """Personal disponible y libre con algún rol que el aviso aún necesita."""
        state = self.snapshot()
        incident = next((i for i in state.incidents if i.id == incident_id), None)
        if incident is None:
            raise not_found(f"el aviso #{incident_id}")
        missing = {
            role
            for role, cov in incident.coverage.items()
            if cov.needed - cov.offered - cov.committed - cov.done > 0
        }
        result: list[CandidateOut] = []
        for actor in state.actors:
            if not actor.available or actor.active_assignment_id is not None:
                continue
            for role in actor.roles:
                if role in missing:
                    same = incident.zone_id is not None and actor.zone_id == incident.zone_id
                    result.append(
                        CandidateOut(
                            actor_id=actor.id,
                            name=actor.name,
                            role=role,
                            zone_id=actor.zone_id,
                            same_zone=same,
                        )
                    )
        result.sort(key=lambda x: (not x.same_zone, x.role.value, x.name.lower()))
        return result


class Unit:
    """Varias operaciones en una sola transacción del servicio (ver `Service.unit`).

    Cada comando va en su propio SAVEPOINT: si falla, se deshace solo ese comando y el resto
    (por ejemplo, la respuesta al usuario explicando el error) sigue adelante.
    """

    def __init__(self, service: Service, now: float) -> None:
        self.service = service
        self.conn = service.conn
        self.now = now

    def execute(self, command: c._Command, operator: Operator) -> dict[str, Any]:
        previous = self.service._previous_result(command, operator)
        if previous is not None:
            return {**previous, "duplicate": True}
        self.conn.execute("SAVEPOINT cmd")
        try:
            result = self.service._apply(command, operator, self.now)
        except BaseException:
            self.conn.execute("ROLLBACK TO cmd")
            self.conn.execute("RELEASE cmd")
            raise
        self.conn.execute("RELEASE cmd")
        return result

    def send(
        self,
        chat_id: int | str,
        message: Message,
        *,
        topic: str | None = None,
        mode: str = "send",
    ) -> None:
        self.service._enqueue(chat_id, message, self.now, topic=topic, mode=mode)

    def resend_card(self, assignment_id: int) -> None:
        """Envía otra copia de la tarjeta de la tarea (p. ej. con /tarea)."""
        self.service._notify_assignment(assignment_id, self.now, mode="send")

    def refresh_card(self, assignment_id: int) -> None:
        """Pone al día las copias de la tarjeta (tras pulsar un botón ya caducado)."""
        self.service._notify_assignment(assignment_id, self.now)

    def one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    def all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def write(self, sql: str, params: tuple = ()) -> None:
        self.conn.execute(sql, params)
