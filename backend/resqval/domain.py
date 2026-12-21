"""Vocabulario y reglas puras del dominio (sin E/S)."""

from __future__ import annotations

from enum import StrEnum


class DomainError(Exception):
    """Error de negocio con código estable para la API y la sala."""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def conflict(code: str, message: str) -> DomainError:
    return DomainError(code, message, 409)


def not_found(what: str) -> DomainError:
    return DomainError("not_found", f"No existe {what}.", 404)


class Role(StrEnum):
    sanitario = "sanitario"
    seguridad = "seguridad"
    bomberos = "bomberos"
    tecnico = "tecnico"
    staff = "staff"


ROLE_LABELS: dict[Role, str] = {
    Role.sanitario: "Sanitario",
    Role.seguridad: "Seguridad",
    Role.bomberos: "Bomberos",
    Role.tecnico: "Técnico",
    Role.staff: "Staff",
}


class Category(StrEnum):
    sanitaria = "sanitaria"
    seguridad = "seguridad"
    incendio = "incendio"
    aglomeracion = "aglomeracion"
    persona_perdida = "persona_perdida"
    tecnica = "tecnica"
    otra = "otra"


# Necesidades por defecto de cada categoría (rol → número de personas).
DEFAULT_NEEDS: dict[Category, dict[Role, int]] = {
    Category.sanitaria: {Role.sanitario: 1},
    Category.seguridad: {Role.seguridad: 1},
    Category.incendio: {Role.bomberos: 1, Role.seguridad: 1},
    Category.aglomeracion: {Role.seguridad: 2},
    Category.persona_perdida: {Role.staff: 1},
    Category.tecnica: {Role.tecnico: 1},
    Category.otra: {Role.staff: 1},
}


class Severity:
    """1 baja · 2 media · 3 alta · 4 crítica."""

    LOW, MEDIUM, HIGH, CRITICAL = 1, 2, 3, 4


class CloseReason(StrEnum):
    resolved = "resolved"
    false_alarm = "false_alarm"
    duplicate = "duplicate"


class AssignmentStatus(StrEnum):
    offered = "offered"
    accepted = "accepted"
    en_route = "en_route"
    on_scene = "on_scene"
    completed = "completed"
    declined = "declined"
    expired = "expired"
    cancelled = "cancelled"


ACTIVE_ASSIGNMENT = frozenset(
    {
        AssignmentStatus.offered,
        AssignmentStatus.accepted,
        AssignmentStatus.en_route,
        AssignmentStatus.on_scene,
    }
)


class AssignmentAction(StrEnum):
    accept = "accept"
    decline = "decline"
    en_route = "en_route"
    arrive = "arrive"
    complete = "complete"
    cancel = "cancel"


# Transiciones permitidas: (estado actual, acción) → estado nuevo.
# Aceptar, ponerse en camino (con ETA), llegar y terminar son hechos distintos.
TRANSITIONS: dict[tuple[AssignmentStatus, AssignmentAction], AssignmentStatus] = {
    (AssignmentStatus.offered, AssignmentAction.accept): AssignmentStatus.accepted,
    (AssignmentStatus.offered, AssignmentAction.decline): AssignmentStatus.declined,
    (AssignmentStatus.offered, AssignmentAction.cancel): AssignmentStatus.cancelled,
    (AssignmentStatus.accepted, AssignmentAction.en_route): AssignmentStatus.en_route,
    (AssignmentStatus.accepted, AssignmentAction.arrive): AssignmentStatus.on_scene,
    (AssignmentStatus.accepted, AssignmentAction.decline): AssignmentStatus.declined,
    (AssignmentStatus.accepted, AssignmentAction.cancel): AssignmentStatus.cancelled,
    (AssignmentStatus.en_route, AssignmentAction.en_route): AssignmentStatus.en_route,
    (AssignmentStatus.en_route, AssignmentAction.arrive): AssignmentStatus.on_scene,
    (AssignmentStatus.en_route, AssignmentAction.decline): AssignmentStatus.declined,
    (AssignmentStatus.en_route, AssignmentAction.cancel): AssignmentStatus.cancelled,
    (AssignmentStatus.on_scene, AssignmentAction.complete): AssignmentStatus.completed,
    (AssignmentStatus.on_scene, AssignmentAction.cancel): AssignmentStatus.cancelled,
}


def next_status(current: AssignmentStatus, action: AssignmentAction) -> AssignmentStatus:
    try:
        return TRANSITIONS[(current, action)]
    except KeyError:
        raise conflict(
            "invalid_transition",
            f"No se puede aplicar «{action.value}» a una asignación en estado «{current.value}».",
        ) from None


class ApprovalKind(StrEnum):
    """Acciones graves: nunca se ejecutan sin una decisión humana con rol de dirección."""

    evacuate = "evacuate"
    stop_show = "stop_show"
    request_external = "request_external"
    close_zone = "close_zone"


APPROVAL_LABELS: dict[ApprovalKind, str] = {
    ApprovalKind.evacuate: "Evacuar zona",
    ApprovalKind.stop_show: "Parar el espectáculo",
    ApprovalKind.request_external: "Pedir ayuda externa (112)",
    ApprovalKind.close_zone: "Cerrar zona",
}


class ApprovalStatus(StrEnum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"
    expired = "expired"


class OperatorRole(StrEnum):
    operador = "operador"
    director = "director"


DEFAULT_OFFER_TTL_SECONDS = 180
DEFAULT_APPROVAL_TTL_SECONDS = 600
LIFE_THREAT_APPROVAL_TTL_SECONDS = 180

# Telegram: el personal responde con un botón, así que el plazo es más corto y hay recordatorio
# a mitad de plazo. Sin respuesta (o con «No puedo») se ofrece a la siguiente persona.
TELEGRAM_OFFER_TTL_SECONDS = 90
INVITE_TTL_SECONDS = 48 * 3600
# Un ciudadano que vuelve a escribir en este plazo amplía su último aviso abierto.
CITIZEN_FOLLOWUP_SECONDS = 10 * 60
# Tras leer el QR de un sector, lo que escriba en este plazo se sitúa allí.
QR_ZONE_SECONDS = 30 * 60
# Límite de avisos nuevos por chat de ciudadano y hora (contra el abuso).
CITIZEN_MAX_REPORTS_PER_HOUR = 5
