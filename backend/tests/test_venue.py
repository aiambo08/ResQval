"""Recinto: importación de ficheros, OpenStreetMap y cambio en caliente."""

from __future__ import annotations

import asyncio
import math
from pathlib import Path

import httpx2
import pytest
from conftest import DIRECTOR, DIRECTOR_TOKEN, OPERATOR, OPERATOR_TOKEN, Clock, cid
from fastapi.testclient import TestClient

from resqval import commands as c
from resqval import geo, osm
from resqval.domain import DomainError, Role
from resqval.festival import Plan, load_festival
from resqval.service import Service
from resqval.venue_build import parse_venue, sample_stadium, stadium_from_osm

LAT, LON = 40.4362, -3.5998


def lonlat(x: float, y: float) -> list[float]:
    lat, lon = geo.GeoRef(LAT, LON).to_latlon(x, y)
    return [lon, lat]


def feature(props: dict, corners: tuple[float, float, float, float]) -> dict:
    x0, y0, x1, y1 = corners
    ring = [lonlat(x0, y0), lonlat(x1, y0), lonlat(x1, y1), lonlat(x0, y1), lonlat(x0, y0)]
    return {
        "type": "Feature",
        "properties": props,
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


def geojson(*features: dict) -> dict:
    return {"type": "FeatureCollection", "name": "Palacio", "features": list(features)}


def test_geojson_keeps_real_sizes_levels_and_metadata() -> None:
    venue = parse_venue(
        geojson(
            feature(
                {"name": "Sector 101", "level": "1", "aforo": "300.0", "kind": "grada"},
                (0, 0, 40, 20),
            ),
            feature({"nombre": "Sector 101", "level": 0, "aliases": "fondo, sur"}, (0, 0, 40, 20)),
            feature({"kind": "edificio"}, (-10, -10, 50, 30)),
        )
    )
    upper, lower = venue.zones
    assert geo.area(upper.polygon) == pytest.approx(800, rel=0.01)
    assert (upper.level, upper.capacity, upper.kind) == (1, 300, "grada")
    assert upper.id != lower.id and lower.aliases == ["fondo", "sur"]
    assert [level.id for level in venue.levels] == [0, 1]
    assert len(venue.decor) == 1 and venue.georef is not None


def test_geojson_stairs_connect_their_floors() -> None:
    venue = parse_venue(
        geojson(
            feature({"name": "Pasillo 0", "level": 0}, (0, 0, 50, 10)),
            feature({"name": "Pasillo 1", "level": 1}, (0, 0, 50, 10)),
            feature({"name": "Escalera A", "level": "0;1", "kind": "stairs"}, (50, 0, 55, 10)),
        )
    )
    assert len(venue.links) == 1
    p = Plan(venue)
    field = p.router.field(*p.by_id["pasillo_1"].anchor, 1, "pasillo_1")
    assert any(n in field.times for n in p.router.in_zone["pasillo_0"])


def test_cad_export_in_metres_is_recentred() -> None:
    ring = [[442000, 4476000], [442050, 4476000], [442050, 4476030], [442000, 4476030]]
    data = {
        "type": "FeatureCollection",
        "features": [
            {
                "properties": {"name": "Nave"},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        ],
    }
    venue = parse_venue(data)
    assert venue.georef is None
    assert geo.area(venue.zones[0].polygon) == pytest.approx(1500)
    assert max(abs(v) for p in venue.zones[0].polygon for v in p) < 60


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"hola": 1},
        {"type": "FeatureCollection", "features": []},
        {"name": "X", "zones": [{"id": "a", "name": "A", "polygon": [[0, 0], [1, 1]]}]},
        {"name": "X", "zones": [{"id": "a", "name": "A"}], "links": [{"a": "a", "b": "z"}]},
        geojson({"properties": {}, "geometry": {"type": "Polygon", "coordinates": [["x"]]}}),
    ],
)
def test_bad_files_explain_themselves(data) -> None:
    with pytest.raises(DomainError) as e:
        parse_venue(data)
    assert e.value.code == "invalid_venue" and e.value.message


def osm_elements() -> list[dict]:
    """Un estadio como los de OpenStreetMap: contorno, césped y puertas (nodos aparte)."""
    elements: list[dict] = []

    def way(wid: int, points: list[tuple[float, float]], tags: dict) -> None:
        ids = []
        for i, (x, y) in enumerate(points):
            lon, lat = lonlat(x, y)
            elements.append({"type": "node", "id": wid * 1000 + i, "lat": lat, "lon": lon})
            ids.append(wid * 1000 + i)
        elements.append({"type": "way", "id": wid, "nodes": [*ids, ids[0]], "tags": tags})

    circle = [
        (130 * math.cos(math.radians(a)), 110 * math.sin(math.radians(a)))
        for a in range(0, 360, 10)
    ]
    way(1, circle, {"leisure": "stadium", "name": "Estadio Real"})
    way(2, [(-52, -34), (52, -34), (52, 34), (-52, 34)], {"leisure": "pitch"})
    for i, angle in enumerate((0, 5, 90, 200)):  # las dos primeras están pegadas
        a = math.radians(angle)
        lon, lat = lonlat(130 * math.cos(a), 110 * math.sin(a))
        tags = {"entrance": "yes", "ref": str(i + 10)}
        elements.append({"type": "node", "id": 9000 + i, "lat": lat, "lon": lon, "tags": tags})
    return elements


