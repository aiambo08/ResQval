"""Modelos de salida de la API (también generan los tipos TypeScript de la sala)."""

from __future__ import annotations

from typing import Literal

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


class StateOut(BaseModel):
    revision: int
    server_time: float
    festival: str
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
