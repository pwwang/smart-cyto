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

import asyncio
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from src.config import WORKDIR
from src.tool_call_args import normalize_messages

# ---------------------------------------------------------------------------
# Read-repair: checkpoints' tool-call args to dicts
# ---------------------------------------------------------------------------


def _sanitize_checkpoint(checkpoint: dict | None) -> None:
    """Normalise tool-call args in a deserialized checkpoint's messages.

    A poisoned checkpoint stores ``args`` as a concatenated JSON string, which
    fails ``AIMessage`` validation when LangGraph applies the messages channel
    (``GET /threads/<id>/state`` then answers 400). Repairing it on read makes
    existing threads readable again without touching the history on disk.
    """
    if not isinstance(checkpoint, dict):
        return
    values = checkpoint.get("channel_values")
    if isinstance(values, dict) and "messages" in values:
        normalize_messages(values["messages"])


def _sanitize_checkpoint_tuple(result):
    """Sanitize a ``CheckpointTuple``'s messages (checkpoint + pending writes)."""
    if result is None:
        return None
    _sanitize_checkpoint(getattr(result, "checkpoint", None))
    for write in getattr(result, "pending_writes", None) or ():
        try:
            channel, value = write[1], write[2]
        except (IndexError, TypeError):
            continue
        if channel == "messages":
            normalize_messages(value)
    return result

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
    _sessions_dir().mkdir(parents=True, exist_ok=True)
    # ``from_conn_string`` is a classmethod, so calling it on the subclass
    # yields a _ActivityTrackingSaver (it does ``cls(conn)`` internally).
    return _activity_saver_class().from_conn_string(_db_path())


_ACTIVITY_SAVER = None


def _activity_saver_class():
    """The checkpointer class, defined lazily so the import stays local.

    Subclassing (rather than proxying) matters: LangGraph inspects the
    checkpointer's *methods* at construction time to decide which platform
    features are available (``adelete_thread``, ``adelete_for_runs``,
    ``acopy_thread``, ``aprun``). A proxy that delegates through
    ``__getattr__`` reports those as missing before it is entered, which
    silently disables thread deletion and pruning. Inheriting keeps every
    base method visible and adds only the activity bookkeeping.
    """
    global _ACTIVITY_SAVER
    if _ACTIVITY_SAVER is not None:
        return _ACTIVITY_SAVER

    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    class _ActivityTrackingSaver(AsyncSqliteSaver):
        """An AsyncSqliteSaver that moves the session's ``updated_at`` on write.

        The sidebar sorts and labels sessions by ``updated_at``, and
        ``/sessions`` orders by it. Only the auto-title middleware ever wrote
        that column, and it runs once per thread — so a session that kept
        working stayed frozen at the timestamp of its first exchange (observed
        live: a 45-minute session still showing the time of its opening turn).

        A checkpoint write is the activity signal: it happens on every step of
        every run, whoever started it.
        """

        def put(self, config, checkpoint, metadata, new_versions):
            result = super().put(config, checkpoint, metadata, new_versions)
            _touch_from_config(config)
            return result

        async def aput(self, config, checkpoint, metadata, new_versions):
            result = await super().aput(config, checkpoint, metadata, new_versions)
            # Off the event loop: the touch opens SQLite, and ``langgraph dev``
            # rejects blocking calls made from inside the loop.
            await _touch_from_config_async(config)
            return result

        def get_tuple(self, config):
            return _sanitize_checkpoint_tuple(super().get_tuple(config))

        async def aget_tuple(self, config):
            return _sanitize_checkpoint_tuple(await super().aget_tuple(config))

    _ACTIVITY_SAVER = _ActivityTrackingSaver
    return _ACTIVITY_SAVER


def _touch_from_config(config) -> None:
    """Record activity for the thread named in ``config``, never raising.

    Blocking by design (sqlite3 + ``mkdir``), so callers on an event loop must
    use ``_touch_from_config_async``. ``langgraph dev`` turns a blocking call in
    the event loop into a ``BlockingError``, which is how the first version of
    this code failed silently on every write.

    A checkpoint write must not fail because a timestamp could not be updated;
    the transcript matters more than the sort key.
    """
    try:
        thread_id = (config or {}).get("configurable", {}).get("thread_id")
    except AttributeError:
        return
    if not thread_id:
        return
    try:
        touch_session_activity(thread_id)
    except Exception:
        pass


