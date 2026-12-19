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
