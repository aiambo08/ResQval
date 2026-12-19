from __future__ import annotations

from fastapi.testclient import TestClient

from resqval import __version__


def test_healthz_reports_database_and_schema(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["database"] == "ok"
    assert body["schema"] >= 1


def test_healthz_returns_503_when_database_is_closed(client: TestClient) -> None:
    client.app.state.service.conn.close()
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"ok": False, "database": "unavailable"}


def test_version(client: TestClient) -> None:
    assert client.get("/api/version").json()["version"] == __version__


def test_without_frontend_build_root_is_404(client: TestClient) -> None:
    assert client.get("/").status_code == 404
