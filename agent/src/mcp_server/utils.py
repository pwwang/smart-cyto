from __future__ import annotations

"""Shared utilities: gzip handling, session directory management, R daemon IPC."""

import base64
import json
import os
import aiosqlite
import asyncio
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.config import MCP_WORKDIR

if TYPE_CHECKING:
    import pandas as pd

PREVIEW_ROWS = 10

# ---------------------------------------------------------------------------
# Session directory helpers
# ---------------------------------------------------------------------------


async def workdir(session_id: str) -> Path:
    """Return and ensure the session working directory exists."""
    d = Path(MCP_WORKDIR) / ".smart-cyto" / session_id
    await asyncio.to_thread(d.mkdir, parents=True, exist_ok=True)
    return d


async def samples_table_path(session_id: str) -> Path:
    """Return the path to the samples.tsv for a given session."""
    wd = await workdir(session_id)
    return wd / "samples.tsv"


async def write_samples_table(df: pd.DataFrame, session_id: str) -> Path:
    """Write the sample table to the session directory."""
    path = await samples_table_path(session_id)
    await asyncio.to_thread(df.to_csv, path, sep="\t", index=False)
    return path


def build_samples_table_preview(df: pd.DataFrame) -> list[dict]:
    """Return first N rows as list of dicts for display."""
    return df.head(PREVIEW_ROWS).to_dict(orient="records")


# ---------------------------------------------------------------------------
# R daemon IPC (SQLite-backed)
# ---------------------------------------------------------------------------

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    function TEXT NOT NULL,
    args TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    started_at TEXT,
    finished_at TEXT,
    error TEXT,
    result TEXT
);

CREATE TABLE IF NOT EXISTS daemon_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Maximum seconds a daemon heartbeat can be stale before we consider it dead.
_HEARTBEAT_STALE_SECONDS = 30

# How long to wait between polling the DB for call completion.
_POLL_INTERVAL_SECONDS = 1

# Maximum time to wait for an R call to complete before raising TimeoutError.
_CALL_TIMEOUT_SECONDS = 300


async def _init_db(db_path: str) -> aiosqlite.Connection:
    """Open a SQLite connection, ensure schema exists, and set PRAGMAs."""
    conn = await aiosqlite.connect(db_path)
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA busy_timeout=5000")
    await conn.executescript(_SCHEMA_SQL)
    await conn.commit()
    return conn


async def _daemon_alive(conn: aiosqlite.Connection) -> bool:
    """Return True if the R daemon has a recent heartbeat and a live PID."""
    cursor = await conn.execute(
        "SELECT value FROM daemon_state WHERE key = 'heartbeat'"
    )
    row = await cursor.fetchone()
    if row is None:
        return False

    try:
        last_hb = float(row[0])
    except (ValueError, TypeError):
        return False

    if time.time() - last_hb > _HEARTBEAT_STALE_SECONDS:
        return False

    # Double-check PID is still a running process
    cursor = await conn.execute(
        "SELECT value FROM daemon_state WHERE key = 'pid'"
    )
    pid_row = await cursor.fetchone()
    if pid_row is None:
        return False
    try:
        os.kill(int(pid_row[0]), 0)
    except (OSError, ValueError):
        return False

    return True


async def _launch_daemon(
    db_path: str,
    rscript: str = "Rscript",
    stop_after: int | None = None,
) -> asyncio.subprocess.Process:
    """Spawn the R daemon as a subprocess.

    Returns the subprocess handle (caller should not wait on it — the daemon
    runs until idle timeout).
    """
    daemon_r = Path(__file__).parent / "daemon.R"
    cmd: list[str] = [rscript, str(daemon_r), db_path]
    if stop_after is not None:
        cmd.append(f"--stop-after={stop_after}")

    return await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )


