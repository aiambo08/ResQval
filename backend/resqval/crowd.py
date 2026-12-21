"""Capa en vivo: posiciones de pases y personal → aforo, mapa de calor y alertas.

Vive en memoria y aparte de la base de datos: miles de lecturas por segundo no deben competir
con los comandos de la sala. Solo se guarda un resumen por zona y minuto (lo hace `Service`).

**Calidad del dato.** Cada lectura pasa, en este orden, por: formato → reloj → precisión →
duplicados y desorden → saltos imposibles → fuera del recinto → cambio de zona con histéresis.
Nada se descarta en silencio: cada motivo tiene su contador y la sala los muestra.

**Privacidad.** Del pase solo se conserva en memoria un resumen con clave aleatoria de este
arranque (no se puede volver al identificador), su última posición, y nada en disco.
"""

from __future__ import annotations

import hashlib
import math
import secrets
import threading
from collections import Counter, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from resqval.festival import Festival, Plan

# Umbrales de calidad.
MAX_FUTURE_SECONDS = 10.0
MAX_AGE_SECONDS = 120.0
MAX_ACCURACY_M = 60.0
DEFAULT_ACCURACY_M = 5.0
MAX_SPEED = {"attendee": 7.0, "staff": 12.0}  # m/s (el personal puede ir en vehículo)
JUMP_SLACK_M = 5.0
CONFIRM_RADIUS_M = 25.0
OUTSIDE_MARGIN_M = 25.0
# Un pase que deja de emitir sale del recuento; el personal conserva su último punto más tiempo
# (la ubicación en directo de Telegram apenas se envía cuando la persona está quieta).
ATTENDEE_TTL_SECONDS = 90.0
STAFF_TTL_SECONDS = 600.0

CELL_M = 5.0
SAMPLE_SECONDS = 15.0
HISTORY_SAMPLES = 480  # 2 h
TREND_SECONDS = 120.0
# Se prevé el límite solo si la zona ya va por esta parte de él, y a no más de estos minutos.
FORECAST_FILL = 0.4
FORECAST_MAX_MINUTES = 8.0
RAISE_SECONDS = 10.0
CLEAR_SECONDS = 20.0
# Más de esto no cabe físicamente: puede ser una avalancha o una caja de pases sin repartir.
IMPLAUSIBLE_DENSITY = 9.0

Kind = Literal["attendee", "staff"]
REJECTIONS = (
    "invalid",
    "future",
    "stale",
    "inaccurate",
    "duplicate",
    "late",
    "jump",
)
LEVELS = ("ok", "dense", "high", "critical")


@dataclass(slots=True)
class Track:
    t: float
    x: float
    y: float
    level: int
    acc: float
    zone: int  # índice en locator.areas; -1 = dentro del recinto pero sin zona; -2 = fuera
    source: str
    next_zone: int | None = None
    jump: tuple[float, float, float, int] | None = None  # (t, x, y, planta) por confirmar


@dataclass(frozen=True)
class StaffPosition:
    x: float
    y: float
    level: int
    zone_id: str | None
    at: float
    source: str
    outside: bool = False


@dataclass(frozen=True)
class ZoneStats:
    id: str
    count: int
    density: float
    peak: float
    capacity_ratio: float | None
    rate: float
    minutes_to_limit: float | None
    status: str
    implausible: bool


@dataclass
class Alarm:
    zone_id: str
    status: str
    since: float
    seen: float
    raised: bool = False


@dataclass(frozen=True)
class CrowdView:
    at: float
    total: int
    outside: int
    silent: int
    zones: list[ZoneStats]
    cells: list[tuple[int, int, int, float]]
    history: list[tuple[float, int]]
    counters: dict[str, int]


