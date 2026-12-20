"""Fase 3: copias de seguridad, rotación y restauración en caliente."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from conftest import DIRECTOR, DIRECTOR_TOKEN, OPERATOR, OPERATOR_TOKEN, Clock, cid
from fastapi.testclient import TestClient

from resqval import backup as bk
from resqval import commands as c
from resqval.channels import Message
from resqval.db import _statements, available_migrations, connect
from resqval.domain import DomainError
from resqval.festival import load_festival
from resqval.service import Service


def incident(svc: Service, text: str) -> int:
    return svc.execute(c.CreateIncident(command_id=cid(), text=text), OPERATOR).incident_id


def texts(svc: Service) -> list[str]:
    return [i.text for i in svc.snapshot().incidents]


def test_backup_is_consistent_and_self_contained(service: Service) -> None:
    incident(service, "Pelea en la barra")
    made = service.create_backup()
    assert made.reason == "manual" and made.size > 0
    assert not Path(str(made.path) + "-wal").exists()
    summary = bk.inspect(made.path, max_schema=service.max_schema)
    assert summary.incidents == 1 and summary.schema == service.max_schema


def test_periodic_backup_only_when_something_changed(service: Service, clock: Clock) -> None:
    assert service.backup_if_due(3600) is None  # nada que copiar: base recién creada
    incident(service, "Mareo")
    assert service.backup_if_due(3600) is not None
    clock.advance(600)
    incident(service, "Otro")
    assert service.backup_if_due(3600) is None  # aún no toca
    clock.advance(3600)
    assert service.backup_if_due(3600) is not None
    clock.advance(3600)
    assert service.backup_if_due(3600) is None  # sin cambios desde la última
    assert service.backup_if_due(0) is None  # 0 = desactivadas


def test_restore_replaces_state_keeps_sessions_and_can_be_undone(
    service: Service, clock: Clock
) -> None:
    incident(service, "Antes de la copia")
    backup = service.create_backup()
    clock.advance(60)
    incident(service, "Después de la copia")
    service.create_session(DIRECTOR, "sesion-de-ana", 12)
    with service.unit() as u:
        u.send(123, Message("pendiente"))
    revision = service.revision

    previous, summary = service.restore_backup(backup.name, DIRECTOR)
    assert summary.incidents == 1
    assert texts(service) == ["Antes de la copia"]
    assert service.revision > revision
    assert service.session_operator_id("sesion-de-ana") == "ana"
    pending = service.conn.execute("SELECT COUNT(*) FROM deliveries WHERE status = 'pending'")
    assert pending.fetchone()[0] == 0
    assert any(e.kind == "system.restored" for e in service.snapshot().events)
    # Sigue funcionando con normalidad tras restaurar.
    incident(service, "Nuevo tras restaurar")

    # Deshacer: la copia del estado anterior tiene lo que había justo antes.
    service.restore_backup(previous, DIRECTOR)
    assert sorted(texts(service)) == ["Antes de la copia", "Después de la copia"]


def test_restore_is_refused_when_it_should_be(service: Service, tmp_path: Path) -> None:
    incident(service, "x")
    backup = service.create_backup()
    with pytest.raises(DomainError) as e:
        service.restore_backup(backup.name, OPERATOR)
    assert e.value.code == "director_required"
    for name in ("../svc.sqlite", "resqval-20261220T000000Z-auto.sqlite", "cualquiera"):
        with pytest.raises(DomainError) as e:
            service.restore_backup(name, DIRECTOR)
        assert e.value.code == "not_found"

    garbage = tmp_path / "basura.sqlite"
    garbage.write_bytes(b"esto no es una base de datos" * 100)
    with pytest.raises(DomainError) as e:
        service.import_backup(garbage)
    assert e.value.code == "invalid_backup"

    foreign = tmp_path / "otra.sqlite"
    sqlite3.connect(foreign).execute("CREATE TABLE t (x)").connection.commit()
    with pytest.raises(DomainError, match="no es una copia de ResQval"):
        service.import_backup(foreign)

    newer = tmp_path / "nueva.sqlite"
    conn = sqlite3.connect(newer)
    sqlite3.connect(backup.path).backup(conn)
    conn.execute("INSERT INTO schema_migrations (version, name) VALUES (999, 'futuro')")
    conn.commit()
    conn.close()
    with pytest.raises(DomainError, match="más nueva"):
        service.import_backup(newer)
    assert texts(service) == ["x"]  # nada cambió


def test_upload_then_restore(service: Service, tmp_path: Path) -> None:
    incident(service, "Copia externa")
    external = tmp_path / "descargada.sqlite"
    external.write_bytes(service.create_backup().path.read_bytes())
    incident(service, "Posterior")
    uploaded = service.import_backup(external)
    assert uploaded.reason == "subida" and not external.exists()
    service.restore_backup(uploaded.name, DIRECTOR)
    assert texts(service) == ["Copia externa"]


def test_backup_before_migrating(tmp_path: Path) -> None:
    db = tmp_path / "vieja.sqlite"
    conn = connect(db)
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL,"
        " applied_at TEXT NOT NULL DEFAULT '')"
    )
    for version, name, sql in available_migrations()[:-1]:  # base de la versión anterior
        for statement in _statements(sql):
            conn.execute(statement)
        conn.execute("INSERT INTO schema_migrations (version, name) VALUES (?, ?)", (version, name))
    conn.close()

    svc = Service(db, load_festival())
    try:
        backups = svc.list_backups()
        assert [b.reason for b in backups] == ["antes-de-migrar"]
        assert svc.ping() == svc.max_schema
    finally:
        svc.close()
    # Si no hay nada que migrar, no se copia.
    Service(db, load_festival()).close()
    assert len(bk.list_backups(tmp_path / "backups")) == 1


def test_prune_keeps_recent_daily_and_manual(tmp_path: Path) -> None:
    now = 1_800_000_000.0
    for hours in range(0, 24 * 40, 1):  # una automática por hora durante 40 días
        (tmp_path / bk.backup_name(now - hours * 3600, "auto")).write_bytes(b"x")
    for days in (1, 45, 50):
        (tmp_path / bk.backup_name(now - days * 86400, "manual")).write_bytes(b"x")
    bk.prune(tmp_path, now)
    kept = bk.list_backups(tmp_path)
    autos = [b for b in kept if b.reason == "auto"]
    assert len([b for b in autos if now - b.created_at < 48 * 3600]) == 48
    assert max(now - b.created_at for b in autos) <= 30 * 86400
    assert len(autos) <= 48 + 31
    assert len([b for b in kept if b.reason == "manual"]) == 3  # ≤ 10: se guardan todas


def test_backup_names_round_trip() -> None:
    name = bk.backup_name(1_800_000_000, "antes-de-restaurar", 2)
    assert bk.parse_name(name) == (1_800_000_000.0, "antes-de-restaurar")
    assert bk.parse_name("resqval-x-auto.sqlite") is None


# ---------------------------------------------------------------- API


def test_backup_api_is_for_directors_only(client: TestClient) -> None:
    client.post("/api/session", json={"token": OPERATOR_TOKEN})
    assert client.get("/api/backups").status_code == 403
    assert client.post("/api/backups").status_code == 403


def test_backup_api_create_download_upload_restore(director_client: TestClient) -> None:
    body = {"type": "create_incident", "command_id": cid(), "text": "Aviso de la copia"}
    assert director_client.post("/api/commands", json=body).status_code == 200
    made = director_client.post("/api/backups").json()
    assert made["reason_label"] == "Manual"
    listed = director_client.get("/api/backups").json()
    assert [b["name"] for b in listed] == [made["name"]]

    download = director_client.get(f"/api/backups/{made['name']}")
    assert download.status_code == 200 and download.content.startswith(b"SQLite format 3")
    assert director_client.get("/api/backups/..%2Fsecreto").status_code == 404

    body = {"type": "create_incident", "command_id": cid(), "text": "Posterior"}
    director_client.post("/api/commands", json=body)
    uploaded = director_client.post(
        "/api/backups/upload",
        content=download.content,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert uploaded.status_code == 200 and uploaded.json()["reason"] == "subida"
    bad = director_client.post(
        "/api/backups/upload", content=b"no", headers={"Content-Type": "application/octet-stream"}
    )
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_backup"

    restored = director_client.post(f"/api/backups/{uploaded.json()['name']}/restore")
    assert restored.status_code == 200
    assert restored.json()["incidents"] == 1
    assert restored.json()["previous_state_backup"].endswith("-antes-de-restaurar.sqlite")
    # La sesión de dirección sobrevive a la restauración.
    state = director_client.get("/api/state")
    assert state.status_code == 200
    assert [i["text"] for i in state.json()["incidents"]] == ["Aviso de la copia"]


def test_bearer_scripts_can_create_backups(client: TestClient) -> None:
    headers = {"Authorization": f"Bearer {DIRECTOR_TOKEN}"}
    assert client.post("/api/backups", headers=headers).status_code == 200


def test_restore_on_start_rescues_a_broken_database(tmp_path: Path) -> None:
    from resqval.api.app import create_app
    from resqval.config import Settings

    db = tmp_path / "resqval.sqlite"
    svc = Service(db, load_festival())
    incident(svc, "Aviso bueno")
    good = svc.create_backup()
    with svc.unit() as u:
        u.send(77, Message("pendiente en la copia"))
    svc.create_backup()  # copia posterior con un mensaje pendiente: no debe enviarse nunca
    latest = svc.list_backups()[0]
    svc.close()
    db.write_bytes(b"\x00" * 4096)  # base destrozada: el servidor no arrancaría
    for suffix in ("-wal", "-shm"):
        Path(f"{db}{suffix}").unlink(missing_ok=True)

    def start(name: str) -> TestClient:
        settings = Settings(
            db_path=db,
            restore_from=name,
            operators=f"Ana:director:{DIRECTOR_TOKEN}",
            _env_file=None,
        )
        return TestClient(create_app(settings, background=False))

    with start(latest.name) as client:
        client.post("/api/session", json={"token": DIRECTOR_TOKEN})
        assert [i["text"] for i in client.get("/api/state").json()["incidents"]] == ["Aviso bueno"]
        body = {"type": "create_incident", "command_id": cid(), "text": "Tras restaurar"}
        assert client.post("/api/commands", json=body).status_code == 200
    rescued = [p for p in (tmp_path / "backups").iterdir() if p.name.startswith("rescate-")]
    assert len(rescued) == 1 and (rescued[0] / "resqval.sqlite").read_bytes() == b"\x00" * 4096
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM deliveries WHERE status='pending'").fetchone()[0] == 0
    conn.close()

    # Reinicio con la variable aún puesta: no se repite (no se pierde lo hecho después).
    with start(latest.name) as client:
        client.post("/api/session", json={"token": DIRECTOR_TOKEN})
        texts_now = [i["text"] for i in client.get("/api/state").json()["incidents"]]
        assert sorted(texts_now) == ["Aviso bueno", "Tras restaurar"]

    # Arranque normal: se olvida la marca; «ultima» restaura la copia válida más reciente
    # (la de la base dañada no cuenta: no está entre las copias).
    with start(""):
        pass
    assert not (tmp_path / "backups" / bk.RESTORED_MARKER).exists()
    (tmp_path / "backups" / "resqval-20990101T000000Z-auto.sqlite").write_bytes(b"roto")
    with start("ultima") as client:
        client.post("/api/session", json={"token": DIRECTOR_TOKEN})
        assert [i["text"] for i in client.get("/api/state").json()["incidents"]] == ["Aviso bueno"]

    # Un nombre que no existe impide arrancar con un mensaje claro.
    with pytest.raises(RuntimeError, match="RESQVAL_RESTORE_FROM=nada"), start("nada"):
        pass
    assert good.name  # la copia anterior sigue disponible
