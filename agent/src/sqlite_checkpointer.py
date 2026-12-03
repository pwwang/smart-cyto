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

Imports WORKDIR from src.config — safe because langgraph.json loads the
parent ``.env`` (``"env": "../.env"``) before any graph import, so
SC_LLM_MODEL is present whenever this module is imported.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from src.config import WORKDIR

# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def _sessions_dir() -> Path:
    return Path(WORKDIR) / "sessions"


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
    user_id TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""


def _ensure_user_id_column(conn: sqlite3.Connection) -> None:
    """Idempotently add ``user_id`` to pre-existing ``sessions`` tables."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "user_id" not in cols:
        conn.execute(
            "ALTER TABLE sessions ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'"
        )


def _get_conn() -> sqlite3.Connection:
    """Get a thread-local SQLite connection (auto-created on first use)."""
    path = _db_path()
    conn = getattr(_conn_local, "conn", None)
    cached_path = getattr(_conn_local, "path", None)
    if conn is not None and cached_path == path:
        return conn
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(_SCHEMA_SQL)
    _ensure_user_id_column(conn)
    conn.commit()
    _conn_local.path = path
    _conn_local.conn = conn
    return conn


def _row_to_session(row: tuple) -> dict:
    return {
        "thread_id": row[0],
        "name": row[1],
        "created_at": row[2],
        "updated_at": row[3],
        "user_id": row[4],
    }


def get_session(thread_id: str, user_id: str | None = None) -> dict | None:
    """Return {thread_id, name, created_at, updated_at, user_id} or None.

    When ``user_id`` is provided, only returns the row if owned by that user.
    """
    conn = _get_conn()
    if user_id is not None:
        row = conn.execute(
            "SELECT thread_id, name, created_at, updated_at, user_id "
            "FROM sessions WHERE thread_id = ? AND user_id = ?",
            (thread_id, user_id),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT thread_id, name, created_at, updated_at, user_id "
            "FROM sessions WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    return _row_to_session(row) if row is not None else None


def list_sessions(
    limit: int = 50,
    offset: int = 0,
    user_id: str = "local",
) -> list[dict]:
    """List sessions for ``user_id`` ordered by updated_at desc."""
    rows = (
        _get_conn()
        .execute(
            "SELECT thread_id, name, created_at, updated_at, user_id "
            "FROM sessions WHERE user_id = ? ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            (user_id, limit, offset),
        )
        .fetchall()
    )
    return [_row_to_session(r) for r in rows]


def _utcnow() -> str:
    """Return an ISO 8601 UTC timestamp string (e.g. 2026-06-10T07:30:00.123456+00:00)."""
    return datetime.now(timezone.utc).isoformat()


def _thread_created_at(conn: sqlite3.Connection, thread_id: str) -> str | None:
    """Return the thread's real creation time (earliest checkpoint `ts`), if any.

    Threads created via the LangGraph SDK (e.g. API-driven runs) never hit the
    sessions API, so their sessions row is inserted lazily by the auto-title
    middleware — with created_at == updated_at == now. The frontend treats
    created_at == updated_at as "empty, never-used thread" and hides it.
    Backfill from the earliest checkpoint instead so real threads stay visible.
    """
    try:
        row = conn.execute(
            "SELECT checkpoint FROM checkpoints WHERE thread_id = ? ORDER BY rowid ASC LIMIT 1",
            (thread_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None or not row[0]:
        return None
    try:
        import ormsgpack
        return str(ormsgpack.unpackb(row[0]).get("ts") or "")
    except Exception:
        return None


def upsert_session(
    thread_id: str,
    name: str | None = None,
    user_id: str = "local",
) -> dict:
    """Insert or update a session row scoped to ``user_id``.

    Raises ``PermissionError`` if ``thread_id`` already belongs to a different user.
    """
    now = _utcnow()
    conn = _get_conn()
    existing = conn.execute(
        "SELECT thread_id, name, created_at, user_id FROM sessions WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    if existing:
        if existing[3] != user_id:
            raise PermissionError("Session belongs to another user")
        conn.execute(
            "UPDATE sessions SET name = COALESCE(?, name), updated_at = ? "
            "WHERE thread_id = ? AND user_id = ?",
            (name, now, thread_id, user_id),
        )
    else:
        created = _thread_created_at(conn, thread_id) or now
        conn.execute(
            "INSERT INTO sessions (thread_id, name, user_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (thread_id, name, user_id, created, now),
        )
    conn.commit()
    return get_session(thread_id, user_id=user_id)  # type: ignore[return-value]


def delete_session(thread_id: str, user_id: str | None = None) -> bool:
    """Delete a session row (optionally scoped to ``user_id``). Returns True if deleted."""
    conn = _get_conn()
    if user_id is not None:
        cur = conn.execute(
            "DELETE FROM sessions WHERE thread_id = ? AND user_id = ?",
            (thread_id, user_id),
        )
    else:
        cur = conn.execute("DELETE FROM sessions WHERE thread_id = ?", (thread_id,))
    conn.commit()
    return cur.rowcount > 0
