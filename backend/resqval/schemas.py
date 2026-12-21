"""Modelos de salida de la API (también generan los tipos TypeScript de la sala)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from resqval.domain import (
    ApprovalKind,
    ApprovalStatus,
    AssignmentStatus,
    Category,
    CloseReason,
    OperatorRole,
    Role,
)
from resqval.osm import OsmPlace


class ZoneOut(BaseModel):
    id: str
    name: str
    kind: str


class ActorOut(BaseModel):
    id: int
    name: str
    roles: list[Role]
    zone_id: str | None
    phone: str | None
    device_id: str | None
    available: bool
    active_assignment_id: int | None
    telegram_linked: bool
    # Invitación vigente para vincular Telegram (enlace t.me/<bot>?start=<código>).
    invite_code: str | None
    invite_expires_at: float | None
    version: int


class Coverage(BaseModel):
    needed: int
    offered: int
    committed: int
    # Tareas ya terminadas: su necesidad quedó atendida (no se vuelve a pedir a nadie).
    done: int


class TriageOut(BaseModel):
    explanation: str
    matches: list[str]
    suggested_category: Category
    suggested_severity: int
    suggested_life_threat: bool


class IncidentOut(BaseModel):
    id: int
    text: str
    zone_id: str | None
    location_detail: str
    category: Category
    severity: int
    life_threat: bool
    needs: dict[Role, int]
    coverage: dict[Role, Coverage]
    uncovered: int
    triage: TriageOut | None
    status: str
    close_reason: CloseReason | None
    duplicate_of: int | None
    reporter: str
    source: str
    # Quien avisó por Telegram recibe acuse y el cierre en su chat.
    reporter_on_telegram: bool
    latitude: float | None
    longitude: float | None
    # Punto en el plano del recinto (metros y planta), si se conoce.
    x: float | None
    y: float | None
    level: int | None
    version: int
    created_at: float
    updated_at: float
    closed_at: float | None


class AssignmentOut(BaseModel):
    id: int
    incident_id: int
    actor_id: int
    actor_name: str
    role: Role
    status: AssignmentStatus
    eta_minutes: int | None
    offered_at: float
    expires_at: float | None
    accepted_at: float | None
    en_route_at: float | None
    on_scene_at: float | None
    ended_at: float | None
    end_reason: str
    # "telegram" si se le avisó por el bot; None si se le avisa a mano.
    channel: str | None
    auto: bool
    reminded_at: float | None
    # Estado de la entrega del último mensaje: pending | sent | failed.
    delivery: Literal["pending", "sent", "failed"] | None
    version: int


class ApprovalOut(BaseModel):
    id: int
    incident_id: int | None
    kind: ApprovalKind
    zone_id: str | None
    reason: str
    status: ApprovalStatus
    proposed_by: str
    decided_by: str | None
    decision_note: str
    created_at: float
    expires_at: float
    decided_at: float | None
    version: int


class EventOut(BaseModel):
    id: int
    at: float
    operator: str
    kind: str
    incident_id: int | None
    summary: str


class TelegramOut(BaseModel):
    enabled: bool
    mode: Literal["webhook", "polling"] | None = None
    bot_username: str | None = None
    ok: bool = False
    error: str = ""


class QuickReportOut(BaseModel):
    key: str
    label: str
    text: str


class StateOut(BaseModel):
    revision: int
    server_time: float
    festival: str
    # Cambia cuando cambia el recinto: la sala vuelve a pedir el plano.
    venue_version: str
    demo_allowed: bool
    quick_reports: list[QuickReportOut]
    telegram: TelegramOut
    zones: list[ZoneOut]
    actors: list[ActorOut]
    incidents: list[IncidentOut]
    assignments: list[AssignmentOut]
    approvals: list[ApprovalOut]
    events: list[EventOut]


class TriageIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class TriagePreview(BaseModel):
    category: Category
    severity: int
    life_threat: bool
    needs: dict[Role, int]
    zone_id: str | None
    explanation: str
    matches: list[str]


class CandidateOut(BaseModel):
    actor_id: int
    name: str
    role: Role
    zone_id: str | None
    same_zone: bool
    # Tiempo estimado a pie y de dónde sale: posición en vivo o zona habitual.
    eta_seconds: int | None
    eta_source: Literal["live", "zone"] | None


class SessionOut(BaseModel):
    operator_id: str
    name: str
    role: OperatorRole


class LoginIn(BaseModel):
    token: str


class ErrorOut(BaseModel):
    ok: bool = False
    error: str
    message: str


class BackupOut(BaseModel):
    name: str
    created_at: float
    reason: str
    reason_label: str
    size: int


class RestoreOut(BaseModel):
    restored: str
    # Copia del estado justo anterior: restaurarla deshace la restauración.
    previous_state_backup: str
    incidents: int
    actors: int
    last_event_at: float | None


# ------------------------------------------------------------------ plano y datos en vivo


class ZoneLiveOut(BaseModel):
    id: str
    count: int
    # Personas/m²: media de la zona y casilla más llena.
    density: float
    peak: float
    capacity_ratio: float | None
    # Personas por minuto (tendencia) y minutos hasta el límite si sigue así.
    rate: float
    minutes_to_limit: float | None
    status: Literal["ok", "dense", "high", "critical"]
    # Densidad imposible: comprobar en persona (avalancha o pases amontonados).
    implausible: bool


class StaffLiveOut(BaseModel):
    actor_id: int
    x: float
    y: float
    level: int
    zone_id: str | None
    # live: posición recibida; zone: se supone en su zona habitual; outside: fuera del recinto.
    source: Literal["live", "zone", "outside"]
    at: float | None
    # Aviso que atiende y lo que le falta para llegar.
    incident_id: int | None
    eta_seconds: int | None


class CrowdAlertOut(BaseModel):
    zone_id: str
    kind: Literal["density", "capacity", "forecast"]
    status: Literal["dense", "high", "critical"]
    since: float
    count: int
    peak: float
    minutes_to_limit: float | None
    implausible: bool


class LiveOut(BaseModel):
    """Lo que cambia cada segundo: público, personal en el plano y alertas."""

    at: float
    simulated: bool
    people: int
    outside: int
    zones: list[ZoneLiveOut]
    cell_size: float
    # [planta, columna, fila, personas/m²]
    cells: list[tuple[int, int, int, float]]
    staff: list[StaffLiveOut]
    alerts: list[CrowdAlertOut]
    # [hora, personas en el recinto]
    history: list[tuple[float, int]]
    # Lecturas recibidas, aceptadas y descartadas por motivo.
    quality: dict[str, int]
    silent: int


class IngestIn(BaseModel):
    # Cada lectura se valida por separado: una mala no descarta el lote.
    readings: list[dict[str, Any]] = Field(max_length=10_000)


class IngestOut(BaseModel):
    result: dict[str, int]


class DemoIn(BaseModel):
    running: bool
    people: int = Field(default=3000, ge=10, le=20_000)


class VenueSourceIn(BaseModel):
    """De dónde sale el recinto que se quiere previsualizar."""

    source: Literal["sample", "file", "osm"]
    sample: Literal["festival", "estadio"] = "estadio"
    data: dict[str, Any] | None = None
    name: str = Field(default="", max_length=120)
    osm: OsmPlace | None = None
    tiers: int = Field(default=2, ge=1, le=6)
    sectors: int = Field(default=16, ge=4, le=48)
