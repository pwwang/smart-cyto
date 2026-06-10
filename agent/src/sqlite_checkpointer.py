"""AsyncSqliteSaver factory + session metadata storage for dev persistence.

The LangGraph Platform server uses the checkpointer to persist agent state
(graph checkpoints). However, thread metadata (session list, names, timestamps)
is stored in the platform's in-memory store, which can lose data on restart.

This module adds a ``sessions`` table to the same SQLite database so that
session metadata is persisted alongside checkpoints. The session_server.py
FastAPI app provides HTTP endpoints that the Next.js sessions API calls
instead of the unreliable platform /threads endpoints.

Used by langgraph.json:
- checkpointer config → create_checkpointer()
- http.app config → session_server.py:app

IMPORTANT: This module must NOT import from src.config because config.py
requires SC_LLM_MODEL env var at import time, which may not be set when
langgraph dev first loads the checkpointer factory.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def _sessions_dir() -> Path:
    workdir = os.environ.get("WORKING_DIRECTORY", "~/.smart-cyto")
    return Path(workdir).expanduser() / "sessions"


def _db_path() -> str:
    return str(_sessions_dir() / "checkpoints.db")


# ---------------------------------------------------------------------------
# Checkpointer factory (for langgraph.json checkpointer config)
# ---------------------------------------------------------------------------


def create_checkpointer():
    """Factory returning an AsyncSqliteSaver async context manager.

    _yield_checkpointer() calls the factory, sees the returned object has
    __aenter__, and enters the async context manager. The aiosqlite
    connection stays alive for the server lifetime.

    Must be sync (not async def) because _yield_checkpointer's coroutine
    branch requires the result to be a BaseCheckpointSaver instance and
    doesn't handle async context managers.
    """
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    _sessions_dir().mkdir(parents=True, exist_ok=True)
    return AsyncSqliteSaver.from_conn_string(_db_path())


# ---------------------------------------------------------------------------
# Session metadata table (thread_id → name, timestamps)
# ---------------------------------------------------------------------------

_conn_local = threading.local()
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    thread_id TEXT PRIMARY KEY,
    name TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""


def _get_conn() -> sqlite3.Connection:
    """Get a thread-local SQLite connection (auto-created on first use)."""
    conn = getattr(_conn_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(_db_path())
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(_SCHEMA_SQL)
        conn.commit()
        _conn_local.conn = conn
    return conn


def get_session(thread_id: str) -> dict | None:
    """Return {thread_id, name, created_at, updated_at} or None."""
    row = (
        _get_conn()
        .execute("SELECT thread_id, name, created_at, updated_at FROM sessions WHERE thread_id = ?", (thread_id,))
        .fetchone()
    )
    if row is None:
        return None
    return {
        "thread_id": row[0],
        "name": row[1],
        "created_at": row[2],
        "updated_at": row[3],
    }


def list_sessions(limit: int = 50, offset: int = 0) -> list[dict]:
    """List sessions ordered by updated_at desc."""
    rows = (
        _get_conn()
        .execute(
            "SELECT thread_id, name, created_at, updated_at FROM sessions ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        .fetchall()
    )
    return [
        {
            "thread_id": r[0],
            "name": r[1],
            "created_at": r[2],
            "updated_at": r[3],
        }
        for r in rows
    ]


def _utcnow() -> str:
    """Return an ISO 8601 UTC timestamp string (e.g. 2026-06-10T07:30:00.123456+00:00)."""
    return datetime.now(timezone.utc).isoformat()


def upsert_session(thread_id: str, name: str | None = None) -> dict:
    """Insert or update a session row. Returns the session dict."""
    now = _utcnow()
    conn = _get_conn()
    existing = conn.execute(
        "SELECT thread_id, name, created_at FROM sessions WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE sessions SET name = COALESCE(?, name), updated_at = ? WHERE thread_id = ?",
            (name, now, thread_id),
        )
    else:
        conn.execute(
            "INSERT INTO sessions (thread_id, name, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (thread_id, name, now, now),
        )
    conn.commit()
    return get_session(thread_id)  # type: ignore[return-value]


def delete_session(thread_id: str) -> bool:
    """Delete a session row. Returns True if it existed."""
    conn = _get_conn()
    cur = conn.execute("DELETE FROM sessions WHERE thread_id = ?", (thread_id,))
    conn.commit()
    return cur.rowcount > 0
