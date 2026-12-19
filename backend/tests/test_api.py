from __future__ import annotations

import pytest
from conftest import DIRECTOR_TOKEN, OPERATOR_TOKEN, cid
from fastapi.testclient import TestClient

from resqval.api.app import create_app
from resqval.auth import COOKIE_NAME, parse_operators
from resqval.config import Settings


def test_api_requires_session(client: TestClient) -> None:
    for path in ("/api/state", "/api/session", "/api/stream"):
        response = client.get(path)
        assert response.status_code == 401
        assert response.json()["error"] == "unauthenticated"


def test_login_sets_httponly_cookie_and_logout_revokes(client: TestClient) -> None:
    assert client.post("/api/session", json={"token": "incorrecto-123"}).status_code == 401
    response = client.post("/api/session", json={"token": OPERATOR_TOKEN})
    assert response.status_code == 200
    assert response.json() == {"operator_id": "luis", "name": "Luis", "role": "operador"}
    cookie = response.headers["set-cookie"]
    assert COOKIE_NAME in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    old = client.cookies.get(COOKIE_NAME)
    assert client.get("/api/state").status_code == 200

    assert client.delete("/api/session").status_code == 204
    client.cookies.set(COOKIE_NAME, old)  # una cookie copiada deja de valer
    assert client.get("/api/state").status_code == 401


def test_bearer_token_for_scripts(client: TestClient) -> None:
    headers = {"Authorization": f"Bearer {DIRECTOR_TOKEN}"}
    assert client.get("/api/session", headers=headers).json()["role"] == "director"


def test_cross_origin_writes_are_rejected(director_client: TestClient) -> None:
    body = {"type": "create_incident", "command_id": cid(), "text": "Pelea"}
    bad = director_client.post(
        "/api/commands", json=body, headers={"Origin": "https://malo.example"}
    )
    assert bad.status_code == 403 and bad.json()["error"] == "bad_origin"
    ok = director_client.post("/api/commands", json=body, headers={"Origin": "http://sala.test"})
    assert ok.status_code == 200


def test_command_flow_over_http(director_client: TestClient) -> None:
    c = director_client
    r = c.post(
        "/api/commands",
        json={
            "type": "create_incident",
            "command_id": cid(),
            "text": "Persona inconsciente en la carpa",
        },
    )
    assert r.status_code == 200, r.text
    iid = r.json()["incident_id"]
    r = c.post(
        "/api/commands",
        json={
            "type": "create_actor",
            "command_id": cid(),
            "name": "Marta",
            "roles": ["sanitario"],
            "zone_id": "escenario_2",
        },
    )
    aid = r.json()["actor_id"]

    cands = c.get(f"/api/incidents/{iid}/candidates").json()
    assert cands[0]["actor_id"] == aid and cands[0]["same_zone"] is True

    r = c.post(
        "/api/commands",
        json={
            "type": "offer",
            "command_id": cid(),
            "incident_id": iid,
            "actor_id": aid,
            "role": "sanitario",
        },
    )
    asg = r.json()["assignment_id"]
    state = c.get("/api/state").json()
    assert state["incidents"][0]["zone_id"] == "escenario_2"
    assert state["assignments"][0]["status"] == "offered"
    assert state["revision"] == r.json()["revision"]

    stale = c.post(
        "/api/commands",
        json={
            "type": "update_assignment",
            "command_id": cid(),
            "assignment_id": asg,
            "expected_version": 99,
            "action": "accept",
        },
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "version_conflict"


def test_validation_errors_are_readable(director_client: TestClient) -> None:
    r = director_client.post("/api/commands", json={"type": "create_incident", "command_id": cid()})
    assert r.status_code == 422
    assert r.json()["error"] == "invalid_request" and "text" in r.json()["message"]
    r = director_client.post("/api/commands", json={"type": "nope", "command_id": cid()})
    assert r.status_code == 422


def test_unknown_api_route_is_json_404(director_client: TestClient) -> None:
    r = director_client.get("/api/no-existe")
    assert r.status_code == 404 and r.json()["error"] == "not_found"


def test_operators_configuration() -> None:
    ops = parse_operators(Settings(operators="Ana Pérez:director:aaaaaaaaaaaaaa", _env_file=None))
    assert ops[0].id == "ana-p-rez" or ops[0].name == "Ana Pérez"
    with pytest.raises(ValueError):
        parse_operators(Settings(operators="Ana:jefa:aaaaaaaaaaaaaa", _env_file=None))
    with pytest.raises(ValueError):
        parse_operators(Settings(operators="Ana:director:corto", _env_file=None))
    with pytest.raises(ValueError):
        parse_operators(Settings(env="production", _env_file=None))
    dev = parse_operators(Settings(_env_file=None))
    assert len(dev) == 1 and len(dev[0].token) >= 12


def test_openapi_exposes_command_union(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "CreateIncident" in schema["components"]["schemas"]
    assert "StateOut" in schema["components"]["schemas"]


def test_production_hides_docs(tmp_path) -> None:
    settings = Settings(
        db_path=tmp_path / "p.sqlite", env="production", operator_token="x" * 20, _env_file=None
    )
    with TestClient(create_app(settings, maintenance=False)) as c:
        assert c.get("/docs").status_code == 404


def test_triage_preview_creates_nothing(director_client: TestClient) -> None:
    r = director_client.post("/api/triage", json={"text": "Humo en los food trucks"})
    assert r.status_code == 200
    body = r.json()
    assert body["category"] == "incendio" and body["zone_id"] == "restauracion"
    assert director_client.get("/api/state").json()["incidents"] == []
