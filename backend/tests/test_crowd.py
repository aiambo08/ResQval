"""Datos en vivo: calidad de las lecturas, aforo, alertas, ingesta y demostración."""

from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import DIRECTOR, DIRECTOR_TOKEN, OPERATOR, Clock, cid
from fastapi.testclient import TestClient

from resqval import commands as c
from resqval.api.app import create_app
from resqval.config import Settings
from resqval.crowd import ATTENDEE_TTL_SECONDS, RAISE_SECONDS, Crowd
from resqval.domain import DomainError, Role
from resqval.festival import Festival
from resqval.service import Service

INGEST_TOKEN = "pasarela-de-pruebas-123"


def venue(**extra) -> Festival:
    """Dos zonas contiguas de 100×50 m y un origen georreferenciado."""
    data = {
        "name": "Prueba",
        "georef": {"lat": 40.4, "lon": -3.7},
        "zones": [
            {"id": "a", "name": "A", "polygon": [(0, 0), (100, 0), (100, 50), (0, 50)]},
            {"id": "b", "name": "B", "polygon": [(100, 0), (200, 0), (200, 50), (100, 50)]},
        ],
    }
    return Festival.model_validate({**data, **extra})


@pytest.fixture
def crowd(clock: Clock) -> Crowd:
    return Crowd(venue(), clock)


def read(crowd: Crowd, device: str, x: float, y: float, **extra) -> str:
    result = crowd.ingest([{"id": device, "t": crowd.clock(), "x": x, "y": y, **extra}])
    return next(k for k in result if k != "received")


def count(crowd: Crowd, clock: Clock, zone: str) -> int:
    clock.advance(1.01)  # la vista se comparte durante un segundo
    return next(z.count for z in crowd.view().zones if z.id == zone)


# ---------------------------------------------------------------- calidad


def test_duplicates_and_disorder_count_once(crowd: Crowd, clock: Clock) -> None:
    t = clock()
    r = {"id": "p1", "t": t, "x": 10, "y": 10}
    result = crowd.ingest([r, r, {**r, "t": t - 5, "x": 12}, {**r, "t": t - 3}])
    # El lote se ordena por hora: -5 y -3 valen, la de ahora también, y su copia no.
    assert result == {"received": 4, "accepted": 3, "duplicate": 1}
    assert crowd.ingest([{**r, "t": t - 4}]) == {"received": 1, "late": 1}
    assert count(crowd, clock, "a") == 1


def test_one_bad_reading_never_drops_the_batch(crowd: Crowd, clock: Clock) -> None:
    t = clock()
    good = {"id": "ok", "t": t, "x": 10, "y": 10}
    bad = [
        None,
        "texto",
        {},
        {"id": "", "x": 1, "y": 1},
        {"id": "p", "x": None, "y": 1},
        {"id": "p", "x": math.nan, "y": 1},
        {"id": "p", "x": math.inf, "y": 1},
        {"id": "p", "lat": 0, "lon": 0},  # GPS sin señal
        {"id": "p", "lat": 95, "lon": 0},
        {"id": "p", "x": 1, "y": 1, "acc": -3},
        {"id": "x" * 65, "x": 1, "y": 1},
    ]
    result = crowd.ingest([*bad, good])
    assert result == {"received": len(bad) + 1, "invalid": len(bad), "accepted": 1}


def test_clock_and_accuracy_limits(crowd: Crowd, clock: Clock) -> None:
    t = clock()
    base = {"x": 10, "y": 10}
    result = crowd.ingest(
        [
            {**base, "id": "1", "t": t + 60},
            {**base, "id": "2", "t": t - 600},
            {**base, "id": "3", "t": t, "acc": 200},
            {**base, "id": "4", "t": t * 1000},  # milisegundos: se corrige
        ]
    )
    assert result == {"received": 4, "future": 1, "stale": 1, "inaccurate": 1, "accepted": 1}