def test_stadium_from_osm() -> None:
    venue = stadium_from_osm(osm_elements(), "way", 1, tiers=3, sectors=12)
    assert venue.name == "Estadio Real" and venue.approximate
    assert "OpenStreetMap" in venue.attribution
    assert [level.id for level in venue.levels] == [0, 1, 2]
    assert sum(z.kind == "grada" for z in venue.zones) == 36
    assert [z.name for z in venue.zones if z.kind == "acceso"] == [
        "Puerta 10",
        "Puerta 12",
        "Puerta 13",
    ]
    # Las gradas de una planta no se pisan entre sí ni invaden el césped.
    p = Plan(venue)
    for a in p.areas:
        assert p.locator.find(*a.anchor, a.level) == a.id


def test_osm_without_outline_or_down() -> None:
    with pytest.raises(DomainError):
        stadium_from_osm([], "way", 1, tiers=2, sectors=12)

    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.host)
        if "overpass" in request.url.host:
            return httpx2.Response(504)
        return httpx2.Response(200, json={"elements": osm_elements()})

    transport = httpx2.MockTransport(handler)
    bounds = (40.43, 40.44, -3.61, -3.60)
    elements = asyncio.run(osm.fetch_elements(bounds, transport))
    assert elements and calls == ["overpass-api.de", "api.openstreetmap.org"]

    down = httpx2.MockTransport(lambda _: httpx2.Response(500))
    with pytest.raises(DomainError) as e:
        asyncio.run(osm.fetch_elements(bounds, down))
    assert e.value.code == "osm_unavailable"
    with pytest.raises(DomainError):
        asyncio.run(osm.fetch_elements((40.0, 41.0, -4.0, -3.0), transport))


def test_osm_search_keeps_only_venue_sized_places() -> None:
    row = {"osm_type": "way", "osm_id": 5, "name": "Estadio", "display_name": "Estadio, Madrid"}
    rows = [
        {**row, "boundingbox": ["40.434", "40.438", "-3.602", "-3.598"]},
        {**row, "boundingbox": ["40.0", "41.0", "-4", "-3"]},  # una ciudad
        {**row, "osm_type": "node", "boundingbox": ["40", "40", "-3", "-3"]},
        {"osm_type": "way"},
    ]
    transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json=rows))
    assert [p.osm_id for p in asyncio.run(osm.search("estadio", transport))] == [5]


# ---------------------------------------------------------------- cambio en caliente


def test_venue_survives_restart_and_restore(tmp_path: Path, clock: Clock) -> None:
    db = tmp_path / "v.sqlite"
    svc = Service(db, load_festival(), clock=clock)
    actor = svc.execute(
        c.CreateActor(command_id=cid(), name="Marta", roles=[Role.sanitario], zone_id="vip"),
        DIRECTOR,
    ).actor_id
    before = svc.venue_version
    backup = svc.create_backup()
    with pytest.raises(DomainError):
        svc.set_venue(sample_stadium(), OPERATOR)
    svc.set_venue(sample_stadium(), DIRECTOR)
    state = svc.snapshot()
    assert state.festival == "Estadio de ejemplo" and state.venue_version != before
    # Su zona ya no existe: se queda sin zona en vez de apuntar a una fantasma.
    assert next(a for a in state.actors if a.id == actor).zone_id is None
    svc.close()

    svc = Service(db, load_festival(), clock=clock)
    assert svc.festival.name == "Estadio de ejemplo"
    svc.restore_backup(backup.name, DIRECTOR)
    assert svc.venue_version == before
    assert {z.id for z in svc.snapshot().zones} == {z.id for z in load_festival().zones}
    svc.close()


def test_venue_cannot_orphan_open_incidents(service: Service) -> None:
    service.execute(c.CreateIncident(command_id=cid(), text="Pelea", zone_id="vip"), OPERATOR)
    with pytest.raises(DomainError) as e:
        service.set_venue(sample_stadium(), DIRECTOR)
    assert e.value.code == "venue_in_use" and service.festival.name == "Festival de ejemplo"
    assert any(z.id == "vip" for z in service.snapshot().zones)


def test_venue_api(client: TestClient) -> None:
    director = {"Authorization": f"Bearer {DIRECTOR_TOKEN}"}
    operator = {"Authorization": f"Bearer {OPERATOR_TOKEN}"}
    assert client.get("/api/venue").status_code == 401
    body = {"source": "file", "data": geojson(feature({"name": "Nave"}, (0, 0, 40, 20)))}
    assert client.post("/api/venue/preview", json=body, headers=operator).status_code == 403
    preview = client.post("/api/venue/preview", json=body, headers=director)
    assert preview.status_code == 200, preview.text
    assert client.get("/api/venue", headers=operator).json()["name"] == "Festival de ejemplo"
    assert client.put("/api/venue", json=preview.json(), headers=director).status_code == 200
    assert client.get("/api/venue", headers=operator).json()["zones"][0]["id"] == "nave"
    assert client.put("/api/venue", json=preview.json(), headers=operator).status_code == 403