async def call_rfunction(
    rfunction: str,
    args: dict,
    tag: str,
    setup: str = "",
    force_setup: bool = False,
    rscript: str = "Rscript",
    session_id: str = "",
    *,
    _stop_after: int | None = None,
    _poll_interval: float = _POLL_INTERVAL_SECONDS,
    _timeout: float = _CALL_TIMEOUT_SECONDS,
) -> Any:
    """Run a named R function via the SQLite-backed R daemon.

    Args:
        rfunction: Name of the R function (must be registered in daemon.R's
            function registry, or injected into .GlobalEnv via a prior ``.setup`` call).
        args: Keyword arguments forwarded to the R function as a named list.
        tag: Names the SQLite database (``{tag}.db``) under the session workdir.
            Multiple callers sharing the same tag share the same daemon process.
        setup: Optional R code to evaluate in .GlobalEnv before the target function
            runs.  Enqueued as a ``.setup`` call when the daemon is first launched
            (or when *force_setup* is True).
        force_setup: If True, re-run *setup* even if the daemon is already alive.
        rscript: Path or name of the Rscript executable.
        session_id: Used to derive the session working directory.

    Returns:
        The JSON-decoded return value of the R function, or None if the function
        returned nothing.

    Raises:
        RuntimeError
            If the R function raises an error.
        TimeoutError
            If the call does not complete within *_timeout* seconds (default 5 min).
    """
    wdir = await workdir(session_id)
    db_path = str(wdir / f"{tag}.db")

    conn = await _init_db(db_path)

    try:
        alive = await _daemon_alive(conn)

        # Enqueue setup if the daemon is freshly launched or forced.
        if (not alive or force_setup) and setup:
            await conn.execute(
                "INSERT INTO calls (function, args, status) VALUES (?, ?, 'pending')",
                (".setup", json.dumps({"code": setup})),
            )
            await conn.commit()

        # Launch daemon if needed.
        if not alive:
            await _launch_daemon(db_path, rscript=rscript, stop_after=_stop_after)
            # R cold start (loading RSQLite/DBI/jsonlite) takes seconds.
            # Wait until the daemon registers its PID/heartbeat before
            # enqueueing the call — otherwise the poll loop below sees a
            # missing heartbeat and raises "R daemon died unexpectedly"
            # while the daemon is still starting.
            for _ in range(int(_HEARTBEAT_STALE_SECONDS / 0.5)):
                await asyncio.sleep(0.5)
                if await _daemon_alive(conn):
                    break
            else:
                raise RuntimeError("R daemon failed to start")

        # Enqueue the actual call.
        cursor = await conn.execute(
            "INSERT INTO calls (function, args, status) VALUES (?, ?, 'pending')",
            (rfunction, json.dumps(args)),
        )
        await conn.commit()
        call_id = cursor.lastrowid

        # Poll for completion.
        deadline = time.monotonic() + _timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"R call '{rfunction}' (id={call_id}) timed out "
                    f"after {_timeout:.0f}s"
                )

            cursor = await conn.execute(
                "SELECT status, error, result FROM calls WHERE id = ?",
                (call_id,),
            )
            row = await cursor.fetchone()

            if row is None:
                raise RuntimeError(
                    f"Call id={call_id} disappeared from the database"
                )

            status, error, result = row

            if status == "done":
                # plot:// paths are file paths, not JSON
                if result and result.startswith("plot://"):
                    return result
                # NULL result — function returned nothing
                if result == "null":
                    return None
                # Normal JSON result
                try:
                    return json.loads(result)
                except (json.JSONDecodeError, TypeError):
                    return result
            elif status == "error":
                raise RuntimeError(error or "Unknown R error")

            # If the daemon died while our call is still pending/running,
            # mark it as error and raise.  Don't relaunch here — the next
            # call_rfunction invocation will handle that and re-run setup.
            if not await _daemon_alive(conn):
                await conn.execute(
                    "UPDATE calls SET status = 'error',"
                    " finished_at = datetime('now'),"
                    " error = ? WHERE id = ?",
                    ("R daemon died unexpectedly", call_id),
                )
                await conn.commit()
                raise RuntimeError("R daemon died unexpectedly")

            await asyncio.sleep(min(_poll_interval, remaining))

    finally:
        await conn.close()