def test_impossible_jump_is_held_and_a_real_move_is_confirmed(crowd: Crowd, clock: Clock) -> None:
    assert read(crowd, "p", 10, 10) == "accepted"
    clock.advance(5)
    assert read(crowd, "p", 180, 10) == "jump"  # 170 m en 5 s
    assert count(crowd, clock, "a") == 1
    clock.advance(4)
    assert read(crowd, "p", 12, 10) == "accepted"  # era un rebote: sigue donde estaba
    clock.advance(5)
    assert read(crowd, "p", 180, 10) == "jump"  # un rebote suelto anterior no confirma nada
    clock.advance(5)
    assert read(crowd, "p", 182, 12) == "accepted"  # dos seguidas en el sitio nuevo
    assert count(crowd, clock, "b") == 1 and count(crowd, clock, "a") == 0


def test_noise_on_a_border_does_not_flap(crowd: Crowd, clock: Clock) -> None:
    read(crowd, "p", 95, 10)
    for x in (102, 98, 103, 97):  # entra y sale por el ruido
        clock.advance(3)
        read(crowd, "p", x, 10)
        assert count(crowd, clock, "a") == 1
    for x in (108, 112):
        clock.advance(3)
        read(crowd, "p", x, 10)
    assert count(crowd, clock, "b") == 1


def test_silent_and_outside_devices_leave_the_count(crowd: Crowd, clock: Clock) -> None:
    read(crowd, "calla", 10, 10)
    read(crowd, "sale", 10, 10)
    clock.advance(60)
    read(crowd, "sale", 10, -60)
    clock.advance(10)
    read(crowd, "sale", 10, -70)
    clock.advance(1.1)
    view = crowd.view()
    assert (view.total, view.outside) == (1, 1)
    clock.advance(ATTENDEE_TTL_SECONDS)
    view = crowd.view()
    assert view.total == 0 and view.silent >= 1


def test_device_ids_are_not_kept(crowd: Crowd) -> None:
    read(crowd, "PASE-SECRETO-1", 10, 10)
    assert "SECRETO" not in repr(crowd.tracks)
    other = Crowd(venue(), crowd.clock)
    assert other._key("PASE-SECRETO-1") != crowd._key("PASE-SECRETO-1")


def test_partial_tracking_scales_the_count(clock: Clock) -> None:
    crowd = Crowd(venue(tracked_ratio=0.25), clock)
    for i in range(10):
        read(crowd, f"p{i}", 10 + i, 10)
    assert count(crowd, clock, "a") == 40


# ---------------------------------------------------------------- aforo y alertas


def pack(crowd: Crowd, people: int, x: float = 12.5, y: float = 12.5) -> None:
    now = crowd.clock()
    crowd.ingest([{"id": f"p{i}", "t": now, "x": x, "y": y} for i in range(people)])


def test_local_crush_is_seen_even_if_the_zone_looks_empty(crowd: Crowd, clock: Clock) -> None:
    pack(crowd, 130)  # 5,2/m² en una casilla; 0,026/m² de media
    clock.advance(1.01)
    zone = crowd.view().zones[0]
    assert zone.density < 0.1 and zone.peak == pytest.approx(5.2) and zone.status == "critical"


def test_alarm_needs_to_last_and_clears(crowd: Crowd, clock: Clock) -> None:
    pack(crowd, 130)
    clock.advance(1.01)
    assert crowd.tick() == []  # una lectura no basta
    clock.advance(RAISE_SECONDS + 0.1)
    changes = crowd.tick()
    assert [(z.id, started) for z, started in changes] == [("a", True)]
    assert crowd.tick() == [] and set(crowd.alarms()) == {"a"}
    clock.advance(ATTENDEE_TTL_SECONDS)  # se dispersan
    assert [(z.id, started) for z, started in crowd.tick()] == [("a", False)]
    assert crowd.alarms() == {}


def test_impossible_density_is_flagged_but_never_hidden(crowd: Crowd, clock: Clock) -> None:
    pack(crowd, 400)  # 16/m²: ¿una caja de pases?
    clock.advance(1.01)
    zone = crowd.view().zones[0]
    assert zone.implausible and zone.status == "critical"


