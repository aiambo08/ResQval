"""Textos y botones que reciben el personal y los ciudadanos (sin E/S).

Los botones llevan `data` corto (máx. 64 bytes en Telegram):
- personal: `a:<asignación>:<acción>` y `a:<asignación>:eta:<minutos>`;
- ciudadano: `z:<aviso>:<zona>` para confirmar dónde está.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from resqval.channels import Button, Message
from resqval.domain import ROLE_LABELS, AssignmentAction, AssignmentStatus, Category, Role
from resqval.triage import SEVERITY_LABELS

ETA_CHOICES = (2, 5, 10)

CATEGORY_LABELS = {
    Category.sanitaria: "Sanitaria",
    Category.seguridad: "Seguridad",
    Category.incendio: "Incendio",
    Category.aglomeracion: "Aglomeración",
    Category.persona_perdida: "Persona perdida",
    Category.tecnica: "Técnica",
    Category.otra: "Otra",
}


@dataclass(frozen=True)
class CardData:
    assignment_id: int
    incident_id: int
    status: AssignmentStatus
    role: Role
    ttl_seconds: int | None
    eta_minutes: int | None
    end_reason: str
    category: Category
    severity: int
    life_threat: bool
    zone_name: str | None
    location_detail: str
    text: str
    latitude: float | None = None
    longitude: float | None = None


def assignment_button(assignment_id: int, action: AssignmentAction, eta: int | None = None) -> str:
    base = f"a:{assignment_id}:{action.value}"
    return f"a:{assignment_id}:eta:{eta}" if eta is not None else base


def parse_assignment_button(data: str) -> tuple[int, AssignmentAction, int | None] | None:
    parts = data.split(":")
    try:
        if len(parts) == 4 and parts[0] == "a" and parts[2] == "eta":
            return int(parts[1]), AssignmentAction.en_route, int(parts[3])
        if len(parts) == 3 and parts[0] == "a":
            return int(parts[1]), AssignmentAction(parts[2]), None
    except ValueError:
        return None
    return None


def zone_button(incident_id: int, zone_id: str) -> str:
    return f"z:{incident_id}:{zone_id}"


def parse_zone_button(data: str) -> tuple[int, str] | None:
    parts = data.split(":", 2)
    if len(parts) == 3 and parts[0] == "z" and parts[1].isdigit() and parts[2]:
        return int(parts[1]), parts[2]
    return None


def map_link(latitude: float, longitude: float) -> str:
    return f"https://www.openstreetmap.org/?mlat={latitude:.6f}&mlon={longitude:.6f}#map=19/{latitude:.6f}/{longitude:.6f}"


# ---------------------------------------------------------------------- personal


def _incident_block(d: CardData) -> str:
    vital = " · <b>RIESGO VITAL</b>" if d.life_threat else ""
    where = escape(d.zone_name) if d.zone_name else "zona sin confirmar"
    if d.location_detail:
        where += f" — {escape(d.location_detail)}"
    lines = [
        f"<b>Aviso #{d.incident_id}</b> · {CATEGORY_LABELS[d.category]} · "
        f"gravedad {SEVERITY_LABELS[d.severity].lower()}{vital}",
        f"📍 {where}",
    ]
    if d.latitude is not None and d.longitude is not None:
        lines.append(f'<a href="{map_link(d.latitude, d.longitude)}">Ver ubicación en el mapa</a>')
    lines.append(f"\n«{escape(d.text)}»")
    return "\n".join(lines)


def assignment_card(d: CardData, *, reminder: bool = False) -> Message:
    """Tarjeta de una tarea: se edita en su sitio a medida que avanza."""
    role = ROLE_LABELS[d.role]
    s = AssignmentStatus
    a = AssignmentAction
    aid = d.assignment_id
    buttons: list[list[Button]] = []
    if d.status == s.offered:
        if reminder:
            head, limit = "⏰ <b>Recordatorio: tarea sin responder</b>", ""
        else:
            head = "🚨 <b>Nueva tarea</b>"
            limit = f" Responde en menos de {d.ttl_seconds} s." if d.ttl_seconds else ""
        foot = f"Te la ofrecemos como <b>{role}</b>.{limit}"
        buttons = [
            [
                Button("✅ Acepto", assignment_button(aid, a.accept)),
                Button("❌ No puedo", assignment_button(aid, a.decline)),
            ]
        ]
    elif d.status == s.accepted:
        head = "✅ <b>Tarea aceptada</b>"
        foot = "Cuando salgas, indica cuánto tardarás:"
        buttons = [
            [Button(f"🚶 {m} min", assignment_button(aid, a.en_route, m)) for m in ETA_CHOICES],
            [
                Button("📍 He llegado", assignment_button(aid, a.arrive)),
                Button("No puedo ir", assignment_button(aid, a.decline)),
            ],
        ]
    elif d.status == s.en_route:
        head = f"🚶 <b>En camino</b> (llegada en ~{d.eta_minutes} min)"
        foot = "Pulsa al llegar."
        buttons = [
            [Button("📍 He llegado", assignment_button(aid, a.arrive))],
            [Button(f"ETA {m} min", assignment_button(aid, a.en_route, m)) for m in ETA_CHOICES],
            [Button("No puedo ir", assignment_button(aid, a.decline))],
        ]
    elif d.status == s.on_scene:
        head = "📍 <b>En el lugar</b>"
        foot = "Escribe aquí lo que veas: llega a la sala como nota. Pulsa al terminar."
        buttons = [[Button("🏁 Terminado", assignment_button(aid, a.complete))]]
    elif d.status == s.completed:
        head, foot = "🏁 <b>Tarea terminada</b>", "Gracias."
    elif d.status == s.declined:
        head, foot = "❌ <b>Tarea rechazada</b>", "El puesto de mando buscará a otra persona."
    elif d.status == s.expired:
        head = "⌛ <b>Tarea caducada</b>"
        foot = "No llegó respuesta a tiempo; se ha ofrecido a otra persona."
    else:
        reason = f" ({escape(d.end_reason)})" if d.end_reason else ""
        head, foot = "🚫 <b>Tarea cancelada</b>", f"El puesto de mando la ha cancelado{reason}."
    return Message(f"{head}\n\n{_incident_block(d)}\n\n{foot}", buttons)


def staff_welcome(name: str, roles: list[Role], festival: str) -> Message:
    labels = ", ".join(ROLE_LABELS[r] for r in roles)
    return Message(
        f"👋 Hola, <b>{escape(name)}</b>. Quedas vinculado/a a ResQval en "
        f"<b>{escape(festival)}</b> como {labels}.\n\n"
        "Aquí recibirás las tareas con botones para responder. Además:\n"
        "• Escribe un texto durante una tarea para enviarlo como nota.\n"
        "• Sin tarea activa, lo que escribas se registra como aviso nuevo.\n"
        "• /disponible y /nodisponible cambian tu estado de turno.\n"
        "• /tarea muestra tu tarea actual · /salir te desvincula."
    )


def staff_help() -> Message:
    return Message(
        "Comandos: /tarea (tu tarea actual), /disponible, /nodisponible, /salir.\n"
        "Durante una tarea, lo que escribas llega a la sala como nota."
    )


# ---------------------------------------------------------------------- ciudadanos


def citizen_welcome(festival: str) -> Message:
    return Message(
        f"Hola. Este es el canal de avisos del puesto de mando de <b>{escape(festival)}</b>.\n\n"
        "Escribe <b>qué pasa y dónde</b> (por ejemplo: «chica mareada junto a los baños»). "
        "También puedes enviar tu ubicación con 📎 → Ubicación.\n\n"
        "⚠️ Si hay riesgo para la vida, llama también al <b>112</b>."
    )


def citizen_ack(incident_id: int, zone_name: str | None) -> Message:
    where = f" en <b>{escape(zone_name)}</b>" if zone_name else ""
    return Message(
        f"✅ Aviso <b>#{incident_id}</b> recibido{where}. El puesto de mando ya lo está viendo.\n"
        "Si tienes más datos, escríbelos aquí. Para otro problema distinto, envía /nuevo."
    )


def citizen_ask_zone(incident_id: int, zones: list[tuple[str, str]]) -> Message:
    rows: list[list[Button]] = []
    for i in range(0, len(zones), 2):
        rows.append([Button(name, zone_button(incident_id, zid)) for zid, name in zones[i : i + 2]])
    return Message(
        "📍 <b>¿Dónde estás?</b> Elige la zona más cercana o envía tu ubicación (📎 → Ubicación).",
        rows,
    )


def citizen_note_added(incident_id: int) -> Message:
    return Message(
        f"📝 Añadido a tu aviso <b>#{incident_id}</b>. Si es otro problema, envía /nuevo."
    )


def citizen_location_saved(incident_id: int | None) -> Message:
    if incident_id is None:
        return Message("📍 Ubicación guardada. Ahora cuéntanos qué pasa.")
    return Message(f"📍 Ubicación añadida a tu aviso <b>#{incident_id}</b>. Gracias.")


def citizen_zone_saved(incident_id: int, zone_name: str) -> Message:
    return Message(f"📍 Zona <b>{escape(zone_name)}</b> anotada en tu aviso #{incident_id}.")


def citizen_help_coming(incident_id: int) -> Message:
    return Message(f"🚑 Hay personal asignado a tu aviso <b>#{incident_id}</b>.")


def citizen_closed(incident_id: int) -> Message:
    return Message(
        f"El puesto de mando ha cerrado tu aviso <b>#{incident_id}</b>. "
        "Si sigue pasando algo, escríbenos de nuevo."
    )


def citizen_new_ready() -> Message:
    return Message("De acuerdo. Cuéntanos el nuevo problema y dónde estás.")


def citizen_rate_limited() -> Message:
    return Message(
        "Has enviado muchos avisos en poco tiempo. Si es urgente, llama al <b>112</b> "
        "o acude a cualquier miembro del personal."
    )


def unsupported_content() -> Message:
    return Message("Por ahora solo entiendo texto y ubicación. Escribe qué pasa y dónde.")


def plain(text: str) -> Message:
    return Message(escape(text))
