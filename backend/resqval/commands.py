"""Comandos que cambian el estado. Todos llevan `command_id` (idempotencia).

Los que modifican una entidad existente llevan `expected_version`: si otro operador la cambió
antes, la API responde 409 y la sala recarga en lugar de sobrescribir.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from resqval.domain import (
    ApprovalKind,
    AssignmentAction,
    Category,
    CloseReason,
    Role,
)

CommandId = Annotated[str, Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")]
Version = Annotated[int, Field(ge=1)]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
ShortText = Annotated[str, Field(max_length=200)]
Needs = dict[Role, Annotated[int, Field(ge=0, le=20)]]
SeverityValue = Annotated[int, Field(ge=1, le=4)]
# Punto en el plano del recinto, en metros (ver `festival.py`).
PlanCoord = Annotated[float, Field(ge=-20_000, le=20_000, allow_inf_nan=False)]
PlanLevel = Annotated[int, Field(ge=-20, le=200)]
DeviceId = Annotated[str, Field(max_length=64, pattern=r"^[\x21-\x7e]*$")]


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command_id: CommandId


class CreateIncident(_Command):
    type: Literal["create_incident"] = "create_incident"
    text: Text
    zone_id: str | None = None
    location_detail: ShortText = ""
    reporter: ShortText = ""
    # Punto exacto marcado en el plano; si no se da la zona, se deduce de él.
    x: PlanCoord | None = None
    y: PlanCoord | None = None
    level: PlanLevel | None = None
    # Ofrece la tarea en el mismo paso a quien antes puede llegar.
    dispatch: bool = False
    # Si se dan, prevalecen sobre la propuesta del triaje.
    category: Category | None = None
    severity: SeverityValue | None = None
    life_threat: bool | None = None
    needs: Needs | None = None


class UpdateIncident(_Command):
    type: Literal["update_incident"] = "update_incident"
    incident_id: int
    expected_version: Version
    zone_id: str | None = None
    clear_zone: bool = False
    location_detail: ShortText | None = None
    category: Category | None = None
    severity: SeverityValue | None = None
    life_threat: bool | None = None
    needs: Needs | None = None
    latitude: Annotated[float, Field(ge=-90, le=90)] | None = None
    longitude: Annotated[float, Field(ge=-180, le=180)] | None = None
    x: PlanCoord | None = None
    y: PlanCoord | None = None
    level: PlanLevel | None = None
    reason: ShortText = ""


class AddNote(_Command):
    type: Literal["add_note"] = "add_note"
    incident_id: int
    text: Text


class CloseIncident(_Command):
    type: Literal["close_incident"] = "close_incident"
    incident_id: int
    expected_version: Version
    reason: CloseReason
    duplicate_of: int | None = None
    note: ShortText = ""


class ReopenIncident(_Command):
    type: Literal["reopen_incident"] = "reopen_incident"
    incident_id: int
    expected_version: Version
    reason: ShortText = ""


class CreateActor(_Command):
    type: Literal["create_actor"] = "create_actor"
    name: Annotated[str, Field(min_length=1, max_length=80)]
    roles: Annotated[list[Role], Field(min_length=1)]
    zone_id: str | None = None
    phone: Annotated[str, Field(max_length=30)] | None = None
    # Identificador del pase o localizador que lleva, para verla en el plano.
    device_id: DeviceId | None = None
    available: bool = True


class UpdateActor(_Command):
    type: Literal["update_actor"] = "update_actor"
    actor_id: int
    expected_version: Version
    name: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    roles: Annotated[list[Role], Field(min_length=1)] | None = None
    zone_id: str | None = None
    clear_zone: bool = False
    phone: Annotated[str, Field(max_length=30)] | None = None
    device_id: DeviceId | None = None
    available: bool | None = None


class InviteActor(_Command):
    """Genera (o renueva) el código de invitación para vincular a la persona con Telegram."""

    type: Literal["invite_actor"] = "invite_actor"
    actor_id: int


class UnlinkTelegram(_Command):
    type: Literal["unlink_telegram"] = "unlink_telegram"
    actor_id: int


class Offer(_Command):
    type: Literal["offer"] = "offer"
    incident_id: int
    actor_id: int
    role: Role
    # Sin valor: 90 s si la persona tiene Telegram (responde con un botón), 180 s si no.
    ttl_seconds: Annotated[int, Field(ge=30, le=3600)] | None = None


class OfferNearest(_Command):
    """Ofrece cada necesidad sin cubrir a la persona libre que antes puede llegar."""

    type: Literal["offer_nearest"] = "offer_nearest"
    incident_id: int


class UpdateAssignment(_Command):
    type: Literal["update_assignment"] = "update_assignment"
    assignment_id: int
    expected_version: Version
    action: AssignmentAction
    eta_minutes: Annotated[int, Field(ge=0, le=240)] | None = None
    reason: ShortText = ""


class ProposeApproval(_Command):
    type: Literal["propose_approval"] = "propose_approval"
    kind: ApprovalKind
    reason: Text
    incident_id: int | None = None
    zone_id: str | None = None


class DecideApproval(_Command):
    type: Literal["decide_approval"] = "decide_approval"
    approval_id: int
    expected_version: Version
    approved: bool
    note: ShortText = ""


Command = Annotated[
    CreateIncident
    | UpdateIncident
    | AddNote
    | CloseIncident
    | ReopenIncident
    | CreateActor
    | UpdateActor
    | InviteActor
    | UnlinkTelegram
    | Offer
    | OfferNearest
    | UpdateAssignment
    | ProposeApproval
    | DecideApproval,
    Field(discriminator="type"),
]


# ------------------------------------------------------------------ internos
# No forman parte de `Command`: la API no los acepta; solo los genera el bot de Telegram.


class LinkTelegram(_Command):
    """Vincula un chat de Telegram con la persona cuyo código de invitación trae."""

    type: Literal["link_telegram"] = "link_telegram"
    code: Annotated[str, Field(min_length=4, max_length=64)]
    chat_id: int


class CommandResult(BaseModel):
    ok: Literal[True] = True
    duplicate: bool = False
    revision: int
    incident_id: int | None = None
    actor_id: int | None = None
    assignment_id: int | None = None
    approval_id: int | None = None
    # Tareas ofrecidas al despachar (0 = no había nadie libre con el rol necesario).
    offered: int | None = None