def test_capacity_and_forecast(clock: Clock) -> None:
    zones = venue().model_dump()["zones"]
    zones[0]["capacity"] = 200
    crowd = Crowd(venue(zones=zones), clock)
    for step in range(12):  # +10 personas cada 15 s = 40 por minuto, repartidas
        now = clock()
        crowd.ingest(
            [
                {"id": f"p{i}", "t": now, "x": 2 + i % 90, "y": 3 + (i * 7) % 45}
                for i in range(10 * (step + 1))
            ]
        )
        clock.advance(1.01)
        crowd.tick()
        clock.advance(14)
    clock.advance(0.5)
    zone = crowd.view().zones[0]
    assert zone.rate == pytest.approx(40, rel=0.1)
    assert zone.minutes_to_limit == pytest.approx((200 - 120) / 40, rel=0.2)


# ---------------------------------------------------------------- personal y despacho


@pytest.fixture
def svc(tmp_path: Path, clock: Clock) -> Iterator[Service]:
    s = Service(tmp_path / "c.sqlite", venue(), clock=clock)
    s.demo_allowed = True
    yield s
    s.close()


def staff(svc: Service, name: str, role: Role = Role.sanitario, **extra) -> int:
    cmd = c.CreateActor(command_id=cid(), name=name, roles=[role], **extra)
    return svc.execute(cmd, OPERATOR).actor_id


def test_nearest_person_goes_first(svc: Service, clock: Clock) -> None:
    far = staff(svc, "Ana", zone_id="a", device_id="PASE-1")
    near = staff(svc, "Zoe", zone_id="b")
    unknown = staff(svc, "Leo")
    made = svc.execute(
        c.CreateIncident(command_id=cid(), text="Persona herida", x=20, y=20), OPERATOR
    )
    inc = svc.snapshot().incidents[0]
    assert (inc.zone_id, inc.x, inc.y, inc.level) == ("a", 20, 20, 0)
    order = [x.actor_id for x in svc.candidates(made.incident_id)]
    assert order == [far, near, unknown]

    # El pase dice que Ana está en realidad en la otra punta: ahora llega antes Zoe.
    svc.crowd.ingest([{"id": "PASE-1", "t": clock(), "x": 195, "y": 25}])
    cands = svc.candidates(made.incident_id)
    assert [x.actor_id for x in cands] == [near, far, unknown]
    assert [x.eta_source for x in cands] == ["zone", "live", None]
    assert svc.live().people == 0  # el personal no cuenta como público

    result = svc.execute(c.OfferNearest(command_id=cid(), incident_id=made.incident_id), OPERATOR)
    assert result.offered == 1
    live = next(s for s in svc.live().staff if s.actor_id == near)
    assert live.incident_id == made.incident_id and live.eta_seconds > 0
    assert svc.snapshot().assignments[0].actor_id == near


def test_register_and_dispatch_in_one_step(svc: Service) -> None:
    one = staff(svc, "Ana", zone_id="a")
    result = svc.execute(
        c.CreateIncident(command_id=cid(), text="No respira", zone_id="a", dispatch=True), OPERATOR
    )
    # Riesgo vital: hacen falta dos sanitarios y solo hay uno libre.
    assert result.offered == 1
    assert svc.snapshot().incidents[0].uncovered == 1
    assert svc.snapshot().assignments[0].actor_id == one
    with pytest.raises(DomainError) as e:
        svc.execute(c.OfferNearest(command_id=cid(), incident_id=result.incident_id), OPERATOR)
    assert e.value.code == "nobody_free"


def test_moving_an_incident_updates_its_zone(svc: Service) -> None:
    iid = svc.execute(
        c.CreateIncident(command_id=cid(), text="Pelea", x=20, y=20), OPERATOR
    ).incident_id

    def update(**kw) -> None:
        version = svc.snapshot().incidents[0].version
        svc.execute(
            c.UpdateIncident(command_id=cid(), incident_id=iid, expected_version=version, **kw),
            OPERATOR,
        )

    update(x=150, y=20)
    assert svc.snapshot().incidents[0].zone_id == "b"
    update(zone_id="a")  # corrige la zona a mano: el punto anterior deja de valer
    assert svc.snapshot().incidents[0].x is None
    with pytest.raises(DomainError):
        update(x=10)
    with pytest.raises(DomainError):
        update(x=10, y=10, level=7)
    update(latitude=40.4 + 10 / 111_320, longitude=-3.7 + 0.0001)
    assert svc.snapshot().incidents[0].y == pytest.approx(10, abs=0.2)


