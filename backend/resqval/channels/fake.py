"""Canal falso para tests y demos: guarda lo que se envía y puede simular fallos."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from resqval.channels import DeliveryError, Message, MessageGone


@dataclass
class Sent:
    address: str
    external_id: str
    message: Message
    edits: list[Message] = field(default_factory=list)

    @property
    def current(self) -> Message:
        return self.edits[-1] if self.edits else self.message


class FakeChannel:
    name = "telegram"

    def __init__(self) -> None:
        self.sent: list[Sent] = []
        self.fail_next: list[DeliveryError] = []
        self._ids = itertools.count(1)

    async def send(self, address: str, message: Message) -> str:
        if self.fail_next:
            raise self.fail_next.pop(0)
        external_id = str(next(self._ids))
        self.sent.append(Sent(address, external_id, message))
        return external_id

    async def edit(self, address: str, external_id: str, message: Message) -> None:
        if self.fail_next:
            raise self.fail_next.pop(0)
        for item in self.sent:
            if item.address == address and item.external_id == external_id:
                item.edits.append(message)
                return
        raise MessageGone()

    def to(self, address: int | str) -> list[Sent]:
        return [s for s in self.sent if s.address == str(address)]
