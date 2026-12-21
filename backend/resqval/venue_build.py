"""Construye recintos a partir de ficheros o de datos abiertos (puro, sin E/S).

- `parse_venue`: un JSON de ResQval o un GeoJSON (geojson.io, QGIS, un CAD exportado…).
- `stadium_from_osm`: contorno, césped y puertas de OpenStreetMap → estadio con sectores.
- `generate_stadium`: reparte gradas y anillos entre el césped y el contorno. Es una
  aproximación razonable para empezar; el plano oficial se importa después como GeoJSON.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from resqval import geo
from resqval.domain import DomainError
from resqval.festival import (
    MAX_ZONES,
    Decor,
    Festival,
    GeoRefDef,
    LevelDef,
    LinkDef,
    ZoneDef,
    default_level_name,
)
from resqval.triage import normalize

XY = tuple[float, float]
OSM_ATTRIBUTION = "© colaboradores de OpenStreetMap (ODbL)"
VERTICAL = {"stairs", "escalera", "escaleras", "elevator", "ascensor", "steps", "ramp", "rampa"}


def invalid(message: str) -> DomainError:
    return DomainError("invalid_venue", message)


def slug(text: str, used: set[str]) -> str:
    base = normalize(text).strip().replace(" ", "_")[:34] or "zona"
    candidate, n = base, 2
    while candidate in used:
        candidate, n = f"{base}_{n}", n + 1
    used.add(candidate)
    return candidate


def rounded(points: list[XY]) -> list[XY]:
    return [(round(x, 1), round(y, 1)) for x, y in points]


def simplify(points: list[XY], tolerance: float) -> list[XY]:
    """Douglas-Peucker: quita vértices que no cambian la forma."""
    if len(points) < 4:
        return points
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        worst, index = 0.0, -1
        for i in range(a + 1, b):
            d = geo.segment_distance(*points[i], points[a], points[b])
            if d > worst:
                worst, index = d, i
        if worst > tolerance:
            keep.add(index)
            stack += [(a, index), (index, b)]
    return [points[i] for i in sorted(keep)]


def _ring(points: list[XY]) -> list[XY]:
    if points and points[0] == points[-1]:
        points = points[:-1]
    tolerance = 0.15
    result = simplify(points, tolerance)
    while len(result) > 300:
        tolerance *= 2
        result = simplify(points, tolerance)
    return rounded(result)


# ---------------------------------------------------------------------- ficheros


def _positive_int(value: Any) -> int | None:
    """Los conversores exportan los números como texto o con decimales: «480», 480.0."""
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


def parse_venue(data: Any, name: str = "") -> Festival:
    """Interpreta un fichero subido: recinto de ResQval o GeoJSON."""
    if not isinstance(data, dict):
        raise invalid("El fichero no contiene un objeto JSON.")
    if data.get("type") == "FeatureCollection":
        return _from_geojson(data, name)
    if "zones" not in data:
        raise invalid("No es un recinto de ResQval ni un GeoJSON (FeatureCollection).")
    return _validate(data)


def _validate(data: dict[str, Any]) -> Festival:
    try:
        return Festival.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        detail = str(first["msg"]).removeprefix("Value error, ")
        raise invalid(f"Recinto no válido{f' en «{where}»' if where else ''}: {detail}") from None


def _levels(value: Any) -> list[int]:
    """«1», 1, «0;1», «0-2», «-1»… → lista de plantas."""
    if isinstance(value, bool) or value is None:
        return [0]
    if isinstance(value, int | float):
        return [int(value)] if math.isfinite(value) else [0]
    levels: set[int] = set()
    for part in str(value).split(";"):
        span = re.fullmatch(r"\s*(-?\d+)\s*-\s*(-?\d+)\s*", part)
        single = re.fullmatch(r"\s*(-?\d+)(?:\.\d+)?\s*", part)
        if span:
            low, high = sorted((int(span[1]), int(span[2])))
            levels.update(range(low, min(high, low + 50) + 1))
        elif single:
            levels.add(int(single[1]))
    return sorted(levels) or [0]


def _outer_ring(geometry: Any) -> list[XY] | None:
    """Anillo exterior (el mayor, si hay varios polígonos). Los huecos se ignoran."""
    if not isinstance(geometry, dict):
        return None
    coords = geometry.get("coordinates")
    try:
        if geometry.get("type") == "Polygon":
            rings = [coords[0]]
        elif geometry.get("type") == "MultiPolygon":
            rings = [part[0] for part in coords]
        else:
            return None
        parsed = [[(float(p[0]), float(p[1])) for p in ring] for ring in rings]
    except (TypeError, ValueError, IndexError, KeyError):
        raise invalid("Hay un polígono con coordenadas mal formadas.") from None
    parsed = [r for r in parsed if len(r) >= 3 and all(map(math.isfinite, sum(r, ())))]
    return max(parsed, key=geo.area) if parsed else None


def _from_geojson(data: dict[str, Any], name: str) -> Festival:
    shapes: list[tuple[dict[str, Any], list[XY]]] = []
    for feature in data.get("features") or []:
        if not isinstance(feature, dict):
            continue
        ring = _outer_ring(feature.get("geometry"))
        if ring:
            shapes.append((feature.get("properties") or {}, ring))
    if not shapes:
        raise invalid("El GeoJSON no tiene ningún polígono.")
    points = [p for _, ring in shapes for p in ring]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    georef = None
    # El estándar (RFC 7946) usa longitud/latitud; un plano exportado de CAD puede ir en metros.
    metres = data.get("units") == "m" or max(map(abs, xs)) > 180 or max(map(abs, ys)) > 90
    if not metres:
        georef = GeoRefDef(
            lat=round((min(ys) + max(ys)) / 2, 7), lon=round((min(xs) + max(xs)) / 2, 7)
        )
        ref = geo.GeoRef(georef.lat, georef.lon)
        shapes = [(p, [ref.to_xy(lat, lon) for lon, lat in ring]) for p, ring in shapes]
    else:
        # Los CAD suelen traer coordenadas UTM enormes: se lleva el origen al centro.
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        shapes = [(p, [(x - cx, y - cy) for x, y in ring]) for p, ring in shapes]

    used: set[str] = set()
    zones: list[dict[str, Any]] = []
    decor: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    for n, (props, ring) in enumerate(shapes, 1):
        levels = _levels(props.get("level", props.get("planta")))
        kind = str(
            props.get("kind")
            or props.get("tipo")
            or props.get("indoor")
            or props.get("category")
            or "general"
        )[:40]
        label = str(props.get("name") or props.get("nombre") or props.get("ref") or "").strip()
        polygon = _ring(ring)
        if props.get("decor") or (not label and kind in {"edificio", "building"}):
            decor.append({"kind": kind, "level": levels[0], "polygon": polygon})
            continue
        label = label[:70] or f"Zona {n}"
        vertical = kind.lower() in VERTICAL
        previous = None
        for level in levels if vertical else levels[:1]:
            title = f"{label} (planta {level})" if vertical and len(levels) > 1 else label
            zone_id = slug(str(props.get("id") or title), used)
            capacity = props.get("capacity", props.get("aforo"))
            aliases = props.get("aliases") or []
            if isinstance(aliases, str):
                aliases = [a.strip() for a in re.split(r"[,;]", aliases) if a.strip()]
            zones.append(
                {
                    "id": zone_id,
                    "name": title,
                    "kind": kind,
                    "aliases": aliases,
                    "level": level,
                    "polygon": polygon,
                    "capacity": _positive_int(capacity),
                }
            )
            if previous:
                kind_of = "ascensor" if kind.lower() in {"elevator", "ascensor"} else "escalera"
                links.append({"a": previous, "b": zone_id, "kind": kind_of})
            previous = zone_id
    if len(zones) > MAX_ZONES:
        raise invalid(f"El fichero tiene {len(zones)} zonas; el máximo es {MAX_ZONES}.")
    if not zones:
        raise invalid("Ningún polígono del GeoJSON es una zona (todos son decorado).")
    return _validate(
        {
            "name": str(data.get("name") or name or "Recinto importado")[:120],
            "zones": zones,
            "decor": decor,
            "links": links,
            "georef": georef.model_dump() if georef else None,
            "attribution": str(data.get("attribution") or "")[:200],
        }
    )


# ---------------------------------------------------------------------- estadio generado

QUARTERS = (("norte", 90), ("este", 0), ("sur", 270), ("oeste", 180))
PITCH_MARGIN = 2.0


def _radius(poly: list[XY], center: XY) -> Callable[[float], float]:
    """Distancia del centro al borde en cada dirección (la mayor, si el borde se pliega)."""
    cx, cy = center
    edges = list(zip(poly, [*poly[1:], poly[0]], strict=True))

    def at(angle: float) -> float:
        dx, dy = math.cos(angle), math.sin(angle)
        best = 0.0
        for (x1, y1), (x2, y2) in edges:
            ex, ey = x2 - x1, y2 - y1
            det = dx * -ey + ex * dy
            if abs(det) < 1e-12:
                continue
            qx, qy = x1 - cx, y1 - cy
            t = (qx * -ey + ex * qy) / det
            u = (dx * qy - dy * qx) / det
            if t > best and -1e-9 <= u <= 1 + 1e-9:
                best = t
        return best

    return at


def generate_stadium(
    name: str,
    outline: list[XY],
    pitch: list[XY],
    doors: list[tuple[str, XY]] | None = None,
    *,
    tiers: int = 2,
    sectors: int = 16,
    georef: GeoRefDef | None = None,
    attribution: str = "",
    seats_per_m2: float | None = None,
) -> Festival:
    """Estadio con `tiers` plantas de grada, cada una con `sectors` sectores y su anillo."""
    if not 1 <= tiers <= 6 or not 4 <= sectors <= 48:
        raise invalid("Un estadio generado admite de 1 a 6 plantas y de 4 a 48 sectores.")
    if tiers * (sectors + 4) + 20 > MAX_ZONES:
        raise invalid("Demasiados sectores en total: reduce plantas o sectores.")
    center = geo.anchor(pitch)
    inner, outer = _radius(pitch, center), _radius(outline, center)
    if not geo.contains(outline, *center) or any(
        outer(math.radians(a)) < inner(math.radians(a)) + 8 for a in range(0, 360, 10)
    ):
        raise invalid("El contorno no deja sitio para gradas alrededor del césped.")

    def at(angle: float, f: float) -> XY:
        a = math.radians(angle)
        r0 = inner(a) + PITCH_MARGIN
        r = r0 + f * (outer(a) - r0)
        return center[0] + r * math.cos(a), center[1] + r * math.sin(a)

    def slice_(start: float, end: float, f0: float, f1: float) -> list[XY]:
        steps = max(1, round(abs(end - start) / 5))
        angles = [start + (end - start) * i / steps for i in range(steps + 1)]
        return rounded([at(a, f0) for a in angles] + [at(a, f1) for a in reversed(angles)])

    depth = 0.8 if tiers == 1 else 0.46
    zones: list[ZoneDef] = [
        ZoneDef(
            id="pista",
            name="Césped / pista",
            kind="pista",
            aliases=["cesped", "pista", "campo", "terreno de juego"],
            polygon=rounded(pitch),
        )
    ]
    links: list[LinkDef] = []
    rings: list[tuple[float, float]] = []
    for k in range(tiers):
        start = 0.0 if tiers == 1 else k * (0.86 - depth) / (tiers - 1)
        end = start + depth
        rings.append((end, 1.0 if k == 0 else min(1.0, end + 0.14)))
        width = 360 / sectors
        for i in range(sectors):
            # El primer sector queda centrado al norte y se numeran en sentido horario.
            middle = 90 - i * width
            polygon = slice_(middle + width / 2, middle - width / 2, start, end)
            number = (k + 1) * 100 + i + 1
            zones.append(
                ZoneDef(
                    id=f"sector_{number}",
                    name=f"Sector {number}",
                    kind="grada",
                    level=k,
                    polygon=polygon,
                    capacity=round(geo.area(polygon) * seats_per_m2) if seats_per_m2 else None,
                )
            )
        for quarter, angle in QUARTERS:
            zones.append(
                ZoneDef(
                    id=f"anillo_{quarter}_{k}",
                    name=f"Anillo {quarter}, {default_level_name(k).lower()}",
                    kind="paso",
                    aliases=[f"pasillo {quarter}", f"anillo {quarter}"] if k == 0 else [],
                    level=k,
                    polygon=slice_(angle + 45, angle - 45, *rings[k]),
                )
            )
            if k:
                for offset in (-25, 25):
                    links.append(
                        LinkDef(
                            a=f"anillo_{quarter}_{k - 1}",
                            b=f"anillo_{quarter}_{k}",
                            a_point=rounded([at(angle + offset, sum(rings[k - 1]) / 2)])[0],
                            b_point=rounded([at(angle + offset, sum(rings[k]) / 2)])[0],
                            seconds=35,
                        )
                    )

    if not doors:
        doors = [(f"Puerta {q}", at(angle, 1.0)) for q, angle in QUARTERS]
    used = {z.id for z in zones}
    for label, (x, y) in doors:
        a = math.atan2(y - center[1], x - center[0])
        r = outer(a)
        ux, uy = math.cos(a), math.sin(a)
        base = (center[0] + ux * (r - 1), center[1] + uy * (r - 1))
        corners = [(0, -7), (12, -7), (12, 7), (0, 7)]
        polygon = [(base[0] + ux * d - uy * w, base[1] + uy * d + ux * w) for d, w in corners]
        zones.append(
            ZoneDef(id=slug(label, used), name=label, kind="acceso", polygon=rounded(polygon))
        )
    return Festival(
        name=name[:120],
        zones=zones,
        levels=[LevelDef(id=k, name=default_level_name(k)) for k in range(tiers)],
        links=links,
        decor=[Decor(kind="edificio", level=k, polygon=_ring(outline)) for k in range(tiers)],
        georef=georef,
        approximate=True,
        attribution=attribution,
    )


def sample_stadium() -> Festival:
    """Estadio ficticio de tres plantas para probar el plano y la demostración."""
    outline = []
    for i in range(72):
        a = 2 * math.pi * i / 72
        c, s = math.cos(a), math.sin(a)
        outline.append(
            (
                135 * math.copysign(abs(c) ** (2 / 2.6), c),
                112 * math.copysign(abs(s) ** (2 / 2.6), s),
            )
        )
    pitch = [(-52.5, -34.0), (52.5, -34.0), (52.5, 34.0), (-52.5, 34.0)]
    doors = [
        (f"Puerta {i + 1}", (200 * math.cos(a), 200 * math.sin(a)))
        for i, a in enumerate(math.radians(90 - 45 * k) for k in range(8))
    ]
    venue = generate_stadium(
        "Estadio de ejemplo", outline, pitch, doors, tiers=3, sectors=20, seats_per_m2=1.9
    )
    for side, x in (("este", 122.0), ("oeste", -122.0)):
        venue.zones.append(
            ZoneDef(
                id=f"puesto_medico_{side}",
                name=f"Puesto médico {side}",
                kind="servicios",
                aliases=[f"enfermeria {side}"],
                polygon=[(x - 6, -8), (x + 6, -8), (x + 6, 8), (x - 6, 8)],
            )
        )
    return venue.model_copy(update={"approximate": False})


# ---------------------------------------------------------------------- OpenStreetMap


def _osm_rings(element: dict[str, Any], nodes: dict[int, XY]) -> list[list[XY]]:
    """Anillos exteriores (lon, lat) de una vía o de una relación multipolígono."""

    def coords(item: dict[str, Any]) -> list[XY]:
        if item.get("geometry"):
            return [(p["lon"], p["lat"]) for p in item["geometry"] if p]
        return [nodes[n] for n in item.get("nodes", []) if n in nodes]

    if element["type"] == "way":
        ring = coords(element)
        return [ring] if len(ring) >= 4 and ring[0] == ring[-1] else []
    pieces = [
        coords(m)
        for m in element.get("members", [])
        if m.get("type") == "way" and m.get("role") in ("outer", "")
    ]
    pieces = [p for p in pieces if len(p) >= 2]
    rings: list[list[XY]] = []
    while pieces:
        ring = pieces.pop()
        extended = True
        while ring[0] != ring[-1] and extended:
            extended = False
            for i, piece in enumerate(pieces):
                if piece[0] == ring[-1]:
                    ring = ring + piece[1:]
                elif piece[-1] == ring[-1]:
                    ring = ring + piece[-2::-1]
                else:
                    continue
                pieces.pop(i)
                extended = True
                break
        if ring[0] == ring[-1] and len(ring) >= 4:
            rings.append(ring)
    return rings


def stadium_from_osm(
    elements: list[dict[str, Any]], osm_type: str, osm_id: int, *, tiers: int, sectors: int
) -> Festival:
    """Estadio a partir de lo que OpenStreetMap sabe de él: contorno, césped y puertas."""
    nodes = {e["id"]: (e["lon"], e["lat"]) for e in elements if e["type"] == "node" and "lat" in e}
    main = next((e for e in elements if e["type"] == osm_type and e["id"] == osm_id), None)
    rings = _osm_rings(main, nodes) if main else []
    if not main or not rings:
        raise invalid("OpenStreetMap no tiene el contorno de ese recinto.")
    outline = max(rings, key=geo.area)
    lon0, lat0 = geo.anchor(outline)
    georef = GeoRefDef(lat=round(lat0, 7), lon=round(lon0, 7))
    ref = geo.GeoRef(georef.lat, georef.lon)

    def local(ring: list[XY]) -> list[XY]:
        return _ring([ref.to_xy(lat, lon) for lon, lat in ring])

    border = local(outline)
    shapes: dict[str, list[list[XY]]] = {"pitch": [], "building": []}
    for e in elements:
        tags = e.get("tags") or {}
        kind = (
            "pitch"
            if tags.get("leisure") == "pitch"
            else "building"
            if tags.get("building") in {"stadium", "grandstand", "yes"}
            else None
        )
        if kind and e["type"] in ("way", "relation"):
            for ring in map(local, _osm_rings(e, nodes)):
                if len(ring) >= 3 and geo.contains(border, *geo.anchor(ring)):
                    shapes[kind].append(ring)
    pitch = max(shapes["pitch"], key=geo.area, default=None)
    # `leisure=stadium` a menudo abarca toda la parcela: si dentro está el edificio, manda él.
    if pitch is not None:
        center = geo.anchor(pitch)
        around = [b for b in shapes["building"] if geo.contains(b, *center)]
        if around:
            border = max(around, key=geo.area)
    else:
        cx, cy = geo.anchor(border)
        pitch = rounded([(cx + (x - cx) * 0.45, cy + (y - cy) * 0.45) for x, y in border])

    center = geo.anchor(pitch)
    doors: list[tuple[str, XY]] = []
    taken: list[float] = []
    for e in elements:
        tags = e.get("tags") or {}
        if e["type"] != "node" or not tags.get("entrance") or "lat" not in e:
            continue
        x, y = ref.to_xy(e["lat"], e["lon"])
        previous = border[-1]
        edge = math.inf
        for point in border:
            edge = min(edge, geo.segment_distance(x, y, previous, point))
            previous = point
        angle = math.degrees(math.atan2(y - center[1], x - center[0]))
        apart = all(abs((angle - t + 180) % 360 - 180) >= 18 for t in taken)
        if edge <= 20 and apart:
            taken.append(angle)
            label = str(tags.get("name") or tags.get("ref") or len(doors) + 1).strip()
            if not normalize(label).strip().startswith("puerta"):
                label = f"Puerta {label}"
            doors.append((label[:60], (x, y)))
    name = str((main.get("tags") or {}).get("name") or "Estadio")
    return generate_stadium(
        name,
        border,
        pitch,
        doors,
        tiers=tiers,
        sectors=sectors,
        georef=georef,
        attribution=OSM_ATTRIBUTION,
    )
