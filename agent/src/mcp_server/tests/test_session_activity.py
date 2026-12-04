"""A session's ``updated_at`` must reflect its latest activity.

The sidebar sorts and labels sessions by ``updated_at``, and the list endpoint
orders by it. Only the auto-title middleware ever wrote that column, and it runs
once per thread — so a session that kept working for another 45 minutes still
displayed the timestamp from its first exchange. Observed live: a session
running four analysis rounds showed "47m ago" while it was still streaming.

The rule these tests pin: **writing a checkpoint is activity, and activity moves
``updated_at``** — for a row that already exists. A row that does not exist yet
is the auto-title middleware's job (it owns the name), so the checkpointer must
not invent one and race it.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone

import pytest


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Point the module's connection at a temp database."""
    from src import sqlite_checkpointer as cp

    path = tmp_path / "checkpoints.db"
    monkeypatch.setattr(cp, "_db_path", lambda: str(path))
    monkeypatch.setattr(cp, "_conn_local", __import__("threading").local())
    return path


def _seed(path, thread_id: str, user_id: str = "local") -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions (thread_id TEXT PRIMARY KEY, name TEXT, "
        "user_id TEXT NOT NULL DEFAULT 'local', created_at TEXT, updated_at TEXT)"
    )
    conn.execute(
        "INSERT INTO sessions (thread_id, name, user_id, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (thread_id, "Existing title", user_id, "2026-01-01T00:00:00+00:00",
         "2026-01-01T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()


def _updated_at(path, thread_id: str) -> str:
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT updated_at FROM sessions WHERE thread_id = ?", (thread_id,)
        ).fetchone()
    finally:
        conn.close()
    return row[0]


def test_a_checkpoint_write_moves_updated_at(db_path):
    """The regression: activity must be visible to the session list."""
    from src import sqlite_checkpointer as cp

    thread_id = "t-activity"
    _seed(db_path, thread_id)
    before = _updated_at(db_path, thread_id)

    cp.touch_session_activity(thread_id)

    after = _updated_at(db_path, thread_id)
    assert after != before
    # And it is a real timestamp, later than the seeded one.
    assert datetime.fromisoformat(after) > datetime.fromisoformat(before)