def test_a_badge_belongs_to_one_person(svc: Service) -> None:
    staff(svc, "Ana", device_id="PASE-1")
    with pytest.raises(DomainError) as e:
        staff(svc, "Leo", device_id="PASE-1")
    assert e.value.code == "device_in_use"


def test_alarm_reaches_the_log_and_occupancy_is_stored(svc: Service, clock: Clock) -> None:
    revision = svc.revision
    pack(svc.crowd, 130)
    clock.advance(1.01)
    svc.maintain()
    assert svc.record_occupancy() and not svc.record_occupancy()
    assert svc.revision == revision  # guardar el aforo no hace recargar la sala
    assert [r[1:4] for r in svc.occupancy_rows()] == [("a", "A", 130)]
    clock.advance(RAISE_SECONDS + 1)
    svc.maintain()
    assert svc.snapshot().events[0].kind == "crowd.alarm"
    alert = svc.live().alerts[0]
    assert (alert.zone_id, alert.kind, alert.status) == ("a", "density", "critical")


# ---------------------------------------------------------------- demostración


def test_simulation_is_separate_from_real_data(svc: Service, clock: Clock) -> None:
    person = staff(svc, "Ana", zone_id="a")
    svc.start_simulation(200)
    for _ in range(30):
        clock.advance(1)
        svc.simulate()
    live = svc.live()
    assert live.simulated and live.people > 80
    assert next(s for s in live.staff if s.actor_id == person).source == "live"
    assert {"duplicate", "jump"} <= set(live.quality)
    clock.advance(60)
    assert not svc.record_occupancy()
    # Llega un pase de verdad: la demostración se retira sola.
    svc.crowd.ingest([{"id": "real", "t": clock(), "x": 10, "y": 10}])
    svc.simulate()
    assert svc.simulator is None and svc.live().people == 0
    svc.crowd.ingest([{"id": "real", "t": clock(), "x": 10, "y": 10}])
    with pytest.raises(DomainError) as e:
        svc.start_simulation(200)
    assert e.value.code == "real_data"


def test_demo_is_off_in_production() -> None:
    assert Settings(_env_file=None).demo_allowed
    assert not Settings(env="production", _env_file=None).demo_allowed
    assert Settings(env="production", demo=True, _env_file=None).demo_allowed


# ---------------------------------------------------------------- API


def test_ingest_api_has_its_own_token(settings: Settings) -> None:
    body = {"readings": [{"id": "p1", "x": 150, "y": 100}, {"mal": 1}]}
    director = {"Authorization": f"Bearer {DIRECTOR_TOKEN}"}
    gateway = {"Authorization": f"Bearer {INGEST_TOKEN}"}
    url = "/api/ingest/positions"
    with TestClient(create_app(settings, background=False)) as off:
        assert off.post(url, json=body, headers=gateway).status_code == 404

    enabled = settings.model_copy(update={"ingest_token": INGEST_TOKEN})
    with TestClient(create_app(enabled, background=False)) as api:
        assert api.post(url, json=body).status_code == 401
        assert api.post(url, json=body, headers=director).status_code == 401
        r = api.post(url, json=body, headers=gateway)
        assert r.json() == {"result": {"received": 2, "accepted": 1, "invalid": 1}}
        assert api.post(url, content=b"{no", headers=gateway).status_code == 422
        too_many = {"readings": [{}] * 10_001}
        assert api.post(url, json=too_many, headers=gateway).status_code == 422
        # El token de la pasarela no abre nada más.
        assert api.get("/api/live", headers=gateway).status_code == 401
        live = api.get("/api/live", headers=director).json()
        assert live["people"] == 1
        csv = api.get("/api/occupancy.csv", headers=director)
        assert csv.status_code == 200 and "zona_id" in csv.text
        assert api.post("/api/demo", json={"running": True}, headers=director).status_code == 409


def test_weak_ingest_token_is_refused() -> None:
    with pytest.raises(ValueError):
        Settings(ingest_token="corto", _env_file=None)


def test_only_director_starts_the_demo(service: Service) -> None:
    with pytest.raises(DomainError) as e:
        service.start_simulation(100)
    assert e.value.code == "demo_disabled"
    service.demo_allowed = True
    service.start_simulation(100)
    service.stop_simulation()
    assert DIRECTOR.is_director and service.simulator is None
