"""AsyncSqliteSaver factory for LangGraph dev mode persistence.

Used by langgraph.json checkpointer config. The LangGraph Platform server
calls create_checkpointer() to get a persistent checkpointer instead of
the default in-memory one.

Stores checkpoints at {WORKDIR}/sessions/checkpoints.db.

AsyncSqliteSaver natively overrides all async methods (adelete_thread,
adelete_for_runs, etc.) so no monkey-patching is needed. The async
factory pattern is fully supported by _yield_checkpointer().

IMPORTANT: This module must NOT import from src.config because config.py
requires SC_LLM_MODEL env var at import time, which may not be set when
langgraph dev first loads the checkpointer factory.
"""

import os
from pathlib import Path


def _sessions_dir():
    workdir = os.environ.get("WORKING_DIRECTORY", "~/.smart-cyto")
    workdir = Path(workdir).expanduser()
    return workdir / "sessions"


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

    db_dir = _sessions_dir()
    db_dir.mkdir(parents=True, exist_ok=True)
    db_path = str(db_dir / "checkpoints.db")

    return AsyncSqliteSaver.from_conn_string(db_path)
