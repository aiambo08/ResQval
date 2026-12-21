"""Recinto: nombre, zonas y, si se conoce, su plano (plantas, polígonos y conexiones).

Se carga de un JSON (por defecto, el festival de ejemplo) o se importa desde la sala. Las zonas
sin polígono siguen funcionando igual que siempre; simplemente no aparecen en el plano.
"""

from __future__ import annotations

import json
import math
from functools import cached_property
from importlib import resources
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from resqval import geo

Coord = Annotated[float, Field(ge=-20_000, le=20_000, allow_inf_nan=False)]
XY = tuple[Coord, Coord]
Ring = Annotated[list[XY], Field(min_length=3, max_length=500)]
Level = Annotated[int, Field(ge=-20, le=200)]
MAX_ZONES = 400


class LevelDef(BaseModel):
    """Planta. `id` es su orden (0 = calle; negativos, sótanos)."""

    id: Level
    name: str = Field(min_length=1, max_length=60)


class ZoneDef(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    name: str = Field(min_length=1, max_length=80)
    kind: str = Field(default="general", max_length=40)
    aliases: list[str] = []
    level: Level = 0
    # Contorno en metros (x hacia el este, y hacia el norte).
    polygon: Ring | None = None
    # Aforo autorizado de la zona, si se conoce.
    capacity: int | None = Field(default=None, ge=1, le=1_000_000)

    @field_validator("polygon")
    @classmethod
    def real_shape(cls, value: list[XY] | None) -> list[XY] | None:
        if value is None:
            return None
        if value[0] == value[-1]:
            value = value[:-1]
        if len(value) < 3 or geo.area(value) < 1:
            raise ValueError("El contorno de una zona debe tener al menos 1 m²")
        return value


class LinkDef(BaseModel):
    """Paso entre dos zonas que no se tocan en el plano: escaleras, ascensor, túnel…"""

    a: str
    b: str
    a_point: XY | None = None
    b_point: XY | None = None
    kind: Literal["escalera", "ascensor", "paso"] = "escalera"
    seconds: float = Field(default=35, ge=0, le=3600)


class Decor(BaseModel):
    """Dibujo de fondo sin función operativa (contorno del edificio, césped…)."""

    kind: str = "edificio"
    level: Level = 0
    polygon: Ring


class GeoRefDef(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    rotation: float = Field(default=0, ge=-360, le=360)


class Festival(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    zones: list[ZoneDef] = Field(min_length=1, max_length=MAX_ZONES)
    levels: list[LevelDef] = []
    links: Annotated[list[LinkDef], Field(max_length=500)] = []
    # Parejas de zonas contiguas en el plano entre las que NO se puede pasar (un muro).
    blocked: Annotated[list[tuple[str, str]], Field(max_length=2000)] = []
    decor: Annotated[list[Decor], Field(max_length=200)] = []
    georef: GeoRefDef | None = None
    # Personas/m² a partir de las cuales una zona está densa, alta y crítica.
    density_limits: tuple[float, float, float] = (2.0, 4.0, 5.0)
    # Parte de los asistentes que lleva pase localizable (1 = todos): corrige el recuento.
    tracked_ratio: float = Field(default=1.0, ge=0.01, le=1)
    # Los sectores se generaron por aproximación (no son el plano oficial).
    approximate: bool = False
    attribution: str = Field(default="", max_length=200)

    @field_validator("zones")
    @classmethod
    def unique_ids(cls, zones: list[ZoneDef]) -> list[ZoneDef]:
        ids = [z.id for z in zones]
        if len(ids) != len(set(ids)):
            raise ValueError("Hay zonas con el mismo id")
        return zones

    @field_validator("density_limits")
    @classmethod
    def ascending(cls, value: tuple[float, float, float]) -> tuple[float, float, float]:
        if not 0 < value[0] < value[1] < value[2] <= 10:
            raise ValueError("Los límites de densidad deben ser crecientes y no pasar de 10")
        return value

    @model_validator(mode="after")
    def consistent(self) -> Self:
        ids = {z.id for z in self.zones}
        for link in self.links:
            if link.a not in ids or link.b not in ids:
                raise ValueError(f"Conexión con una zona que no existe: {link.a} – {link.b}")
        known = {level.id for level in self.levels}
        if len(known) != len(self.levels):
            raise ValueError("Hay dos plantas con el mismo número")
        used = {z.level for z in self.zones if z.polygon} | {d.level for d in self.decor}
        self.levels += [LevelDef(id=n, name=default_level_name(n)) for n in used - known]
        self.levels.sort(key=lambda level: level.id)
        if self.has_plan:
            polygons = [z.polygon for z in self.zones if z.polygon]
            boxes = [geo.bbox(p) for p in polygons]
            size = max(
                max(b[2] for b in boxes) - min(b[0] for b in boxes),
                max(b[3] for b in boxes) - min(b[1] for b in boxes),
            )
            if size > 10_000:
                raise ValueError("El plano mide más de 10 km: revisa las unidades (metros)")
        return self

    @property
    def has_plan(self) -> bool:
        return any(z.polygon for z in self.zones)

    def zone_name(self, zone_id: str | None) -> str:
        return next((z.name for z in self.zones if z.id == zone_id), zone_id or "—")


class Plan:
    """Geometría derivada del recinto: localizar puntos y calcular rutas."""

    def __init__(self, festival: Festival) -> None:
        self.festival = festival
        self.areas = [
            geo.Area(z.id, z.level, tuple(z.polygon), geo.area(z.polygon), geo.anchor(z.polygon))
            for z in festival.zones
            if z.polygon
        ]
        self.by_id = {a.id: a for a in self.areas}
        self.locator = geo.Locator(self.areas)
        g = festival.georef
        self.georef = geo.GeoRef(g.lat, g.lon, g.rotation) if g else None

    @cached_property
    def router(self) -> geo.Router:
        links = [
            geo.Link(
                link.a,
                link.a_point or self.by_id[link.a].anchor,
                link.b,
                link.b_point or self.by_id[link.b].anchor,
                link.seconds,
            )
            for link in self.festival.links
            if link.a in self.by_id and link.b in self.by_id
        ]
        return geo.Router(self.areas, links, self.festival.blocked)

    @property
    def ground(self) -> int:
        """Planta que se supone cuando no se sabe (el GPS no la da)."""
        levels = self.locator.levels
        return 0 if 0 in levels or not levels else min(levels, key=abs)

    def nearest(self, x: float, y: float, level: int) -> tuple[str | None, float]:
        """Zona más cercana de esa planta y su distancia (0 si está dentro)."""
        inside = self.locator.find(x, y, level)
        if inside is not None:
            return inside, 0.0
        best: tuple[str | None, float] = (None, math.inf)
        for a in self.areas:
            if a.level == level:
                d = geo.distance(a.polygon, x, y)
                if d < best[1]:
                    best = (a.id, d)
        return best


class VenueOut(Festival):
    """Recinto tal como lo recibe la sala: con el punto representativo de cada zona."""

    anchors: dict[str, XY] = {}

    @classmethod
    def of(cls, festival: Festival) -> VenueOut:
        anchors = {z.id: geo.anchor(z.polygon) for z in festival.zones if z.polygon}
        return cls(**festival.model_dump(), anchors=anchors)


def default_level_name(n: int) -> str:
    return "Planta baja" if n == 0 else f"Planta {n}" if n > 0 else f"Sótano {-n}"


def load_festival(path: Path | None = None) -> Festival:
    if path is None:
        raw = resources.files("resqval.data").joinpath("festival.json").read_text("utf-8")
    else:
        raw = Path(path).read_text("utf-8")
    return Festival.model_validate(json.loads(raw))
