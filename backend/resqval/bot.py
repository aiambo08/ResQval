"""Bot de Telegram: traduce cada *update* en comandos del servicio y respuestas en el outbox.

No guarda estado propio ni decide nada: lo que pasa en el móvil entra como un comando más
(con su autor: personal o ciudadano) y el servicio aplica las mismas reglas que en la sala.
Cada update se procesa en una sola transacción y una sola vez (`telegram_updates`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from resqval import commands as c
from resqval import messages as msg
from resqval.auth import Operator, citizen_operator, staff_operator
from resqval.domain import (
    ACTIVE_ASSIGNMENT,
    CITIZEN_FOLLOWUP_SECONDS,
    CITIZEN_MAX_REPORTS_PER_HOUR,
    QR_ZONE_SECONDS,
    AssignmentAction,
    DomainError,
)
from resqval.service import Service, Unit

log = logging.getLogger("resqval.bot")

MAX_TEXT = 2000
ANSWERS = {
    AssignmentAction.accept: "Aceptada. ¡Gracias!",
    AssignmentAction.decline: "Anotado: no puedes.",
    AssignmentAction.en_route: "Anotado: en camino.",
    AssignmentAction.arrive: "Llegada registrada.",
    AssignmentAction.complete: "Tarea terminada. ¡Gracias!",
}


@dataclass(frozen=True)
class CallbackAnswer:
    """Respuesta breve a un botón (Telegram la muestra como aviso emergente)."""

    callback_id: str
    text: str


class Bot:
    def __init__(self, service: Service) -> None:
        self.service = service

    def handle_safe(self, update: dict[str, Any]) -> CallbackAnswer | None:
        """Como `handle`, pero un fallo inesperado se registra y no se propaga: si no,
        Telegram reintentaría el mismo update indefinidamente."""
        try:
            return self.handle(update)
        except Exception:  # noqa: BLE001
            log.exception("Fallo al procesar el update %s", update.get("update_id"))
            return None

    def handle(self, update: dict[str, Any]) -> CallbackAnswer | None:
        update_id = update.get("update_id")
        if not isinstance(update_id, int):
            return None
        edited = update.get("edited_message")
        if isinstance(edited, dict):
            # Ubicación en directo: llega cada pocos segundos, así que ni toca la base de datos
            # ni hace recargar la sala. La hora de la edición ya evita duplicados.
            self._live_location(edited)
            return None
        with self.service.unit() as u:
            seen = u.one("SELECT 1 FROM telegram_updates WHERE update_id = ?", (update_id,))
            if seen:
                return None
            u.write(
                "INSERT INTO telegram_updates (update_id, at) VALUES (?, ?)", (update_id, u.now)
            )
            if isinstance(update.get("callback_query"), dict):
                return self._callback(u, update_id, update["callback_query"])
            if isinstance(update.get("message"), dict):
                self._message(u, update_id, update["message"])
        return None

    def _live_location(self, m: dict[str, Any]) -> str | None:
        """Anota la posición de alguien del personal. Devuelve el resultado o None."""
        chat_id = (m.get("chat") or {}).get("id")
        location = _location(m)
        if location is None or not isinstance(chat_id, int):
            return None
        with self.service.lock:
            actor = self.service.conn.execute(
                "SELECT id FROM actors WHERE telegram_chat_id = ?", (chat_id,)
            ).fetchone()
        if actor is None:
            return None
        reading = {
            "t": m.get("edit_date") or m.get("date"),
            "lat": location[0],
            "lon": location[1],
            "acc": m["location"].get("horizontal_accuracy"),
        }
        return self.service.crowd.ingest_staff(actor["id"], reading, "telegram")

    # ------------------------------------------------------------------ mensajes

    def _message(self, u: Unit, update_id: int, m: dict[str, Any]) -> None:
        chat = m.get("chat") or {}
        if chat.get("type") != "private" or not isinstance(chat.get("id"), int):
            return  # grupos y canales: el bot solo atiende conversaciones privadas
        chat_id: int = chat["id"]
        sender = m.get("from") or {}
        name = str(sender.get("first_name") or "").strip()[:40]
        text = str(m.get("text") or m.get("caption") or "").strip()
        actor = u.one("SELECT * FROM actors WHERE telegram_chat_id = ?", (chat_id,))
        cid = f"telegram-{update_id}"

        if text.startswith("/"):
            command, _, arg = text.partition(" ")
            command = command.split("@", 1)[0].lower()
            arg = arg.strip()
            if command == "/start" and self._is_zone_code(arg):
                self._zone_code(u, cid, chat_id, name, arg[2:], actor)
            elif command == "/start" and arg:
                self._link(u, cid, chat_id, name, arg, actor)
            elif actor is not None:
                self._staff_command(u, cid, actor, command)
            else:
                self._citizen_command(u, chat_id, command)
            return
        if actor is not None:
            self._staff_message(u, cid, actor, m, text)
        else:
            self._citizen_message(u, cid, chat_id, name, m, text)

    def _is_zone_code(self, arg: str) -> bool:
        """`z-<zona>`: lo que lleva el QR pegado en cada sector (t.me/<bot>?start=z-sector_112)."""
        return arg.startswith("z-") and any(z.id == arg[2:] for z in self.service.festival.zones)

    def _zone_code(
        self, u: Unit, cid: str, chat_id: int, name: str, zone_id: str, actor: Any | None
    ) -> None:
        zone_name = self.service.festival.zone_name(zone_id)
        if actor is not None:  # el personal ficha así su puesto, aunque no comparta ubicación
            u.execute(
                c.UpdateActor(
                    command_id=cid,
                    actor_id=actor["id"],
                    expected_version=actor["version"],
                    zone_id=zone_id,
                ),
                self._staff_op(actor),
            )
            u.send(chat_id, msg.staff_at_zone(zone_name))
            return
        u.write(
            "INSERT INTO telegram_chats (chat_id, name, last_message_at, pending_zone,"
            " pending_zone_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT (chat_id) DO UPDATE SET"
            " name = excluded.name, last_message_at = excluded.last_message_at,"
            " last_incident_id = NULL, pending_zone = excluded.pending_zone,"
            " pending_zone_at = excluded.pending_zone_at",
            (chat_id, name, u.now, zone_id, u.now),
        )
        u.send(chat_id, msg.citizen_at_zone(zone_id, zone_name))

    def _link(
        self, u: Unit, cid: str, chat_id: int, name: str, code: str, actor: Any | None
    ) -> None:
        op = (
            staff_operator(actor["id"], actor["name"], chat_id)
            if actor is not None
            else citizen_operator(chat_id, name)
        )
        try:
            u.execute(c.LinkTelegram(command_id=cid, code=code[:64], chat_id=chat_id), op)
        except DomainError as exc:
            u.send(chat_id, msg.plain(exc.message))

    # --- personal

    def _staff_op(self, actor: Any) -> Operator:
        return staff_operator(actor["id"], actor["name"], actor["telegram_chat_id"])

    def _active_assignment(self, u: Unit, actor_id: int) -> Any | None:
        marks = ",".join("?" * len(ACTIVE_ASSIGNMENT))
        return u.one(
            f"SELECT * FROM assignments WHERE actor_id = ? AND status IN ({marks})",
            (actor_id, *sorted(s.value for s in ACTIVE_ASSIGNMENT)),
        )

    def _staff_command(self, u: Unit, cid: str, actor: Any, command: str) -> None:
        chat_id = actor["telegram_chat_id"]
        op = self._staff_op(actor)
        if command in ("/disponible", "/nodisponible"):
            available = command == "/disponible"
            u.execute(
                c.UpdateActor(
                    command_id=cid,
                    actor_id=actor["id"],
                    expected_version=actor["version"],
                    available=available,
                ),
                op,
            )
            text = "Estás disponible para recibir tareas." if available else "Estás fuera de turno."
            if not available and self._active_assignment(u, actor["id"]):
                text += " Tu tarea actual sigue activa."
            u.send(chat_id, msg.plain(text))
        elif command == "/tarea":
            task = self._active_assignment(u, actor["id"])
            if task is None:
                u.send(chat_id, msg.plain("No tienes ninguna tarea activa."))
            else:
                u.resend_card(task["id"])
        elif command == "/salir":
            u.execute(c.UnlinkTelegram(command_id=cid, actor_id=actor["id"]), op)
        else:
            u.send(chat_id, msg.staff_help())

    def _staff_message(self, u: Unit, cid: str, actor: Any, m: dict[str, Any], text: str) -> None:
        chat_id = actor["telegram_chat_id"]
        op = self._staff_op(actor)
        task = self._active_assignment(u, actor["id"])
        location = _location(m)
        if location:
            outcome = self._live_location(m)
            if (m.get("location") or {}).get("live_period"):
                ok = outcome in ("accepted", "duplicate", "jump")
                reason = (
                    "la señal es muy imprecisa"
                    if outcome == "inaccurate"
                    else "el recinto no tiene coordenadas"
                    if self.service.plan.georef is None
                    else "la ubicación no es válida"
                )
                u.send(chat_id, msg.staff_live_location(ok, reason))
                return
            if task is None:
                u.send(chat_id, msg.staff_share_live())
                return
        if location and task is not None:
            lat, lon = location
            note = f"📍 Ubicación de {actor['name']}: {msg.map_link(lat, lon)}"
            u.execute(c.AddNote(command_id=cid, incident_id=task["incident_id"], text=note), op)
            sent = f"Ubicación enviada a la sala (aviso #{task['incident_id']})."
            u.send(chat_id, msg.plain(sent))
            return
        if not text:
            u.send(chat_id, msg.unsupported_content())
            return
        if task is not None:
            note = text[:MAX_TEXT]
            u.execute(c.AddNote(command_id=cid, incident_id=task["incident_id"], text=note), op)
            u.send(chat_id, msg.plain(f"📝 Nota añadida al aviso #{task['incident_id']}."))
            return
        # Sin tarea activa: lo que escribe el personal es un aviso nuevo.
        zone = self.service.preview_triage(text[:MAX_TEXT]).zone_id or actor["zone_id"]
        result = u.execute(
            c.CreateIncident(
                command_id=cid, text=text[:MAX_TEXT], zone_id=zone, reporter=actor["name"]
            ),
            op,
        )
        zone_name = self.service.festival.zone_name(zone) if zone else None
        u.send(chat_id, msg.citizen_ack(result["incident_id"], zone_name))

    # --- ciudadanos

    def _citizen_command(self, u: Unit, chat_id: int, command: str) -> None:
        if command == "/nuevo":
            u.write(
                "UPDATE telegram_chats SET last_incident_id = NULL WHERE chat_id = ?", (chat_id,)
            )
            u.send(chat_id, msg.citizen_new_ready())
        else:
            u.send(chat_id, msg.citizen_welcome(self.service.festival.name))

    def _citizen_message(
        self, u: Unit, cid: str, chat_id: int, name: str, m: dict[str, Any], text: str
    ) -> None:
        op = citizen_operator(chat_id, name)
        chat = u.one("SELECT * FROM telegram_chats WHERE chat_id = ?", (chat_id,))
        u.write(
            "INSERT INTO telegram_chats (chat_id, name, last_message_at) VALUES (?, ?, ?)"
            " ON CONFLICT (chat_id) DO UPDATE SET name = excluded.name,"
            " last_message_at = excluded.last_message_at",
            (chat_id, name, u.now),
        )
        # ¿Sigue la conversación sobre su último aviso?
        current = None
        if chat is not None and chat["last_incident_id"] is not None:
            inc = u.one(
                "SELECT id, version, status, zone_id FROM incidents WHERE id = ?",
                (chat["last_incident_id"],),
            )
            recent = u.now - chat["last_message_at"] <= CITIZEN_FOLLOWUP_SECONDS
            if inc is not None and inc["status"] == "open" and recent:
                current = inc

        location = _location(m)
        if location:
            lat, lon = location
            if current is not None:
                u.execute(
                    c.UpdateIncident(
                        command_id=cid,
                        incident_id=current["id"],
                        expected_version=current["version"],
                        latitude=lat,
                        longitude=lon,
                    ),
                    op,
                )
                u.send(chat_id, msg.citizen_location_saved(current["id"]))
            else:
                u.write(
                    "UPDATE telegram_chats SET pending_latitude = ?, pending_longitude = ?"
                    " WHERE chat_id = ?",
                    (lat, lon, chat_id),
                )
                u.send(chat_id, msg.citizen_location_saved(None))
            return
        if not text:
            u.send(chat_id, msg.unsupported_content())
            return
        if current is not None:
            u.execute(
                c.AddNote(command_id=cid, incident_id=current["id"], text=text[:MAX_TEXT]), op
            )
            zone = self.service.preview_triage(text[:MAX_TEXT]).zone_id
            if current["zone_id"] is None and zone is not None:
                # Contesta con su sector a «¿Dónde estás?».
                u.execute(
                    c.UpdateIncident(
                        command_id=f"{cid}-zone",
                        incident_id=current["id"],
                        expected_version=current["version"],
                        zone_id=zone,
                    ),
                    op,
                )
                zone_name = self.service.festival.zone_name(zone)
                u.send(chat_id, msg.citizen_zone_saved(current["id"], zone_name))
                return
            u.send(chat_id, msg.citizen_note_added(current["id"]))
            return

        zone = None
        if chat is not None and chat["pending_zone"] is not None:
            recent = u.now - (chat["pending_zone_at"] or 0) <= QR_ZONE_SECONDS
            known = self._is_zone_code(f"z-{chat['pending_zone']}")
            # Si el texto nombra otro sitio, manda el texto.
            if recent and known and not self.service.preview_triage(text[:MAX_TEXT]).zone_id:
                zone = chat["pending_zone"]
        self._report(u, cid, chat_id, op, text, zone, chat)

    def _report(
        self,
        u: Unit,
        cid: str,
        chat_id: int,
        op: Operator,
        text: str,
        zone: str | None,
        chat: Any | None,
    ) -> int | None:
        """Crea el aviso de un ciudadano y le responde. None si ha superado el límite."""
        recent_reports = u.one(
            "SELECT COUNT(*) AS n FROM incidents WHERE reporter_chat_id = ? AND created_at > ?",
            (chat_id, u.now - 3600),
        )
        if recent_reports and recent_reports["n"] >= CITIZEN_MAX_REPORTS_PER_HOUR:
            u.send(chat_id, msg.citizen_rate_limited())
            return None

        result = u.execute(c.CreateIncident(command_id=cid, text=text[:MAX_TEXT], zone_id=zone), op)
        iid = result["incident_id"]
        if chat is not None and chat["pending_latitude"] is not None:
            u.execute(
                c.UpdateIncident(
                    command_id=f"{cid}-loc",
                    incident_id=iid,
                    expected_version=1,
                    latitude=chat["pending_latitude"],
                    longitude=chat["pending_longitude"],
                ),
                op,
            )
        u.write(
            "UPDATE telegram_chats SET last_incident_id = ?, pending_latitude = NULL,"
            " pending_longitude = NULL, pending_zone = NULL WHERE chat_id = ?",
            (iid, chat_id),
        )
        saved = u.one("SELECT zone_id FROM incidents WHERE id = ?", (iid,))
        zone_id = saved["zone_id"] if saved else None
        zone_name = self.service.festival.zone_name(zone_id) if zone_id else None
        u.send(chat_id, msg.citizen_ack(iid, zone_name))
        if zone_id is None:
            zones = [(z.id, z.name) for z in self.service.festival.zones]
            u.send(chat_id, msg.citizen_ask_zone(iid, zones), topic=f"ask-zone:{iid}")
        return iid

    # ------------------------------------------------------------------ botones

    def _callback(self, u: Unit, update_id: int, cq: dict[str, Any]) -> CallbackAnswer | None:
        callback_id = str(cq.get("id") or "")
        user_id = (cq.get("from") or {}).get("id")
        data = str(cq.get("data") or "")
        if not callback_id or not isinstance(user_id, int):
            return None
        cid = f"telegram-{update_id}"
        parsed = msg.parse_assignment_button(data)
        if parsed is not None:
            return CallbackAnswer(callback_id, self._assignment_button(u, cid, user_id, *parsed))
        zone = msg.parse_zone_button(data)
        if zone is not None:
            return CallbackAnswer(callback_id, self._zone_button(u, cid, user_id, cq, *zone))
        quick = msg.parse_quick_button(data)
        if quick is not None:
            return CallbackAnswer(callback_id, self._quick_button(u, cid, user_id, cq, *quick))
        return CallbackAnswer(callback_id, "")

    def _quick_button(
        self, u: Unit, cid: str, user_id: int, cq: dict[str, Any], zone_id: str, text: str
    ) -> str:
        if not self._is_zone_code(f"z-{zone_id}"):
            return "Ese código es de otro evento. Escribe qué pasa y dónde."
        name = str((cq.get("from") or {}).get("first_name") or "").strip()[:40]
        chat = u.one("SELECT * FROM telegram_chats WHERE chat_id = ?", (user_id,))
        if chat is None:
            return "Escribe /start y cuéntanos qué pasa."
        if chat["last_incident_id"] is not None and u.now - chat["last_message_at"] <= 60:
            return "Ya tenemos tu aviso. Si es otro problema, envía /nuevo."
        u.write("UPDATE telegram_chats SET last_message_at = ? WHERE chat_id = ?", (u.now, user_id))
        op = citizen_operator(user_id, name)
        iid = self._report(u, cid, user_id, op, text, zone_id, chat)
        return f"Aviso #{iid} enviado." if iid else "Demasiados avisos seguidos."

    def _assignment_button(
        self,
        u: Unit,
        cid: str,
        user_id: int,
        assignment_id: int,
        action: AssignmentAction,
        eta: int | None,
    ) -> str:
        actor = u.one("SELECT * FROM actors WHERE telegram_chat_id = ?", (user_id,))
        row = u.one("SELECT * FROM assignments WHERE id = ?", (assignment_id,))
        if actor is None or row is None or row["actor_id"] != actor["id"]:
            return "Esta tarea ya no está a tu nombre."
        try:
            u.execute(
                c.UpdateAssignment(
                    command_id=cid,
                    assignment_id=assignment_id,
                    expected_version=row["version"],
                    action=action,
                    eta_minutes=eta,
                ),
                self._staff_op(actor),
            )
        except DomainError as exc:
            # Botón de una tarjeta antigua: se pone al día para que muestre el estado real.
            u.refresh_card(assignment_id)
            if exc.code == "invalid_transition":
                return "Esa tarea ya cambió; mira la tarjeta actualizada."
            return exc.message[:190]
        if action == AssignmentAction.en_route and eta is not None:
            return f"Anotado: en camino, llegada en ~{eta} min."
        return ANSWERS.get(action, "Anotado.")

    def _zone_button(
        self, u: Unit, cid: str, user_id: int, cq: dict[str, Any], incident_id: int, zone_id: str
    ) -> str:
        name = str((cq.get("from") or {}).get("first_name") or "").strip()[:40]
        inc = u.one(
            "SELECT id, version, zone_id, reporter_chat_id FROM incidents WHERE id = ?",
            (incident_id,),
        )
        topic = f"ask-zone:{incident_id}"
        if inc is None or inc["reporter_chat_id"] != user_id:
            return "Ese aviso no es tuyo."
        if inc["zone_id"] is not None:
            zone_name = self.service.festival.zone_name(inc["zone_id"])
            saved = msg.citizen_zone_saved(incident_id, zone_name)
            u.send(user_id, saved, topic=topic, mode="edit")
            return "La zona ya estaba anotada."
        try:
            u.execute(
                c.UpdateIncident(
                    command_id=cid,
                    incident_id=incident_id,
                    expected_version=inc["version"],
                    zone_id=zone_id,
                ),
                citizen_operator(user_id, name),
            )
        except DomainError as exc:
            return exc.message[:190]
        zone_name = self.service.festival.zone_name(zone_id)
        u.send(user_id, msg.citizen_zone_saved(incident_id, zone_name), topic=topic, mode="edit")
        return "Zona anotada. ¡Gracias!"


def _location(m: dict[str, Any]) -> tuple[float, float] | None:
    loc = m.get("location")
    if not isinstance(loc, dict):
        return None
    try:
        lat, lon = float(loc["latitude"]), float(loc["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    if -90 <= lat <= 90 and -180 <= lon <= 180:
        return lat, lon
    return None
