"""Canales de mensajería. Entregan mensajes; nunca deciden ni guardan estado propio.

Cada canal implementa `Channel`. El texto de los mensajes admite el HTML básico de Telegram
(<b>, <i>, <code>); los botones llevan un `data` corto que vuelve como respuesta del usuario.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Button:
    label: str
    data: str


@dataclass(frozen=True)
class Message:
    text: str
    buttons: list[list[Button]] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> Message:
        data = json.loads(raw)
        rows = [[Button(**b) for b in row] for row in data.get("buttons", [])]
        return cls(text=data["text"], buttons=rows)


class DeliveryError(Exception):
    """Fallo al entregar. `permanent`: no tiene sentido reintentar (chat bloqueado, inexistente)."""

    def __init__(
        self, message: str, *, permanent: bool = False, retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.permanent = permanent
        self.retry_after = retry_after


class MessageGone(DeliveryError):
    """El mensaje que se quería editar ya no existe (o es demasiado antiguo para editarlo)."""

    def __init__(self, message: str = "mensaje no encontrado") -> None:
        super().__init__(message, permanent=True)


class Channel(Protocol):
    name: str

    async def send(self, address: str, message: Message) -> str:
        """Envía un mensaje nuevo y devuelve su identificador en el canal."""
        ...

    async def edit(self, address: str, external_id: str, message: Message) -> None:
        """Sustituye el contenido de un mensaje ya enviado. `MessageGone` si no existe."""
        ...