def test_the_title_is_not_lost_by_an_activity_touch(db_path):
    """An activity write must never blank the name the middleware set."""
    from src import sqlite_checkpointer as cp

    thread_id = "t-title"
    _seed(db_path, thread_id)

    cp.touch_session_activity(thread_id)

    conn = sqlite3.connect(db_path)
    try:
        name = conn.execute(
            "SELECT name FROM sessions WHERE thread_id = ?", (thread_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert name == "Existing title"


def test_a_touch_never_creates_a_row(db_path):
    """Session creation belongs to the middleware, which owns the title.

    A row invented here would race the middleware and could record
    ``created_at == updated_at``, which the UI reads as an empty session.
    """
    from src import sqlite_checkpointer as cp

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions (thread_id TEXT PRIMARY KEY, name TEXT, "
        "user_id TEXT NOT NULL DEFAULT 'local', created_at TEXT, updated_at TEXT)"
    )
    conn.commit()
    conn.close()

    cp.touch_session_activity("t-never-seen")

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT thread_id FROM sessions WHERE thread_id = ?", ("t-never-seen",)
        ).fetchone()
    finally:
        conn.close()
    assert row is None


def test_a_touch_of_an_unknown_thread_is_harmless(db_path):
    """No row, no database yet — must not raise on the write path."""
    from src import sqlite_checkpointer as cp

    cp.touch_session_activity("t-missing")  # no exception


def test_the_checkpointer_subclass_touches_on_write(db_path):
    """The class the server runs must hook both write paths."""
    from src import sqlite_checkpointer as cp

    cls = cp._activity_saver_class()
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    assert issubclass(cls, AsyncSqliteSaver)
    # Overridden, so a write goes through our bookkeeping...
    assert cls.aput is not AsyncSqliteSaver.aput
    assert cls.put is not AsyncSqliteSaver.put
    # ...and the touch helper is what the override calls.
    thread_id = "t-put"
    _seed(db_path, thread_id)
    before = _updated_at(db_path, thread_id)
    cp._touch_from_config({"configurable": {"thread_id": thread_id}})
    assert _updated_at(db_path, thread_id) != before


def test_the_checkpointer_keeps_every_base_capability(db_path):
    """Regression: a proxy hid these from LangGraph's construction-time check.

    LangGraph decides which platform features to enable by looking for these
    methods on the checkpointer class. An earlier version of this code wrapped
    the saver in an object whose ``__getattr__`` delegated, so before the
    context manager was entered the attributes did not exist — and the server
    logged "Custom checkpointer missing adelete_thread" and silently disabled
    thread deletion, run rollback, thread copy and pruning.
    """
    from src import sqlite_checkpointer as cp
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    cls = cp._activity_saver_class()
    for name in (
        "adelete_thread",
        "adelete_for_runs",
        "acopy_thread",
        "aprun",
        "aput_writes",
        "alist",
        "aget_tuple",
    ):
        # Whatever the base class offers, the subclass must still offer.
        assert hasattr(cls, name) == hasattr(AsyncSqliteSaver, name), name
        if hasattr(AsyncSqliteSaver, name):
            assert hasattr(cls, name), name


@pytest.mark.asyncio
async def test_the_factory_returns_an_entered_saver_with_its_capabilities(
    tmp_path, monkeypatch
):
    """The real path: enter the factory result and check the live object.

    Kept on the pytest loop, never ``asyncio.run``: this suite also spawns R
    daemons with ``asyncio.create_subprocess_exec``, which binds each daemon to
    the loop that created it. A helper that builds and closes its own loop
    leaves that transport pointing at a dead loop, which surfaced as an
    unrelated ``test_run_r_code`` failure under the full run.
    """
    from src import sqlite_checkpointer as cp

    path = tmp_path / "factory.db"
    monkeypatch.setattr(cp, "_db_path", lambda: str(path))
    monkeypatch.setattr(cp, "_conn_local", __import__("threading").local())

    async with cp.create_checkpointer() as saver:
        assert type(saver).__name__ == "_ActivityTrackingSaver"
        assert hasattr(saver, "adelete_thread")
        assert hasattr(saver, "aput")
        # And it still reads like a checkpointer.
        assert (
            await saver.aget_tuple(
                {"configurable": {"thread_id": "t-none", "checkpoint_ns": ""}}
            )
            is None
        )


@pytest.mark.asyncio
async def test_the_activity_touch_never_runs_on_the_event_loop(db_path):
    """Regression: a blocking touch inside ``aput`` raised ``BlockingError``.

    ``langgraph dev`` turns a blocking call made from inside the event loop into
    ``BlockingError``. The first version called the sqlite-backed touch inline,
    so *every* checkpoint write failed the touch — silently, because the failure
    is deliberately non-fatal — and ``updated_at`` never moved.

    The rule: whatever the touch does, it must happen off the loop thread.
    """
    from src import sqlite_checkpointer as cp

    thread_id = "t-offloop"
    _seed(db_path, thread_id)

    seen: list[int] = []
    real = cp.touch_session_activity

    def recording(target):
        seen.append(threading.get_ident())
        return real(target)

    cp.touch_session_activity = recording
    try:
        await cp._touch_from_config_async({"configurable": {"thread_id": thread_id}})
    finally:
        cp.touch_session_activity = real

    assert seen, "the touch never ran"
    assert seen[0] != threading.get_ident(), "the touch ran on the caller's thread"
    assert _updated_at(db_path, thread_id) != "2026-01-01T00:00:00+00:00"


@pytest.mark.asyncio
async def test_a_failing_touch_never_breaks_the_checkpoint_write(monkeypatch):
    """The write is the product; the timestamp is bookkeeping."""
    from src import sqlite_checkpointer as cp

    def boom(_thread_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(cp, "touch_session_activity", boom)
    # Neither form may raise.
    cp._touch_from_config({"configurable": {"thread_id": "t-boom"}})
    await cp._touch_from_config_async({"configurable": {"thread_id": "t-boom"}})