class Crowd:
    def __init__(self, festival: Festival, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.lock = threading.RLock()
        self._salt = secrets.token_bytes(16)
        self._staff_devices: dict[bytes, int] = {}
        self.set_plan(festival)

    def set_plan(self, festival: Festival) -> None:
        """Cambia de recinto: las posiciones del anterior dejan de tener sentido."""
        plan = Plan(festival)
        with self.lock:
            self.festival = festival
            self.plan = plan
            self._capacity = {z.id: z.capacity for z in festival.zones}
            self.reset()

    def reset(self) -> None:
        with self.lock:
            self.tracks: dict[bytes, Track] = {}
            self.staff: dict[int, Track] = {}
            self.counters: Counter[str] = Counter()
            self.history: deque[tuple[float, int, dict[int, tuple[int, float]]]] = deque(
                maxlen=HISTORY_SAMPLES
            )
            self._alarms: dict[str, Alarm] = {}
            self._view: CrowdView | None = None
            self._silent = 0
            self.last_real_at = 0.0

    # ------------------------------------------------------------------ identidad

    def _key(self, device: str) -> bytes:
        return hashlib.blake2b(device.encode(), key=self._salt, digest_size=10).digest()

    def set_staff_devices(self, devices: dict[str, int]) -> None:
        """Pases asignados a personal: se siguen por persona y no cuentan como público."""
        with self.lock:
            self._staff_devices = {self._key(d): actor for d, actor in devices.items()}
            for key in self._staff_devices:
                self.tracks.pop(key, None)

    def forget_staff(self, actor_id: int) -> None:
        with self.lock:
            self.staff.pop(actor_id, None)

    # ------------------------------------------------------------------ ingesta

    def ingest(self, readings: Iterable[Any], *, source: str = "sensor") -> dict[str, int]:
        """Procesa un lote. Una lectura mala nunca arrastra al resto. Devuelve el recuento."""
        now = self.clock()
        result: Counter[str] = Counter()
        parsed = []
        for raw in readings:
            result["received"] += 1
            item = self._parse(raw, now)
            if isinstance(item, str):
                result[item] += 1
            else:
                parsed.append(item)
        parsed.sort(key=lambda r: r[1])  # dentro del lote puede venir desordenado
        with self.lock:
            for device, t, x, y, level, acc in parsed:
                key = self._key(device)
                actor = self._staff_devices.get(key)
                if actor is not None:
                    outcome = self._track(self.staff, actor, "staff", t, x, y, level, acc, source)
                else:
                    outcome = self._track(self.tracks, key, "attendee", t, x, y, level, acc, source)
                result[outcome] += 1
            self.counters.update(result)
            if source != "simulation" and parsed:
                self.last_real_at = now
        return dict(result)

    def ingest_staff(self, actor_id: int, reading: dict[str, Any], source: str) -> str:
        """Posición de alguien del personal (p. ej., su ubicación en directo de Telegram)."""
        item = self._parse({"id": "-", **reading}, self.clock())
        if isinstance(item, str):
            return item
        _, t, x, y, level, acc = item
        with self.lock:
            current = self.staff.get(actor_id)
            if source == "simulation" and current is not None and current.source != source:
                return "duplicate"  # un dato real siempre manda sobre el simulado
            if current is not None and current.source == "simulation" and source != "simulation":
                del self.staff[actor_id]
            return self._track(self.staff, actor_id, "staff", t, x, y, level, acc, source)

    def clear_simulation(self) -> None:
        with self.lock:
            staff = {k: tr for k, tr in self.staff.items() if tr.source != "simulation"}
            self.reset()
            self.staff = staff

    def _parse(
        self, raw: Any, now: float
    ) -> str | tuple[str, float, float, float, int | None, float]:
        """Normaliza una lectura o devuelve el motivo del rechazo."""
        if not isinstance(raw, dict):
            return "invalid"
        device = raw.get("id")
        if isinstance(device, int) and not isinstance(device, bool):
            device = str(device)
        if not isinstance(device, str) or not 1 <= len(device) <= 64:
            return "invalid"
        try:
            t = float(raw["t"]) if raw.get("t") is not None else now
            if t > 1e11:  # milisegundos: error muy común de los fabricantes
                t /= 1000
            acc = float(raw["acc"]) if raw.get("acc") is not None else DEFAULT_ACCURACY_M
            level = int(raw["level"]) if raw.get("level") is not None else None
            if raw.get("lat") is not None:
                lat, lon = float(raw["lat"]), float(raw["lon"])
                if self.plan.georef is None or (lat == 0 and lon == 0):
                    return "invalid"  # (0, 0) es lo que manda un GPS sin señal
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    return "invalid"
                x, y = self.plan.georef.to_xy(lat, lon)
            else:
                x, y = float(raw["x"]), float(raw["y"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return "invalid"
        if not (math.isfinite(t) and math.isfinite(x) and math.isfinite(y) and math.isfinite(acc)):
            return "invalid"
        if acc < 0:
            return "invalid"
        if t > now + MAX_FUTURE_SECONDS:
            return "future"
        if t < now - MAX_AGE_SECONDS:
            return "stale"
        if acc > MAX_ACCURACY_M:
            return "inaccurate"
        return device, t, x, y, level, acc

    def _track(
        self,
        tracks: dict[Any, Track],
        key: Any,
        kind: Kind,
        t: float,
        x: float,
        y: float,
        level: int | None,
        acc: float,
        source: str,
    ) -> str:
        track = tracks.get(key)
        if track is None:
            level = self.plan.ground if level is None else level
            zone = self._zone(x, y, level)
            tracks[key] = Track(t, x, y, level, acc, zone, source)
            return "accepted"
        if t == track.t:
            return "duplicate"
        if t < track.t:
            return "late"
        if level is None:
            level = track.level
        # Un salto que nadie puede andar se retiene; si las lecturas siguientes confirman el sitio
        # nuevo, el error era la posición anterior y se acepta.
        slack = acc + track.acc + JUMP_SLACK_M
        reach = MAX_SPEED[kind] * (t - track.t) + slack
        if math.hypot(x - track.x, y - track.y) > reach:
            previous = track.jump
            track.jump = (t, x, y, level)
            confirmed = (
                previous is not None
                and t > previous[0]
                and math.hypot(x - previous[1], y - previous[2])
                <= CONFIRM_RADIUS_M + MAX_SPEED[kind] * (t - previous[0])
            )
            if not confirmed:
                return "jump"
            track.next_zone = None
            track.zone = self._zone(x, y, level)
        else:
            self._move_zone(track, self._zone(x, y, level))
        track.jump = None
        track.t, track.x, track.y, track.level, track.acc = t, x, y, level, acc
        track.source = source
        return "accepted"

    def _zone(self, x: float, y: float, level: int) -> int:
        index = self.plan.locator.index(x, y, level)
        if index >= 0:
            return index
        x0, y0, x1, y1 = self.plan.locator.bounds
        m = OUTSIDE_MARGIN_M
        return -1 if x0 - m <= x <= x1 + m and y0 - m <= y <= y1 + m else -2

    @staticmethod
    def _move_zone(track: Track, zone: int) -> None:
        """Cambiar de zona exige dos lecturas seguidas: el ruido del GPS en un borde no cuenta."""
        if zone == track.zone:
            track.next_zone = None
        elif track.next_zone == zone or track.zone < 0:
            track.zone, track.next_zone = zone, None
        else:
            track.next_zone = zone

    # ------------------------------------------------------------------ consulta

    def staff_position(self, actor_id: int) -> StaffPosition | None:
        with self.lock:
            track = self.staff.get(actor_id)
            if track is None or self.clock() - track.t > STAFF_TTL_SECONDS:
                return None
            zone = self.plan.areas[track.zone].id if track.zone >= 0 else None
            return StaffPosition(
                track.x, track.y, track.level, zone, track.t, track.source, track.zone == -2
            )

    def densities(self) -> dict[str, float]:
        return {z.id: z.density for z in self.view().zones}

    def view(self) -> CrowdView:
        """Foto del público; se recalcula como mucho una vez por segundo."""
        now = self.clock()
        with self.lock:
            if self._view is None or not 0 <= now - self._view.at < 1.0:
                self._view = self._compute(now)
            return self._view

    def _compute(self, now: float) -> CrowdView:
        silent = [k for k, tr in self.tracks.items() if now - tr.t > ATTENDEE_TTL_SECONDS]
        for key in silent:
            del self.tracks[key]
        self._silent += len(silent)

        scale = 1 / self.festival.tracked_ratio
        counts: Counter[int] = Counter()
        cells: Counter[tuple[int, int, int]] = Counter()
        cells_by_zone: dict[int, Counter[tuple[int, int, int]]] = {}
        outside = 0
        for tr in self.tracks.values():
            if tr.zone == -2:
                outside += 1
                continue
            counts[tr.zone] += 1
            cell = (tr.level, int(tr.x // CELL_M), int(tr.y // CELL_M))
            cells[cell] += 1
            if tr.zone >= 0:
                cells_by_zone.setdefault(tr.zone, Counter())[cell] += 1

        cell_area = CELL_M * CELL_M
        zones = []
        for index, a in enumerate(self.plan.areas):
            count = counts.get(index, 0) * scale
            density = count / a.area
            busiest = max(cells_by_zone.get(index, {}).values(), default=0) * scale / cell_area
            # En zonas menores que una celda, el pico es su propia densidad.
            peak = max(density, busiest) if a.area >= cell_area else density
            zones.append(self._zone_stats(index, count, density, peak, now))
        total = round(sum(counts.values()) * scale)
        return CrowdView(
            at=now,
            total=total,
            outside=outside,
            silent=self._silent,
            zones=zones,
            cells=[(*cell, round(n * scale / cell_area, 2)) for cell, n in cells.items()],
            history=[(t, n) for t, n, _ in self.history],
            counters=dict(self.counters),
        )

    def _zone_stats(
        self, index: int, count: float, density: float, peak: float, now: float
    ) -> ZoneStats:
        a = self.plan.areas[index]
        capacity = self._capacity[a.id]
        dense, high, critical = self.festival.density_limits
        ratio = count / capacity if capacity else None
        status = "ok"
        if peak >= critical:
            status = "critical"
        elif peak >= high or (ratio is not None and ratio >= 1):
            status = "high"
        elif peak >= dense or (ratio is not None and ratio >= 0.9):
            status = "dense"
        # Tendencia de los últimos minutos y, si sube, cuándo llegaría al límite: el del aforo o,
        # antes incluso, el de densidad en su punto más lleno (así empiezan los aplastamientos).
        rate, peak_rate = self._trend(index, now)
        waits = []
        if capacity and capacity * FORECAST_FILL <= count < capacity and rate > 1:
            waits.append((capacity - count) / rate)
        if high * FORECAST_FILL <= peak < high and peak_rate > 0.1:
            waits.append((high - peak) / peak_rate)
        minutes = min(waits, default=math.inf)
        return ZoneStats(
            id=a.id,
            count=round(count),
            density=round(density, 2),
            peak=round(peak, 2),
            capacity_ratio=round(ratio, 3) if ratio is not None else None,
            rate=round(rate, 1),
            minutes_to_limit=round(minutes, 1) if minutes <= FORECAST_MAX_MINUTES else None,
            status=status,
            implausible=peak > IMPLAUSIBLE_DENSITY,
        )

    def _trend(self, index: int, now: float) -> tuple[float, float]:
        """Por minuto, cuánto crecen las personas y el pico de densidad de una zona.

        Pendiente de la recta de mínimos cuadrados: una muestra ruidosa no la desvía.
        """
        window = [
            (t - now, zones.get(index, (0, 0.0)))
            for t, _, zones in self.history
            if now - t <= TREND_SECONDS
        ]
        if len(window) < 4:
            return 0.0, 0.0
        mean_t = sum(t for t, _ in window) / len(window)
        spread = sum((t - mean_t) ** 2 for t, _ in window)
        if spread == 0:
            return 0.0, 0.0
        people = sum((t - mean_t) * v[0] for t, v in window) / spread
        peak = sum((t - mean_t) * v[1] for t, v in window) / spread
        return 60 * people, 60 * peak

    # ------------------------------------------------------------------ reloj

    def tick(self) -> list[tuple[ZoneStats, bool]]:
        """Toma muestras y actualiza alarmas. Devuelve las que empiezan (True) o acaban (False).

        Una alarma necesita mantenerse unos segundos para saltar y para apagarse: así un pico
        de una lectura no hace parpadear la sala.
        """
        view = self.view()
        now = view.at
        changes: list[tuple[ZoneStats, bool]] = []
        with self.lock:
            if self.tracks or self.history:
                last = self.history[-1][0] if self.history else -math.inf
                if now - last >= SAMPLE_SECONDS:
                    index = {a.id: i for i, a in enumerate(self.plan.areas)}
                    counts = {index[z.id]: (z.count, z.peak) for z in view.zones if z.count}
                    self.history.append((now, view.total, counts))
            for zone in view.zones:
                bad = zone.status in ("high", "critical")
                alarm = self._alarms.get(zone.id)
                if bad:
                    if alarm is None:
                        self._alarms[zone.id] = Alarm(zone.id, zone.status, now, now)
                        continue
                    worse = LEVELS.index(zone.status) > LEVELS.index(alarm.status)
                    if not alarm.raised and now - alarm.since >= RAISE_SECONDS:
                        alarm.raised = True
                        alarm.status = zone.status
                        changes.append((zone, True))
                    elif alarm.raised and worse:
                        alarm.status = zone.status
                        changes.append((zone, True))
                    alarm.seen = now
                elif alarm is not None and (not alarm.raised or now - alarm.seen >= CLEAR_SECONDS):
                    del self._alarms[zone.id]
                    if alarm.raised:
                        changes.append((zone, False))
        return changes

    def alarms(self) -> dict[str, Alarm]:
        with self.lock:
            return {k: a for k, a in self._alarms.items() if a.raised}
