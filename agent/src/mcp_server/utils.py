from __future__ import annotations

"""Shared utilities: gzip handling, session directory management, R daemon IPC."""

import json
import os
import re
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
    """Return and ensure the session working directory exists under the active user's root."""
    d = session_dir(session_id)
    await asyncio.to_thread(d.mkdir, parents=True, exist_ok=True)
    return d


def session_dir(session_id: str) -> Path:
    """The session working directory without creating it (sync readers)."""
    from src.mcp_server import identity

    uid = identity.effective_user(session_id)
    return identity.user_root(uid) / ".smart-cyto" / session_id


def active_qs2_path(wdir: Path) -> Path:
    """Return the active Seurat object qs2 path in ``wdir``.

    Prefers ``seurat_object_subset.qs2`` when it exists and is at least as new
    as ``seurat_object.qs2`` (or when the full file is absent); otherwise
    returns ``seurat_object.qs2``.
    """
    full = wdir / "seurat_object.qs2"
    sub = wdir / "seurat_object_subset.qs2"
    if sub.exists() and (
        not full.exists() or sub.stat().st_mtime >= full.stat().st_mtime
    ):
        return sub
    return full


def active_sidecar_path(wdir: Path) -> Path:
    """Return the active Seurat object JSON sidecar path in ``wdir``.

    Follows ``active_qs2_path(wdir)`` when that qs2 file exists. When no qs2
    file is present (e.g. sidecar-only test fixtures), applies the same mtime
    preference between ``seurat_object_subset.json`` and ``seurat_object.json``.
    """
    qs2 = active_qs2_path(wdir)
    if qs2.exists():
        return qs2.with_suffix(".json")
    full_json = wdir / "seurat_object.json"
    sub_json = wdir / "seurat_object_subset.json"
    if sub_json.exists() and (
        not full_json.exists()
        or sub_json.stat().st_mtime >= full_json.stat().st_mtime
    ):
        return sub_json
    return full_json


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
# Sample-table merges (shared by discover_dataset and prepare_dataset)
# ---------------------------------------------------------------------------

MERGE_SUFFIX = re.compile(r"^(?P<base>.+)_(?P<level>[xyz])$")


def heal_suffixed_columns(df):
    """Collapse merge-artifact columns (``Foo_x``/``Foo_y``/``Foo_z``) to ``Foo``.

    Older merges could write these through, and once present they were carried
    forward on every rewrite. For each row the highest suffix holding a value
    wins (it comes from the most recent merge), falling back through the older
    suffixes and finally the base column.
    """
    groups: dict[str, list[str]] = {}
    for col in df.columns:
        m = MERGE_SUFFIX.match(str(col))
        if m:
            groups.setdefault(m.group("base"), []).append(col)
    if not groups:
        return df

    healed = df.copy()
    for base, cols in groups.items():
        cols = sorted(cols)  # ..._x < ..._y < ..._z
        values = healed[cols[-1]]
        for col in reversed(cols[:-1]):
            values = values.where(values.notna(), healed[col])
        if base in healed.columns:
            values = values.where(values.notna(), healed[base])
        healed[base] = values

    # Keep each healed column where its first occurrence was.
    order, seen = [], set()
    for col in df.columns:
        m = MERGE_SUFFIX.match(str(col))
        base = m.group("base") if m else col
        if base not in seen:
            order.append(base)
            seen.add(base)
    return healed[order]


def is_remote_rna(value) -> bool:
    """True for a GEO suppl URL or bare accession — not a loadable path on disk."""
    if value is None:
        return False
    s = str(value).strip()
    if not s or s.lower() == "nan":
        return False
    if s.startswith(("http://", "https://", "ftp://")):
        return True
    return bool(re.match(r"^GSE\d+$", s, re.IGNORECASE))


def _is_loadable_path(value) -> bool:
    """True for a path on disk that ``LoadSeuratSamples`` can load directly."""
    if value is None:
        return False
    s = str(value).strip()
    if not s or s.lower() == "nan":
        return False
    from src.mcp_server.geo import is_directly_loadable

    return bool(is_directly_loadable(s))


def merge_samples(updates, existing, *, keep_missing: bool = True):
    """Merge ``updates`` onto ``existing`` by ``Sample`` (no suffixes).

    An update's non-empty cell wins (a blank update never erases an existing
    value), and columns that exist only in ``existing`` are preserved verbatim.

    With ``keep_missing=True`` (the default, used by ``upsert_samples`` /
    ``prepare_dataset``) the sample set is their union in existing order with
    new samples appended. With ``keep_missing=False`` the result is reindexed
    strictly to ``updates``' samples, so samples absent from the update are
    dropped — while every extra metadata column and the prepared
    ``RNAData``/``Format`` value still follow a matching ``Sample``.

    One exception: for ``RNAData`` (and its ``Format``), a prepared, loadable
    path on disk always wins over a remote URL/accession update — discovery
    must never regress a prepared sample back to its GEO source URL.
    """
    existing_samples = set(existing["Sample"])
    new_samples = [s for s in updates["Sample"] if s not in existing_samples]

    order = (
        list(existing["Sample"]) + new_samples
        if keep_missing
        else list(updates["Sample"])
    )
    merged = existing.set_index("Sample").reindex(order)
    update_by_sample = updates.set_index("Sample")

    keep_existing = None
    if "RNAData" in update_by_sample.columns and "RNAData" in merged.columns:
        incoming = update_by_sample["RNAData"].reindex(merged.index)
        keep_existing = (
            merged["RNAData"].map(_is_loadable_path)
            & incoming.map(is_remote_rna)
        )

    for col in update_by_sample.columns:
        values = update_by_sample[col].reindex(merged.index)
        if col in merged.columns:
            present = values.notna() & (values.astype(str).str.len() > 0)
            take = present
            if keep_existing is not None and col in ("RNAData", "Format"):
                take = present & ~keep_existing
            merged[col] = values.where(take, merged[col])
        else:
            merged[col] = values
    return merged.reset_index()


