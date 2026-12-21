"""Geometría: zonas, coordenadas y tiempos de llegada."""

from __future__ import annotations

import math

import pytest

from resqval import geo
from resqval.festival import Festival, Plan, load_festival
from resqval.venue_build import sample_stadium


def box(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def plan(zones: list[dict], **extra) -> Plan:
    return Plan(Festival(name="Prueba", zones=zones, **extra))


def zone(zid: str, polygon, level: int = 0, **extra) -> dict:
    return {"id": zid, "name": zid, "polygon": polygon, "level": level, **extra}


def test_area_and_anchor_inside_even_for_a_c_shape() -> None:
    assert geo.area(box(0, 0, 10, 5)) == 50
    c_shape = [(0, 0), (30, 0), (30, 5), (5, 5), (5, 25), (30, 25), (30, 30), (0, 30)]
    assert geo.contains(c_shape, *geo.anchor(c_shape))


def test_georef_round_trip_and_scale() -> None:
    ref = geo.GeoRef(40.4362, -3.5995, rotation=30)
    lat, lon = ref.to_latlon(120, -45)
    x, y = ref.to_xy(lat, lon)
    assert (x, y) == pytest.approx((120, -45), abs=1e-6)
    north = geo.GeoRef(40.4362, -3.5995).to_xy(40.4362 + 100 / 111_320, -3.5995)
    assert north == pytest.approx((0, 100), abs=0.01)


def test_locator_agrees_with_exact_geometry_and_prefers_the_smallest() -> None:
    p = Plan(sample_stadium())
    medical = p.by_id["puesto_medico_este"]
    assert p.locator.find(*medical.anchor, 0) == "puesto_medico_este"
    for a in p.areas:
        assert p.locator.find(*a.anchor, a.level) in {a.id, "puesto_medico_este"} | {
            b.id for b in p.areas if b.area < a.area
        }
    assert p.locator.find(5000, 5000, 0) is None
    assert p.locator.find(0, 0, 99) is None


def test_straight_line_in_open_space() -> None:
    p = plan([zone("a", box(0, 0, 100, 20))])
    field = p.router.field(90, 10, 0, "a")
    assert field.seconds(10, 10, 0, "a") == pytest.approx(80 * geo.DETOUR / geo.WALK_SPEED)


def test_route_goes_around_a_wall() -> None:
    # A y B se tocan, pero hay un muro: hay que dar la vuelta por C.
    zones = [
        zone("a", box(0, 0, 50, 20)),
        zone("b", box(0, 20, 50, 40)),
        zone("c", box(50, 0, 60, 40)),
    ]
    direct = plan(zones).router.field(5, 35, 0, "b").seconds(5, 5, 0, "a")
    around = plan(zones, blocked=[("a", "b")]).router.field(5, 35, 0, "b").seconds(5, 5, 0, "a")
    assert direct < 30
    assert around > 2 * direct


def test_other_floor_goes_through_the_stairs() -> None:
    zones = [zone("p0", box(0, 0, 100, 10)), zone("p1", box(0, 0, 100, 10), level=1)]
    link = {"a": "p0", "b": "p1", "a_point": (95, 5), "b_point": (95, 5), "seconds": 40}
    field = plan(zones, links=[link]).router.field(5, 5, 1, "p1")
    # Justo debajo del aviso, pero hay que ir a la escalera y volver.
    expected = 40 + 2 * 90 * geo.DETOUR / geo.WALK_SPEED
    assert field.seconds(5, 5, 0, "p0") == pytest.approx(expected, rel=0.01)


def test_crowd_slows_the_route() -> None:
    p = plan([zone("a", box(0, 0, 100, 20))])
    free = p.router.field(90, 10, 0, "a").seconds(10, 10, 0, "a")
    packed = p.router.field(90, 10, 0, "a", density=lambda _: 4.0).seconds(10, 10, 0, "a")
    assert packed > 3 * free
    factors = [geo.crowd_speed_factor(d) for d in (0, 0.5, 1, 2, 3, 4, 5, 8)]
    assert factors == sorted(factors, reverse=True) and factors[0] == 1 and factors[-1] == 0.15


def test_every_zone_of_the_samples_is_reachable() -> None:
    for venue in (load_festival(), sample_stadium()):
        p = Plan(venue)
        start = p.areas[0]
        field = p.router.field(*start.anchor, start.level, start.id)
        for a in p.areas:
            nodes = p.router.in_zone[a.id]
            assert nodes and any(n in field.times for n in nodes), f"{a.id} aislada"
            assert math.isfinite(field.seconds(*a.anchor, a.level, a.id))
