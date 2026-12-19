from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from resqval.api.app import create_app
from resqval.config import Settings


def build(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>sala</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    return dist


def make_client(tmp_path: Path) -> TestClient:
    settings = Settings(db_path=tmp_path / "db.sqlite", static_dir=build(tmp_path), _env_file=None)
    return TestClient(create_app(settings))


def test_serves_index_assets_and_spa_routes(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        assert "sala" in client.get("/").text
        assert "sala" in client.get("/incidentes/123").text
        assert client.get("/assets/app.js").text == "console.log('ok')"
        assert client.get("/favicon.svg").text == "<svg/>"


def test_api_routes_are_not_swallowed_by_spa(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        assert client.get("/api/version").status_code == 200
        assert client.get("/api/no-existe").status_code == 404
        assert client.get("/healthz").json()["ok"] is True


def test_cannot_escape_static_dir(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        response = client.get("/..%2Fsecret.txt")
        assert response.text != "no"
        assert "sala" in response.text
