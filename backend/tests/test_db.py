from __future__ import annotations

from pathlib import Path

from resqval.db import available_migrations, connect, migrate, schema_version


def test_migrations_apply_once_and_are_idempotent(tmp_path: Path) -> None:
    conn = connect(tmp_path / "db.sqlite")
    first = migrate(conn)
    assert first == [name for _, name, _ in available_migrations()]
    assert migrate(conn) == []
    assert schema_version(conn) == available_migrations()[-1][0]
    assert conn.execute("SELECT value FROM app_meta WHERE key='created_at'").fetchone()


def test_state_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    conn = connect(path)
    migrate(conn)
    conn.execute("INSERT INTO app_meta (key, value) VALUES ('festival', 'demo')")
    conn.close()

    reopened = connect(path)
    assert migrate(reopened) == []
    row = reopened.execute("SELECT value FROM app_meta WHERE key='festival'").fetchone()
    assert row["value"] == "demo"


def test_database_uses_wal(tmp_path: Path) -> None:
    conn = connect(tmp_path / "db.sqlite")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
