from __future__ import annotations

import itertools
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from resqval.api.app import create_app
from resqval.auth import Operator
from resqval.config import Settings
from resqval.domain import OperatorRole
from resqval.festival import load_festival
from resqval.service import Service

DIRECTOR_TOKEN = "token-director-123"
OPERATOR_TOKEN = "token-operador-123"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "test.sqlite",
        operators=f"Ana:director:{DIRECTOR_TOKEN};Luis:operador:{OPERATOR_TOKEN}",
        _env_file=None,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings, maintenance=False), base_url="http://sala.test") as c:
        yield c


@pytest.fixture
def director_client(client: TestClient) -> TestClient:
    assert client.post("/api/session", json={"token": DIRECTOR_TOKEN}).status_code == 200
    return client


class Clock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(tmp_path: Path, clock: Clock) -> Iterator[Service]:
    svc = Service(tmp_path / "svc.sqlite", load_festival(), clock=clock)
    yield svc
    svc.close()


DIRECTOR = Operator("ana", "Ana", OperatorRole.director, DIRECTOR_TOKEN)
OPERATOR = Operator("luis", "Luis", OperatorRole.operador, OPERATOR_TOKEN)

_ids = itertools.count(1)


def cid() -> str:
    return f"cmd-{next(_ids):06d}"