async def _touch_from_config_async(config) -> None:
    """Await ``_touch_from_config`` on a worker thread.

    The touch opens/creates the SQLite file, so running it inline would block
    the event loop — and in ``langgraph dev`` that raises ``BlockingError``.
    """
    await asyncio.to_thread(_touch_from_config, config)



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
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    archived INTEGER NOT NULL DEFAULT 0
)
"""


def _ensure_user_id_column(conn: sqlite3.Connection) -> None:
    """Idempotently add ``user_id`` to pre-existing ``sessions`` tables."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "user_id" not in cols:
        conn.execute(
            "ALTER TABLE sessions ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'"
        )


def _ensure_archived_column(conn: sqlite3.Connection) -> None:
    """Idempotently add ``archived`` to pre-existing ``sessions`` tables."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
    if "archived" not in cols:
        conn.execute(
            "ALTER TABLE sessions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0"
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
    _ensure_archived_column(conn)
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
        "archived": bool(row[5]),
    }


def touch_session_activity(thread_id: str) -> None:
    """Move an existing session row's ``updated_at`` to now.

    Called on every checkpoint write so the session list reflects real activity
    rather than only the first exchange. Deliberately an UPDATE: creating rows
    belongs to the auto-title middleware, which owns the title column, and a row
    invented here could land with ``created_at == updated_at`` — the shape the UI
    hides as an empty session.
    """
    if not thread_id:
        return
    conn = _get_conn()
    conn.execute(
        "UPDATE sessions SET updated_at = ? WHERE thread_id = ?",
        (_utcnow(), thread_id),
    )
    conn.commit()


def get_session(thread_id: str, user_id: str | None = None) -> dict | None:
    """Return the session row (including ``archived``) or None.

    When ``user_id`` is provided, only returns the row if owned by that user.
    """
    conn = _get_conn()
    if user_id is not None:
        row = conn.execute(
            "SELECT thread_id, name, created_at, updated_at, user_id, archived "
            "FROM sessions WHERE thread_id = ? AND user_id = ?",
            (thread_id, user_id),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT thread_id, name, created_at, updated_at, user_id, archived "
            "FROM sessions WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
    return _row_to_session(row) if row is not None else None


def list_sessions(
    limit: int = 50,
    offset: int = 0,
    user_id: str = "local",
    archived: bool | None = None,
) -> list[dict]:
    """List sessions for ``user_id`` ordered by updated_at desc.

    ``archived`` filters the listing when given; ``None`` returns both active
    and archived rows. Every row carries ``archived`` as a boolean.
    """
    query = (
        "SELECT thread_id, name, created_at, updated_at, user_id, archived "
        "FROM sessions WHERE user_id = ?"
    )
    params: list[object] = [user_id]
    if archived is not None:
        query += " AND archived = ?"
        params.append(1 if archived else 0)
    query += " ORDER BY updated_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    rows = _get_conn().execute(query, params).fetchall()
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
    archived: bool | None = None,
) -> dict:
    """Insert or update a session row scoped to ``user_id``.

    ``archived=None`` leaves an existing row's flag untouched. Raises
    ``PermissionError`` if ``thread_id`` already belongs to a different user.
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
            "UPDATE sessions SET name = COALESCE(?, name), "
            "archived = COALESCE(?, archived), updated_at = ? "
            "WHERE thread_id = ? AND user_id = ?",
            (
                name,
                None if archived is None else (1 if archived else 0),
                now,
                thread_id,
                user_id,
            ),
        )
    else:
        created = _thread_created_at(conn, thread_id) or now
        conn.execute(
            "INSERT INTO sessions "
            "(thread_id, name, user_id, created_at, updated_at, archived) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                thread_id,
                name,
                user_id,
                created,
                now,
                1 if archived else 0,
            ),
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
