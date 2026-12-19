"""Recinto: nombre y zonas, cargados de un JSON (por defecto, el festival de ejemplo)."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

from pydantic import BaseModel, Field, field_validator


class ZoneDef(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    name: str = Field(min_length=1, max_length=80)
    kind: str = "general"
    aliases: list[str] = []


class Festival(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    zones: list[ZoneDef] = Field(min_length=1, max_length=200)

    @field_validator("zones")
    @classmethod
    def unique_ids(cls, zones: list[ZoneDef]) -> list[ZoneDef]:
        ids = [z.id for z in zones]
        if len(ids) != len(set(ids)):
            raise ValueError("Hay zonas con el mismo id")
        return zones

    def zone_name(self, zone_id: str | None) -> str:
        return next((z.name for z in self.zones if z.id == zone_id), zone_id or "—")


def load_festival(path: Path | None = None) -> Festival:
    if path is None:
        raw = resources.files("resqval.data").joinpath("festival.json").read_text("utf-8")
    else:
        raw = Path(path).read_text("utf-8")
    return Festival.model_validate(json.loads(raw))
