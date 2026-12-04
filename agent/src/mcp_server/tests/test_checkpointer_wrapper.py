"""Smoke-check the wrapper against the REAL AsyncSqliteSaver.

`test_session_activity.py` uses a fake saver, so it pins the wrapper's logic but
not its compatibility. This exercises the actual LangGraph saver through the
proxy: enter the context manager, write a checkpoint, read it back, and confirm
the session row moved.
"""

from __future__ import annotations


import sqlite3

import pytest


@pytest.mark.asyncio
async def test_real_saver_works_through_the_wrapper(tmp_path, monkeypatch):
    """The real saver, on the pytest loop (never ``asyncio.run``).

    This suite also spawns R daemons with ``asyncio.create_subprocess_exec``,
    which binds a daemon to the loop that created it; a test that builds and
    closes its own loop leaves that transport pointing at a dead loop.
    """
    from src import sqlite_checkpointer as cp

    path = tmp_path / "cp.db"
    monkeypatch.setattr(cp, "_db_path", lambda: str(path))
    monkeypatch.setattr(cp, "_conn_local", __import__("threading").local())

    thread_id = "t-real"
    # Seed the row BEFORE the saver opens its connection: two sqlite writers on
    # the same file interfere, and that is a test artifact, not the wrapper.
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS sessions (thread_id TEXT PRIMARY KEY, name TEXT, "
        "user_id TEXT NOT NULL DEFAULT 'local', created_at TEXT, updated_at TEXT)"
    )
    conn.execute(
        "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
        (thread_id, "Real", "local", "2026-01-01T00:00:00+00:00",
         "2026-01-01T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()
    # Let the module's cached connection point at the seeded file.
    cp._get_conn()

    wrapped = cp.create_checkpointer()
    async with wrapped as saver:
        # Delegation: the real interface is reachable.
        assert hasattr(saver, "aget_tuple")
        assert hasattr(saver, "alist")
        config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
        # A missing thread reads back as None rather than raising.
        assert await saver.aget_tuple(config) is None
