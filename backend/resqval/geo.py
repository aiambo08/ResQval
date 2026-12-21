"""Geometría del recinto (pura, sin E/S): polígonos, coordenadas, zonas y tiempos de llegada.

Todo se calcula en metros sobre un plano local: `x` hacia el este, `y` hacia el norte y `level`
para la planta. Si el recinto está georreferenciado, `GeoRef` pasa de latitud/longitud a ese plano.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

Point = tuple[float, float]
Polygon = Sequence[Point]

EARTH_M_PER_DEG = 111_320.0


# ---------------------------------------------------------------------- polígonos


def area(poly: Polygon) -> float:
    """Área con signo positivo (m²)."""
    total = 0.0
    for (x1, y1), (x2, y2) in zip(poly, [*poly[1:], poly[0]], strict=True):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2


def contains(poly: Polygon, x: float, y: float) -> bool:
    inside = False
    x1, y1 = poly[-1]
    for x2, y2 in poly:
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
        x1, y1 = x2, y2
    return inside


def bbox(poly: Polygon) -> tuple[float, float, float, float]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def segment_distance(x: float, y: float, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / length2))
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def distance(poly: Polygon, x: float, y: float) -> float:
    """Distancia al polígono; 0 si el punto está dentro."""
    return 0.0 if contains(poly, x, y) else edge_distance(poly, x, y)


def edge_distance(poly: Polygon, x: float, y: float) -> float:
    previous = poly[-1]
    best = math.inf
    for point in poly:
        best = min(best, segment_distance(x, y, previous, point))
        previous = point
    return best


def anchor(poly: Polygon) -> Point:
    """Punto representativo, siempre interior: el centroide o, si cae fuera o pegado a un borde
    (zonas curvas, como un pasillo en anillo), el punto más alejado de los bordes."""
    signed = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(poly, [*poly[1:], poly[0]], strict=True):
        cross = x1 * y2 - x2 * y1
        signed += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    x0, y0, x1, y1 = bbox(poly)
    if signed:
        cx, cy = cx / (3 * signed), cy / (3 * signed)
        comfortable = min(2.0, min(x1 - x0, y1 - y0) / 6)
        if contains(poly, cx, cy) and edge_distance(poly, cx, cy) >= comfortable:
            return cx, cy
    else:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    size = math.hypot(x1 - x0, y1 - y0)
    best: tuple[float, Point] = (-math.inf, poly[0])
    for i in range(1, 32):
        y = y0 + (y1 - y0) * i / 32
        for j in range(1, 32):
            x = x0 + (x1 - x0) * j / 32
            if contains(poly, x, y):
                # A igualdad de margen, mejor cerca del centro.
                score = edge_distance(poly, x, y) - 2 * math.hypot(x - cx, y - cy) / size
                if score > best[0]:
                    best = (score, (x, y))
    return best[1]


def _row_cuts(poly: Polygon, y: float) -> list[float]:
    cuts = []
    x1, y1 = poly[-1]
    for x2, y2 in poly:
        if (y1 > y) != (y2 > y):
            cuts.append((x2 - x1) * (y - y1) / (y2 - y1) + x1)
        x1, y1 = x2, y2
    return sorted(cuts)


# ---------------------------------------------------------------------- georreferencia


@dataclass(frozen=True)
class GeoRef:
    """Origen del plano local. `rotation`: grados que gira el eje x desde el este (antihorario)."""

    lat: float
    lon: float
    rotation: float = 0.0

    def to_xy(self, lat: float, lon: float) -> Point:
        east = (lon - self.lon) * EARTH_M_PER_DEG * math.cos(math.radians(self.lat))
        north = (lat - self.lat) * EARTH_M_PER_DEG
        r = math.radians(self.rotation)
        return (
            east * math.cos(r) + north * math.sin(r),
            north * math.cos(r) - east * math.sin(r),
        )

    def to_latlon(self, x: float, y: float) -> tuple[float, float]:
        r = math.radians(self.rotation)
        east = x * math.cos(r) - y * math.sin(r)
        north = x * math.sin(r) + y * math.cos(r)
        lon = self.lon + east / (EARTH_M_PER_DEG * math.cos(math.radians(self.lat)))
        return self.lat + north / EARTH_M_PER_DEG, lon


# ---------------------------------------------------------------------- zonas


@dataclass(frozen=True)
class Area:
    """Zona con forma en el plano."""

    id: str
    level: int
    polygon: tuple[Point, ...]
    area: float
    anchor: Point


class Locator:
    """Zona que contiene un punto, en tiempo constante: rejilla precalculada por planta.

    Donde dos zonas se solapan gana la menor (un puesto médico dentro de un pasillo).
    """

    def __init__(self, areas: Sequence[Area], cell: float = 1.0, max_cells: int = 2_000_000):
        self.areas = list(areas)
        self.by_id = {a.id: a for a in self.areas}
        self.levels = sorted({a.level for a in self.areas})
        self._grids: dict[int, list[int]] = {}
        if not self.areas:
            self.bounds = (0.0, 0.0, 0.0, 0.0)
            self.cell, self.width, self.height = cell, 0, 0
            return
        boxes = [bbox(a.polygon) for a in self.areas]
        self.bounds = (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
        x0, y0, x1, y1 = self.bounds
        # En recintos enormes la celda crece para no pasarse de memoria.
        cell = max(cell, math.sqrt((x1 - x0) * (y1 - y0) * len(self.levels) / max_cells))
        self.cell = cell
        self.width = int((x1 - x0) / cell) + 1
        self.height = int((y1 - y0) / cell) + 1
        for level in self.levels:
            grid = [-1] * (self.width * self.height)
            order = [i for i, a in enumerate(self.areas) if a.level == level]
            order.sort(key=lambda i: -self.areas[i].area)  # la menor se pinta la última
            for i in order:
                self._paint(grid, i)
            self._grids[level] = grid

    def _paint(self, grid: list[int], index: int) -> None:
        poly = self.areas[index].polygon
        x0, y0 = self.bounds[0], self.bounds[1]
        _, py0, _, py1 = bbox(poly)
        first = max(0, int((py0 - y0) / self.cell))
        last = min(self.height - 1, int((py1 - y0) / self.cell))
        for row in range(first, last + 1):
            cuts = _row_cuts(poly, y0 + (row + 0.5) * self.cell)
            for left, right in zip(cuts[::2], cuts[1::2], strict=False):
                a = max(0, math.ceil((left - x0) / self.cell - 0.5))
                b = min(self.width - 1, math.floor((right - x0) / self.cell - 0.5))
                if b >= a:
                    base = row * self.width
                    grid[base + a : base + b + 1] = [index] * (b - a + 1)

    def index(self, x: float, y: float, level: int) -> int:
        """Índice de la zona en `areas`, o -1."""
        grid = self._grids.get(level)
        if grid is None:
            return -1
        col = int((x - self.bounds[0]) // self.cell)
        row = int((y - self.bounds[1]) // self.cell)
        if 0 <= col < self.width and 0 <= row < self.height:
            return grid[row * self.width + col]
        return -1

    def find(self, x: float, y: float, level: int) -> str | None:
        i = self.index(x, y, level)
        return self.areas[i].id if i >= 0 else None


# ---------------------------------------------------------------------- rutas

WALK_SPEED = 1.6  # m/s: paso ligero de alguien que acude a un aviso
DETOUR = 1.15  # dentro de una zona no se camina en línea recta perfecta
FALLBACK_DETOUR = 1.4  # sin ruta conocida entre dos puntos
FALLBACK_LEVEL_SECONDS = 45.0
JOIN_DISTANCE = 3.0  # dos zonas separadas menos que esto están comunicadas
PORTAL_SPACING = 12.0


def crowd_speed_factor(density: float) -> float:
    """Cuánto frena la gente al andar, de 1 (libre) a 0,15 (casi parado).

    Relación velocidad-densidad de Weidmann (1993): v = v0·(1 − e^(−1,913·(1/D − 1/5,4))).
    """
    if density <= 0.05:
        return 1.0
    if density >= 5.4:
        return 0.15
    return max(0.15, 1 - math.exp(-1.913 * (1 / density - 1 / 5.4)))


@dataclass(frozen=True)
class Link:
    """Conexión explícita entre dos zonas (escalera, ascensor, puerta), con su tiempo de cruce."""

    zone_a: str
    point_a: Point
    zone_b: str
    point_b: Point
    seconds: float


class Router:
    """Tiempo a pie entre puntos del recinto.

    Los nodos son los pasos entre zonas vecinas (calculados de sus bordes) y las conexiones
    explícitas entre plantas; dentro de una zona se anda casi en línea recta.
    """

    def __init__(
        self,
        areas: Sequence[Area],
        links: Sequence[Link] = (),
        blocked: Sequence[tuple[str, str]] = (),
    ):
        walls = {frozenset(pair) for pair in blocked}
        self.areas = {a.id: a for a in areas}
        self.nodes: list[Point] = []
        self.in_zone: dict[str, list[int]] = {a.id: [] for a in areas}
        self.zones_of: list[tuple[str, ...]] = []
        self.cross: dict[int, list[tuple[int, float]]] = {}
        ordered = list(areas)
        boxes = [bbox(a.polygon) for a in ordered]
        for i, a in enumerate(ordered):
            for j in range(i + 1, len(ordered)):
                b = ordered[j]
                if a.level != b.level or not _boxes_close(boxes[i], boxes[j], JOIN_DISTANCE):
                    continue
                if frozenset((a.id, b.id)) in walls:
                    continue
                for portal in _portals(a.polygon, b.polygon):
                    self._add(portal, (a.id, b.id))
        for link in links:
            if link.zone_a not in self.areas or link.zone_b not in self.areas:
                continue
            na = self._add(link.point_a, (link.zone_a,))
            nb = self._add(link.point_b, (link.zone_b,))
            self.cross.setdefault(na, []).append((nb, link.seconds))
            self.cross.setdefault(nb, []).append((na, link.seconds))

    def _add(self, point: Point, zones: tuple[str, ...]) -> int:
        self.nodes.append(point)
        self.zones_of.append(zones)
        n = len(self.nodes) - 1
        for z in zones:
            self.in_zone[z].append(n)
        return n

    def field(
        self,
        x: float,
        y: float,
        level: int,
        zone: str | None,
        density: Callable[[str], float] = lambda _: 0.0,
    ) -> Field:
        """Calcula de una vez el tiempo desde cualquier sitio hasta (x, y, planta)."""
        speeds: dict[str, float] = {}

        def speed(z: str) -> float:
            if z not in speeds:
                speeds[z] = WALK_SPEED * crowd_speed_factor(density(z))
            return speeds[z]

        times: dict[int, float] = {}
        queue: list[tuple[float, int]] = []
        for n in self.in_zone.get(zone or "", ()):
            px, py = self.nodes[n]
            cost = math.hypot(px - x, py - y) * DETOUR / speed(zone or "")
            heapq.heappush(queue, (cost, n))
        while queue:
            cost, n = heapq.heappop(queue)
            if n in times:
                continue
            times[n] = cost
            px, py = self.nodes[n]
            for z in self.zones_of[n]:
                v = speed(z)
                for m in self.in_zone[z]:
                    if m not in times:
                        qx, qy = self.nodes[m]
                        step = math.hypot(px - qx, py - qy) * DETOUR / v
                        heapq.heappush(queue, (cost + step, m))
            for m, seconds in self.cross.get(n, ()):
                if m not in times:
                    heapq.heappush(queue, (cost + seconds, m))
        return Field(self, (x, y, level), zone, times, speed)


@dataclass(frozen=True)
class Field:
    router: Router
    target: tuple[float, float, int]
    zone: str | None
    times: dict[int, float]
    speed: Callable[[str], float]

    def seconds(self, x: float, y: float, level: int, zone: str | None) -> float:
        tx, ty, tlevel = self.target
        straight = math.hypot(x - tx, y - ty)
        best = math.inf
        if zone is not None and zone in self.router.areas:
            v = self.speed(zone)
            if zone == self.zone:
                best = straight * DETOUR / v
            for n in self.router.in_zone[zone]:
                if n in self.times:
                    px, py = self.router.nodes[n]
                    best = min(best, self.times[n] + math.hypot(px - x, py - y) * DETOUR / v)
        if math.isinf(best):
            best = straight * FALLBACK_DETOUR / WALK_SPEED
            best += abs(level - tlevel) * FALLBACK_LEVEL_SECONDS
        return best


def _boxes_close(a: tuple, b: tuple, gap: float) -> bool:
    return a[0] <= b[2] + gap and b[0] <= a[2] + gap and a[1] <= b[3] + gap and b[1] <= a[3] + gap


def _portals(a: Polygon, b: Polygon) -> list[Point]:
    """Puntos por los que se pasa de `a` a `b`: tramos de borde que se tocan (o casi)."""
    found: list[Point] = []
    run: list[Point] = []

    def close_run() -> None:
        if not run:
            return
        length = sum(math.dist(p, q) for p, q in zip(run, run[1:], strict=False))
        count = max(1, round(length / PORTAL_SPACING))
        for k in range(count):
            found.append(run[int((k + 0.5) * len(run) / count)])
        run.clear()

    # Se recorre el borde de la zona menor: así funciona también si una contiene a la otra.
    if area(a) > area(b):
        a, b = b, a
    for p, q in zip(a, [*a[1:], a[0]], strict=True):
        steps = max(1, math.ceil(math.dist(p, q) / 2.0))
        for k in range(steps):
            t = (k + 0.5) / steps
            x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
            if distance(b, x, y) <= JOIN_DISTANCE:
                run.append((x, y))
            else:
                close_run()
    close_run()
    return found
