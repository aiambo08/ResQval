"""Autoridad única del estado operativo: aplica comandos con sus invariantes sobre SQLite."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from resqval import commands as c
from resqval.auth import Operator, hash_token
from resqval.db import connect, migrate
from resqval.domain import (
    ACTIVE_ASSIGNMENT,
    APPROVAL_LABELS,
    DEFAULT_APPROVAL_TTL_SECONDS,
    LIFE_THREAT_APPROVAL_TTL_SECONDS,
    ROLE_LABELS,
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
    TriageOut,
    TriagePreview,
    ZoneOut,
)
from resqval.triage import SEVERITY_LABELS, ZoneRef, triage

ACTIVE_SQL = "('offered', 'accepted', 'en_route', 'on_scene')"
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


class Service:
    def __init__(
        self,
        db_path: Path | str,
        festival: Festival,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.conn = connect(db_path)
        self.lock = threading.RLock()
        self.clock = clock
        self.festival = festival
        with self.lock:
            migrate(self.conn)
            self._sync_zones()
            self.revision = self._read_revision()
        self._zone_refs = [ZoneRef(z.id, z.name, tuple(z.aliases)) for z in festival.zones]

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
        content = command.model_dump(mode="json", exclude={"command_id"})
        content_hash = hashlib.sha256(_json([operator.id, content]).encode()).hexdigest()
        with self.lock:
            previous = self.conn.execute(
                "SELECT content_hash, result FROM commands WHERE id = ?", (command.command_id,)
            ).fetchone()
            if previous:
                if previous["content_hash"] != content_hash:
                    raise conflict(
                        "command_id_reused",
                        "Ese identificador de comando ya se usó con otro contenido.",
                    )
                stored = json.loads(previous["result"])
                return c.CommandResult(**{**stored, "duplicate": True, "revision": self.revision})
            with self._tx() as now:
                self._expire(now)
                handler = getattr(self, f"_cmd_{command.type}")  # type: ignore[attr-defined]
                result: dict[str, int] = handler(command, operator, now)
                self.conn.execute(
                    "INSERT INTO commands (id, operator, content_hash, result, at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (command.command_id, operator.id, content_hash, _json(result), now),
                )
            return c.CommandResult(revision=self.revision, **result)

    def maintain(self) -> bool:
        """Caduca ofertas y aprobaciones vencidas. Devuelve True si cambió algo."""
        before = self.revision
        with self._tx() as now:
            self._expire(now)
        return self.revision != before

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
        cur = self.conn.execute(
            "INSERT INTO incidents (text, zone_id, location_detail, category, severity,"
            " life_threat, needs, triage, status, reporter, source, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, 'sala', ?, ?)",
            (
                cmd.text.strip(),
                zone_id,
                cmd.location_detail.strip(),
                category.value,
                severity,
                int(life),
                _json(self._clean_needs(needs)),
                _json(triage_doc),
                cmd.reporter.strip(),
                now,
                now,
            ),
        )
        iid = int(cur.lastrowid or 0)
        vital = " · RIESGO VITAL" if life else ""
        self._event(
            now,
            op,
            "incident.created",
            iid,
            f"Aviso #{iid} ({category.value}, gravedad {SEVERITY_LABELS[severity]}{vital})",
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
        try:
            cur = self.conn.execute(
                "INSERT INTO assignments (incident_id, actor_id, role, status, offered_at,"
                " expires_at) VALUES (?, ?, ?, 'offered', ?, ?)",
                (inc["id"], actor["id"], cmd.role.value, now, now + cmd.ttl_seconds),
            )
        except sqlite3.IntegrityError:
            raise conflict("actor_busy", f"{actor['name']} ya tiene una tarea activa.") from None
        asg_id = int(cur.lastrowid or 0)
        self._event(
            now,
            op,
            "assignment.offered",
            inc["id"],
            f"Tarea ofrecida a {actor['name']} ({ROLE_LABELS[cmd.role]})",
        )
        return {"incident_id": inc["id"], "assignment_id": asg_id, "actor_id": actor["id"]}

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
        return key

    def _event(
        self, now: float, op: Operator | None, kind: str, incident_id: int | None, summary: str
    ) -> None:
        self.conn.execute(
            "INSERT INTO events (at, operator, kind, incident_id, summary) VALUES (?, ?, ?, ?, ?)",
            (now, op.name if op else "sistema", kind, incident_id, summary),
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
            revision = self.revision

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
                    version=a["version"],
                )
                for a in actors
            ],
            incidents=[self._incident_out(i, by_incident.get(i["id"], [])) for i in incidents],
            assignments=[self._assignment_out(a) for a in assignments],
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
            )
        uncovered = 0
        if row["status"] == "open":
            uncovered = sum(
                max(0, cov.needed - cov.offered - cov.committed) for cov in coverage.values()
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
            version=row["version"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            closed_at=row["closed_at"],
        )

    @staticmethod
    def _assignment_out(row: sqlite3.Row) -> AssignmentOut:
        data = dict(row)
        return AssignmentOut(**data)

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
            if cov.needed - cov.offered - cov.committed > 0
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
