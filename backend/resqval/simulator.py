"""Público y personal simulados, para enseñar y probar la sala sin pases ni sensores reales.

Genera lecturas como las de un sistema de pases, errores incluidos (duplicados, desorden,
saltos, falta de señal), y las mete por la misma puerta que las reales: lo que se ve en la
demostración es el mismo filtro que funcionará con hardware.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

from resqval import geo
from resqval.festival import Festival, Plan

PEOPLE_SPEED = 1.3
STAFF_SPEED = 1.6
REPORT_SECONDS = 5.0
NOISE_M = 1.5
PREFILLED = 0.6
ARRIVAL_SECONDS = 240.0
SURGE_AT = 75.0
SURGE_SHARE = 0.55
SURGE_SPREAD_M = 3.5

Target = tuple[float, float, int, str | None]


@dataclass(slots=True)
class Walker:
    x: float
    y: float
    level: int
    zone: str
    goal: Target
    waypoint: tuple[float, float] | None = None
    node: int | None = None
    # Escalera en curso: (inicio, fin, desde, hasta, nodo de llegada)
    stairs: tuple[float, float, geo.Point, geo.Point, int] | None = None
    report_at: float = 0.0


@dataclass
class Simulator:
    festival: Festival
    plan: Plan
    people: int
    started: float
    rng: random.Random = field(default_factory=random.Random)

    def __post_init__(self) -> None:
        self.walkers: dict[str, Walker] = {}
        self.staff: dict[int, Walker] = {}
        self._fields: dict[Target, geo.Field] = {}
        self._last = self.started
        self._surged = False
        kinds = {z.id: z.kind for z in self.festival.zones}
        areas = self.plan.areas
        self.doors = [a for a in areas if kinds[a.id] == "acceso"] or areas[:1]
        audience = [a for a in areas if kinds[a.id] in ("grada", "pista", "publico", "escenario")]
        self.audience = audience or areas
        weights = {"escenario": 3.0, "publico": 1.5}
        self.weights = [a.area * weights.get(kinds[a.id], 1.0) for a in self.audience]
        # Donde se formará la aglomeración: un paso o, si no hay, el escenario principal.
        busy = [a for a in areas if kinds[a.id] == "escenario"]
        busy = busy or [a for a in areas if kinds[a.id] == "paso" and a.level == self.plan.ground]
        self.hot = max(busy or self.audience, key=lambda a: a.area)

    def _spot(self, a: geo.Area) -> geo.Point:
        x0, y0, x1, y1 = geo.bbox(a.polygon)
        for _ in range(40):
            x, y = self.rng.uniform(x0, x1), self.rng.uniform(y0, y1)
            if geo.contains(a.polygon, x, y):
                return x, y
        return a.anchor

    def _new_person(self, *, seated: bool) -> Walker:
        dest = self.rng.choices(self.audience, self.weights)[0]
        spot = self._spot(dest)
        start = dest if seated else self.rng.choice(self.doors)
        x, y = spot if seated else self._spot(start)
        return Walker(x, y, start.level, start.id, (*spot, dest.level, dest.id))

    def step(self, now: float, staff: dict[int, tuple[str | None, Target | None]]) -> list[dict]:
        """Avanza hasta `now` y devuelve las lecturas de público de este intervalo.

        `staff`: persona → (zona habitual, destino si está atendiendo un aviso).
        """
        dt = min(5.0, max(0.0, now - self._last))
        self._last = now
        elapsed = now - self.started
        inside = min(1.0, PREFILLED + (1 - PREFILLED) * elapsed / ARRIVAL_SECONDS)
        while len(self.walkers) < self.people * inside:
            seated = len(self.walkers) < self.people * PREFILLED
            person = self._new_person(seated=seated)
            person.report_at = now + self.rng.uniform(0, REPORT_SECONDS)
            self.walkers[f"SIM-{len(self.walkers):06d}"] = person
        if not self._surged and elapsed >= SURGE_AT:
            self._surged = True
            self._surge()
        readings: list[dict] = []
        for device, w in self.walkers.items():
            self._walk(w, dt, now, PEOPLE_SPEED)
            if now >= w.report_at:
                w.report_at = now + REPORT_SECONDS * self.rng.uniform(0.9, 1.1)
                readings += self._report(device, w, now)
        self._move_staff(staff, dt, now)
        return readings

    def _surge(self) -> None:
        """Parte del público acude al mismo punto: la situación que hay que ver venir."""
        hx, hy = self.hot.anchor
        for w in self.walkers.values():
            near = w.level == self.hot.level and math.hypot(w.x - hx, w.y - hy) < 150
            if near and self.rng.random() < SURGE_SHARE:
                for _ in range(20):
                    x = self.rng.gauss(hx, SURGE_SPREAD_M)
                    y = self.rng.gauss(hy, SURGE_SPREAD_M)
                    if geo.contains(self.hot.polygon, x, y):
                        break
                else:
                    x, y = hx, hy
                w.goal, w.waypoint, w.node = (x, y, self.hot.level, self.hot.id), None, None

    def _report(self, device: str, w: Walker, now: float) -> list[dict]:
        rng = self.rng
        reading: dict[str, Any] = {
            "id": device,
            "t": round(now, 2),
            "x": round(w.x + rng.gauss(0, NOISE_M), 2),
            "y": round(w.y + rng.gauss(0, NOISE_M), 2),
            "level": w.level,
            "acc": round(rng.uniform(1.5, 6), 1),
        }
        dice = rng.random()
        if dice < 0.02:
            return [reading, dict(reading)]  # la red reenvía el mismo mensaje
        if dice < 0.03:
            return [{**reading, "x": reading["x"] + rng.choice((-1, 1)) * rng.uniform(150, 600)}]
        if dice < 0.035:
            return [{**reading, "acc": 150.0}]
        if dice < 0.04:
            return [{**reading, "t": now - 300}]
        if dice < 0.042:
            return [{**reading, "x": None}]
        return [reading]

    # ------------------------------------------------------------------ movimiento

    def _field(self, goal: Target) -> geo.Field:
        # El público va al centro de su zona y allí a su sitio: un campo por zona, no por persona.
        zone = self.plan.by_id.get(goal[3] or "")
        key: Target = (*zone.anchor, zone.level, zone.id) if zone else goal
        if key not in self._fields:
            self._fields[key] = self.plan.router.field(*key)
        return self._fields[key]

    def _next(self, w: Walker, now: float) -> None:
        """Elige el siguiente punto del camino más rápido hacia el destino."""
        gx, gy, glevel, gzone = w.goal
        router = self.plan.router
        times = self._field(w.goal).times
        if w.node is not None:
            if gzone in router.zones_of[w.node] and glevel == w.level:
                w.zone, w.node, w.waypoint = gzone or w.zone, None, (gx, gy)
                return
            for m, seconds in router.cross.get(w.node, ()):
                if times.get(m, math.inf) < times.get(w.node, math.inf):
                    a, b = router.nodes[w.node], router.nodes[m]
                    w.stairs = (now, now + max(1.0, seconds), a, b, m)
                    return
            zones = router.zones_of[w.node]
        elif w.zone == gzone and w.level == glevel:
            w.waypoint = (gx, gy)
            return
        else:
            zones = (w.zone,)
        best, node = math.inf, None
        here = times.get(w.node, math.inf) if w.node is not None else math.inf
        for z in zones:
            for m in router.in_zone.get(z, ()):
                if times.get(m, math.inf) < here:
                    mx, my = router.nodes[m]
                    cost = times[m] + math.hypot(mx - w.x, my - w.y) / PEOPLE_SPEED
                    if cost < best:
                        best, node = cost, m
        if node is None:
            w.waypoint, w.node = (w.x, w.y), None  # sin camino: se queda donde está
            w.goal = (w.x, w.y, w.level, w.zone)
            return
        w.node, w.waypoint = node, router.nodes[node]

    def _walk(self, w: Walker, dt: float, now: float, speed: float) -> None:
        if w.stairs:
            begin, end, a, b, node = w.stairs
            t = min(1.0, (now - begin) / (end - begin))
            w.x, w.y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            zone = self.plan.router.zones_of[node][0]
            if t >= 0.5:
                w.level, w.zone = self.plan.by_id[zone].level, zone
            if t >= 1:
                w.stairs, w.node = None, node
                self._next(w, now)
            return
        budget = speed * dt
        for _ in range(8):
            if w.waypoint is None:
                self._next(w, now)
                if w.stairs or w.waypoint is None:
                    return
            wx, wy = w.waypoint
            d = math.hypot(wx - w.x, wy - w.y)
            if d > budget:
                w.x += (wx - w.x) * budget / d
                w.y += (wy - w.y) * budget / d
                return
            w.x, w.y = wx, wy
            budget -= d
            if w.node is None:
                return  # ha llegado a su sitio
            w.waypoint = None

    def _move_staff(
        self, staff: dict[int, tuple[str | None, Target | None]], dt: float, now: float
    ) -> None:
        for gone in set(self.staff) - set(staff):
            del self.staff[gone]
        for actor_id, (home, target) in staff.items():
            w = self.staff.get(actor_id)
            if w is None:
                a = self.plan.by_id.get(home or "") or self.rng.choice(self.doors)
                x, y = self._spot(a)
                w = self.staff[actor_id] = Walker(x, y, a.level, a.id, (x, y, a.level, a.id))
            if target is not None and target[3] is not None and w.goal != target:
                w.goal, w.waypoint, w.node = target, None, None
            elif target is None and w.waypoint == (w.x, w.y) and self.rng.random() < 0.05:
                a = self.plan.by_id.get(home or "") or self.plan.by_id[w.zone]
                x, y = self._spot(a)
                w.goal, w.waypoint, w.node = (x, y, a.level, a.id), None, None
            self._walk(w, dt, now, STAFF_SPEED)

    def staff_readings(self, now: float) -> dict[int, dict[str, Any]]:
        return {
            actor_id: {
                "t": now,
                "x": w.x + self.rng.gauss(0, 0.8),
                "y": w.y + self.rng.gauss(0, 0.8),
                "level": w.level,
                "acc": 3.0,
            }
            for actor_id, w in self.staff.items()
        }
