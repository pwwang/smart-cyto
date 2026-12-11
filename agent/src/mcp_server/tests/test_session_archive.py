"""Tests for the server-side ``archived`` flag on sessions.

Archiving is persisted, not a client-side filter: the sidebar's archived
section is built from ``GET /sessions?archived=1`` and the flag has to survive
a restart. These tests pin the store migration, the upsert semantics (``None``
leaves the current value alone), list filtering, and the PATCH round trip.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from src import session_server
from src import sqlite_checkpointer as cp


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Point the module's connection at a temp database."""
    path = tmp_path / "checkpoints.db"
    monkeypatch.setattr(cp, "_db_path", lambda: str(path))
    monkeypatch.setattr(cp, "_conn_local", threading.local())
    return path


@pytest.fixture
def client():
    return TestClient(session_server.app)


def _legacy_schema(path) -> None:
    """A ``sessions`` table as it looked before the archived column."""
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE sessions (thread_id TEXT PRIMARY KEY, name TEXT, "
        "user_id TEXT NOT NULL DEFAULT 'local', created_at TEXT, updated_at TEXT)"
    )
    conn.execute(
        "INSERT INTO sessions (thread_id, name, user_id, created_at, updated_at) "
        "VALUES ('t-old', 'Old title', 'local', '2026-01-01', '2026-01-01')"
    )
    conn.commit()
    conn.close()


# -- migration ---------------------------------------------------------------


def test_migration_adds_archived_to_a_pre_existing_table(db_path):
    _legacy_schema(db_path)

    # Any store call opens the DB and runs the idempotent migration.
    row = cp.get_session("t-old")

    assert row is not None
    assert row["archived"] is False
    conn = sqlite3.connect(db_path)
    try:
        cols = {
            r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
    finally:
        conn.close()
    assert "archived" in cols


# -- upsert semantics --------------------------------------------------------


def test_upsert_keeps_archived_when_not_given(db_path):
    cp.upsert_session("t1", name="First")
    cp.upsert_session("t1", archived=True)

    # A later metadata write must not silently unarchive the row.
    row = cp.upsert_session("t1", name="Renamed")

    assert row["name"] == "Renamed"
    assert row["archived"] is True


def test_upsert_sets_archived_when_given(db_path):
    cp.upsert_session("t1")
    assert cp.upsert_session("t1", archived=True)["archived"] is True
    assert cp.upsert_session("t1", archived=False)["archived"] is False


# -- listing -----------------------------------------------------------------


def test_list_filters_by_archived_and_always_reports_the_flag(db_path):
    cp.upsert_session("t-live")
    cp.upsert_session("t-archived", archived=True)

    all_rows = {r["thread_id"]: r["archived"] for r in cp.list_sessions()}
    assert all_rows == {"t-live": False, "t-archived": True}
    assert [r["thread_id"] for r in cp.list_sessions(archived=False)] == ["t-live"]
    assert [r["thread_id"] for r in cp.list_sessions(archived=True)] == [
        "t-archived"
    ]
    assert all(isinstance(r["archived"], bool) for r in cp.list_sessions())


# -- HTTP handlers -----------------------------------------------------------


def test_patch_round_trips_archived(client, db_path):
    cp.upsert_session("t1", name="Mine")

    res = client.patch("/sessions/t1", json={"archived": True})

    assert res.status_code == 200
    assert res.json()["archived"] is True
    assert client.get("/sessions").json()[0]["archived"] is True


def test_list_endpoint_filters_by_archived_query(client, db_path):
    cp.upsert_session("t-live")
    cp.upsert_session("t-archived", archived=True)

    def ids(query: str) -> list[str]:
        return [r["thread_id"] for r in client.get(query).json()]

    assert ids("/sessions?archived=1") == ["t-archived"]
    assert ids("/sessions?archived=0") == ["t-live"]
    assert set(ids("/sessions")) == {"t-live", "t-archived"}