async def upsert_samples(rows: list[dict], session_id: str) -> Path:
    """Merge per-sample ``rows`` onto the session's ``samples.tsv`` and write it.

    The single write path for both discovery and preparation: the update's
    non-empty cells win, every other column (``Group``, clinical columns) is
    preserved, and a suffixed table left by an older merge is healed first.
    """
    import pandas as pd

    upd = pd.DataFrame(rows)
    table = await samples_table_path(session_id)
    if table.exists():
        existing = pd.read_csv(table, sep="\t")
        if "Sample" in existing.columns:
            existing = heal_suffixed_columns(existing)
            upd = merge_samples(upd, existing)
    return await write_samples_table(upd, session_id)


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
    # Set the busy timeout before any statement that may need a lock:
    # concurrent calls on one tag open this DB at the same time, and
    # ``journal_mode`` fails immediately under SQLITE_BUSY without it.
    await conn.execute("PRAGMA busy_timeout=30000")
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.executescript(_SCHEMA_SQL)
    await conn.commit()
    return conn


async def _daemon_alive(conn: aiosqlite.Connection) -> bool:
    """Return True if the R daemon process is still running.

    Liveness is PID-based only. The daemon's heartbeat is written between
    calls, so it goes stale during any call longer than a few seconds
    (e.g. loading a Seurat object) — treating staleness as death would
    falsely relaunch a second daemon on the same DB and split the job
    queue (and the daemon's .GlobalEnv state) between two processes.
    """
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


async def _oldest_active_call(
    conn: aiosqlite.Connection, exclude_id: int
) -> tuple | None:
    """Return (id, function, status, started_at) of the call occupying the daemon."""
    cursor = await conn.execute(
        "SELECT id, function, status, started_at FROM calls"
        " WHERE status IN ('pending', 'running') AND id != ?"
        " ORDER BY id LIMIT 1",
        (exclude_id,),
    )
    return await cursor.fetchone()


async def _timeout_message(
    conn: aiosqlite.Connection,
    call_id: int,
    rfunction: str,
    timeout: float,
) -> str:
    """Cancel a timed-out call if it has not started, and build the error message.

    A call still ``pending`` at the deadline is flipped to ``cancelled`` so the
    daemon (whose claim is status-guarded) never executes it. A call the daemon
    has already claimed must be left alone — it is mid-execution and will
    finish in the background. The message names the call still occupying the
    R session, so a timeout spent waiting in the queue is not mistaken for a
    failure of the analysis itself.
    """
    cursor = await conn.execute(
        "UPDATE calls SET status = 'cancelled',"
        " finished_at = datetime('now'), error = ?"
        " WHERE id = ? AND status = 'pending'",
        (f"Timed out after {timeout:.0f}s while still queued", call_id),
    )
    cancelled = cursor.rowcount == 1
    await conn.commit()

    busy = await _oldest_active_call(conn, call_id)
    busy_msg = ""
    if busy is not None:
        busy_id, busy_fn, busy_status, busy_started = busy
        since = (busy_started or "unknown").split(" ")[-1]
        busy_msg = (
            f" — the R session is busy with call #{busy_id}"
            f" ({busy_fn}, {busy_status} since {since})"
        )

    if cancelled:
        outcome = "The call was cancelled while still queued and will not run."
    else:
        outcome = (
            "The call had already started, so it is still running and will"
            " complete in the background (its result is discarded)."
        )
    return (
        f"R call '{rfunction}' (id={call_id}) timed out after {timeout:.0f}s"
        f"{busy_msg}. {outcome}"
    )


# Live daemon handles. `asyncio.create_subprocess_exec`'s Process owns the
# transport, and the transport's `__del__` kills the child
# (asyncio.base_subprocess.close()). Dropping the handle lets a GC pass kill
# the daemon mid-session — observed as "R daemon died unexpectedly" right
# after a spawn. Keep one strong reference per live daemon.
_DAEMON_PROCS: set[asyncio.subprocess.Process] = set()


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

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    # Prune handles whose daemon has exited, then hold this one strongly.
    _DAEMON_PROCS.difference_update(
        {p for p in _DAEMON_PROCS if p.returncode is not None}
    )
    _DAEMON_PROCS.add(proc)
    return proc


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
            A call still ``pending`` when the deadline passes is marked
            ``cancelled`` and will never run; a call the daemon had already
            claimed keeps running and completes in the background. The error
            message says which of the two applies.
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
            # Wait until the daemon registers its PID before enqueueing
            # the call — otherwise the poll loop below sees no daemon and
            # raises "R daemon died unexpectedly" while it's still
            # starting.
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
                    await _timeout_message(conn, call_id, rfunction, _timeout)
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
