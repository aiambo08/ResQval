from __future__ import annotations

import pytest

from resqval.config import Settings


def test_port_reads_railway_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORT", "4321")
    assert Settings(_env_file=None).port == 4321


def test_prefixed_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESQVAL_DB_PATH", "/data/x.sqlite")
    monkeypatch.setenv("RESQVAL_ENV", "production")
    settings = Settings(_env_file=None)
    assert str(settings.db_path).replace("\\", "/") == "/data/x.sqlite"
    assert settings.env == "production"


def test_empty_paths_mean_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESQVAL_FESTIVAL_PATH", "")
    monkeypatch.setenv("RESQVAL_STATIC_DIR", "  ")
    settings = Settings(_env_file=None)
    assert settings.festival_path is None and settings.static_dir is None


def test_railway_domain_becomes_public_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "resqval-production.up.railway.app")
    assert Settings(_env_file=None).public_url == "https://resqval-production.up.railway.app"
    monkeypatch.setenv("RESQVAL_PUBLIC_URL", "https://sala.ejemplo.org")
    assert Settings(_env_file=None).public_url == "https://sala.ejemplo.org"


def test_railway_without_volume_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAILWAY_SERVICE_ID", "svc-123")
    monkeypatch.setenv("RESQVAL_DB_PATH", "/data/resqval.sqlite")
    with pytest.raises(ValueError, match="no tiene volumen"):
        Settings(_env_file=None)
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", "/otra")
    with pytest.raises(ValueError, match="no está dentro del volumen"):
        Settings(_env_file=None)
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", "/data")
    assert Settings(_env_file=None).backup_dir.as_posix().endswith("/data/backups")
