from __future__ import annotations

"""Shared utilities: gzip handling, session directory management, R daemon IPC."""

import hashlib
import json
import numbers
import os
import re
import aiosqlite
import asyncio
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src import config
from src.config import MCP_WORKDIR
from src.mcp_server import slurm

if TYPE_CHECKING:
    import pandas as pd

PREVIEW_ROWS = 10

# ---------------------------------------------------------------------------
# Session directory helpers
# ---------------------------------------------------------------------------


def validate_session_id(session_id: str) -> str:
    """Validate ``session_id`` is a single safe path segment.

    Session ids become directory names under ``.smart-cyto``; anything that
    could climb out or redirect the containment root (empty values, ``.``,
    ``..``, path separators, drive prefixes, NUL/control characters) is
    refused before it is ever joined to the user's root.
    """
    if (
        not isinstance(session_id, str)
        or not session_id
        or "/" in session_id
        or "\\" in session_id
        or any(ch in session_id for ch in ("\x00", "\n", "\r"))
        or re.match(r"^[A-Za-z]:", session_id)
    ):
        raise ValueError(f"Invalid session id: {session_id!r}")
    if session_id in (".", ".."):
        raise ValueError(f"Invalid session id: {session_id!r}")
    parts = Path(session_id).parts
    if len(parts) != 1 or parts[0] in (".", ".."):
        raise ValueError(f"Invalid session id: {session_id!r}")
    return session_id


async def workdir(session_id: str) -> Path:
    """Return and ensure the session working directory exists under the active user's root."""
    d = session_dir(session_id)
    await asyncio.to_thread(d.mkdir, parents=True, exist_ok=True)
    return d


def session_dir(session_id: str) -> Path:
    """The session working directory without creating it (sync readers)."""
    from src.mcp_server import identity

    validate_session_id(session_id)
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


def sample_key(value) -> str | None:
    """Canonical string key for matching a ``Sample`` label across tables.

    A numeric-looking label written to ``samples.tsv`` reads back through
    ``pd.read_csv`` as ``int64`` (``71``) while a prepared update carries the
    string (``"71"``); both key to ``"71"``. Optional blanks/NA key to ``None``
    and are never matched. String labels are otherwise preserved verbatim:
    ``"02"`` stays ``"02"`` rather than being coerced to ``"2"``, and
    surrounding whitespace is not stripped (exact string matching).
    """
    if value is None:
        return None
    import pandas as pd

    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, numbers.Integral):
        return str(int(value))
    if isinstance(value, numbers.Real):
        f = float(value)
        if f.is_integer():
            return str(int(f))
        return str(f)
    s = str(value)
    return s if s.strip() else None


def _apply_update_values(merged, incoming):
    """Fold keyed ``incoming`` into keyed ``merged`` (same index).

    An update's non-empty cell wins; a prepared, loadable ``RNAData`` path on
    disk beats a remote URL/accession update (with its ``Format``).
    """
    keep_existing = None
    if "RNAData" in incoming.columns and "RNAData" in merged.columns:
        incoming_rna = incoming["RNAData"].reindex(merged.index)
        keep_existing = (
            merged["RNAData"].map(_is_loadable_path)
            & incoming_rna.map(is_remote_rna)
        )

    for col in incoming.columns:
        values = incoming[col].reindex(merged.index)
        if col in merged.columns:
            present = values.notna() & (values.astype(str).str.len() > 0)
            take = present
            if keep_existing is not None and col in ("RNAData", "Format"):
                take = present & ~keep_existing
            merged[col] = values.where(take, merged[col])
        else:
            merged[col] = values
    return merged


def _collapse_sample_keys(df, key_col: str = "__sample_key__"):
    """Fold rows sharing a canonical key into one, keeping table order.

    Later duplicates behave like updates over the first occurrence (non-empty
    wins, loadable ``RNAData``/``Format`` beats a remote URL). This heals a
    table already polluted by the numeric-label bug: the URL row plus the
    prepared row collapse to one row carrying the local path and metadata.
    """
    import pandas as pd

    if df.empty or not df[key_col].duplicated().any():
        return df

    merged = df.loc[~df[key_col].duplicated(keep="first")].set_index(key_col)
    dup_mask = df[key_col].duplicated(keep="first")
    for pos in range(len(df)):
        if not bool(dup_mask.iloc[pos]):
            continue
        row = df.iloc[[pos]].copy()
        key = row[key_col].iloc[0]
        payload = row.drop(columns=[key_col])
        payload.index = pd.Index([key], name=key_col)
        merged = _apply_update_values(merged, payload)
    return merged.reset_index()


def merge_samples(updates, existing, *, keep_missing: bool = True):
    """Merge ``updates`` onto ``existing`` by ``Sample`` (no suffixes).

    An update's non-empty cell wins (a blank update never erases an existing
    value), and columns that exist only in ``existing`` are preserved verbatim.

    ``Sample`` is matched by its canonical string form (:func:`sample_key`), so
    numeric-looking labels read back as ``int64`` (``71``) match their string
    updates (``"71"``) instead of being appended as new samples. The output
    ``Sample`` values are the string form; ``"02"`` stays ``"02"``.

    With ``keep_missing=True`` (the default, used by ``upsert_samples`` /
    ``prepare_dataset``) the sample set is their union in existing order with
    new samples appended. With ``keep_missing=False`` the result is reindexed
    strictly to ``updates``' samples, so samples absent from the update are
    dropped — while every extra metadata column and the prepared
    ``RNAData``/``Format`` value still follow a matching ``Sample``.

    Rows with a blank/NA ``Sample`` have no key: existing ones are preserved
    when ``keep_missing=True`` (and dropped when reindexing to ``updates``),
    and update rows with a blank ``Sample`` are ignored.

    One exception to update-wins: for ``RNAData`` (and its ``Format``), a
    prepared, loadable path on disk always wins over a remote URL/accession
    update — discovery must never regress a prepared sample back to its GEO
    source URL.
    """
    import pandas as pd

    existing = existing.copy()
    updates = updates.copy()

    # Canonical string keys for the existing rows (synthetic unique keys for
    # blank/NA labels so those rows survive ``keep_missing=True`` without
    # matching each other or any update).
    existing_keys: list[str] = []
    synthetic_samples: dict[str, Any] = {}
    for i, value in enumerate(existing["Sample"].tolist()):
        key = sample_key(value)
        if key is None:
            key = f"\x00missing-sample-{i}"
            synthetic_samples[key] = value
        existing_keys.append(key)
    existing["__sample_key__"] = existing_keys
    existing["Sample"] = [synthetic_samples.get(k, k) for k in existing_keys]
    if existing["__sample_key__"].duplicated().any():
        existing = _collapse_sample_keys(existing)

    # Update rows without a usable Sample label cannot key a sample: ignore.
    if updates.empty:
        valid_updates = updates.copy()
        valid_updates["__sample_key__"] = pd.Series([], dtype=object)
    else:
        update_keys = updates["Sample"].map(sample_key)
        keep = update_keys.notna()
        valid_updates = updates.loc[keep].copy()
        valid_updates["__sample_key__"] = update_keys[keep].astype(object)
        valid_updates["Sample"] = valid_updates["__sample_key__"].astype(str)
        if valid_updates["__sample_key__"].duplicated().any():
            valid_updates = _collapse_sample_keys(valid_updates)

    existing_by_key = existing.set_index("__sample_key__").drop(columns=["Sample"])
    updates_by_key = valid_updates.set_index("__sample_key__").drop(
        columns=["Sample"]
    )

    if keep_missing:
        order = list(existing_by_key.index)
        seen = set(order)
        order.extend(k for k in updates_by_key.index if k not in seen)
    else:
        order = list(updates_by_key.index)

    merged = existing_by_key.reindex(order)
    merged = _apply_update_values(merged, updates_by_key)
    merged = merged.reset_index().rename(columns={"__sample_key__": "Sample"})
    if synthetic_samples:
        merged["Sample"] = [
            synthetic_samples.get(v, v) for v in merged["Sample"].tolist()
        ]
    return merged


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
        # Read Sample as text so leading zeros ("02") survive and numeric
        # labels are keyed by their canonical string form.
        existing = pd.read_csv(table, sep="\t", dtype={"Sample": str})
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


def _validate_journal_mode(journal_mode: str) -> str:
    mode = journal_mode.upper()
    if mode not in {"WAL", "DELETE"}:
        raise ValueError(
            f"Invalid journal mode: {journal_mode!r} (expected 'WAL' or 'DELETE')"
        )
    return mode


def daemon_db_path(wdir: Path, tag: str) -> Path:
    """Return the daemon's SQLite DB path, optionally relocated via SC_DAEMON_DB_DIR."""
    db_dir = config.daemon_db_dir()
    if not db_dir:
        return wdir / f"{tag}.db"
    root = Path(db_dir).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(str(wdir).encode()).hexdigest()[:16]
    return root / f"{digest}_{tag}.db"


async def _init_db(
    db_path: str, *, journal_mode: str = "WAL"
) -> aiosqlite.Connection:
    """Open a SQLite connection, ensure schema exists, and set PRAGMAs."""
    mode = _validate_journal_mode(journal_mode)
    conn = await aiosqlite.connect(db_path)
    # Set the busy timeout before any statement that may need a lock:
    # concurrent calls on one tag open this DB at the same time, and
    # ``journal_mode`` fails immediately under SQLITE_BUSY without it.
    await conn.execute("PRAGMA busy_timeout=30000")
    await conn.execute(f"PRAGMA journal_mode={mode}")
    await conn.executescript(_SCHEMA_SQL)
    await conn.commit()
    return conn


async def _daemon_alive(
    conn: aiosqlite.Connection, mode: str = "local"
) -> bool:
    """Return True if the R daemon process is still running.

    Liveness is PID-based in local mode. The daemon's heartbeat is written
    between calls, so it goes stale during any call longer than a few seconds
    (e.g. loading a Seurat object) — treating staleness as death would
    falsely relaunch a second daemon on the same DB and split the job
    queue (and the daemon's .GlobalEnv state) between two processes.

    In cluster mode the daemon runs on a compute node: liveness is the
    Slurm job state plus a registered pid, never ``os.kill`` on the hub.
    """
    if mode == "cluster":
        cursor = await conn.execute(
            "SELECT key, value FROM daemon_state"
            " WHERE key IN ('slurm_job_id', 'pid')"
        )
        state = {row[0]: row[1] for row in await cursor.fetchall()}
        job_id = state.get("slurm_job_id")
        if not job_id or not state.get("pid"):
            return False
        return await slurm.job_alive(job_id)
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


def _decode_call_outcome(
    status: str, error: str | None, result: Any
) -> tuple[bool, Any]:
    """Decode a call row; returns (finished, value) and raises on error."""
    if status == "done":
        # plot:// paths are file paths, not JSON
        if result and result.startswith("plot://"):
            return True, result
        # NULL result — function returned nothing
        if result == "null":
            return True, None
        # Normal JSON result
        try:
            return True, json.loads(result)
        except (json.JSONDecodeError, TypeError):
            return True, result
    if status == "error":
        raise RuntimeError(error or "Unknown R error")
    return False, None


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

# Live daemons keyed by db_path. Local daemons carry their subprocess handle;
# cluster daemons carry their Slurm job id instead.
_DAEMON_REGISTRY: dict[str, dict] = {}


def _prune_dead_daemons() -> None:
    """Drop exited/dead daemons from the registry and strong-ref set."""
    dead_keys: list[str] = []
    for key, entry in _DAEMON_REGISTRY.items():
        proc = entry.get("proc")
        if entry.get("slurm_job_id"):
            continue
        alive = (
            proc is not None
            and proc in _DAEMON_PROCS
            and getattr(proc, "returncode", None) is None
        )
        pid = getattr(proc, "pid", None) if proc is not None else None
        if alive and isinstance(pid, int) and not isinstance(pid, bool):
            try:
                os.kill(pid, 0)
            except OSError:
                alive = False
        if not alive:
            dead_keys.append(key)
    for key in dead_keys:
        entry = _DAEMON_REGISTRY.pop(key, None)
        if entry and entry.get("proc") is not None:
            _DAEMON_PROCS.discard(entry["proc"])
    _DAEMON_PROCS.difference_update(
        {p for p in _DAEMON_PROCS if getattr(p, "returncode", None) is not None}
    )


async def _prune_dead_daemons_async() -> None:
    """Drop dead local and cluster daemons from the registry."""
    _prune_dead_daemons()
    for key, entry in list(_DAEMON_REGISTRY.items()):
        job_id = entry.get("slurm_job_id")
        if job_id and not await slurm.job_alive(job_id):
            _DAEMON_REGISTRY.pop(key, None)


def active_daemon_counts() -> tuple[int, int]:
    """Return (active daemons, distinct active users) after pruning dead entries."""
    _prune_dead_daemons()
    users = {entry.get("user_id") for entry in _DAEMON_REGISTRY.values()}
    return len(_DAEMON_REGISTRY), len(users)


async def active_daemon_counts_async() -> tuple[int, int]:
    """Return (active daemons, distinct active users), pruning cluster jobs too."""
    await _prune_dead_daemons_async()
    users = {entry.get("user_id") for entry in _DAEMON_REGISTRY.values()}
    return len(_DAEMON_REGISTRY), len(users)


async def _enforce_daemon_limits(user_id: str) -> None:
    await _prune_dead_daemons_async()
    max_total = config.max_daemons()
    if max_total is not None and len(_DAEMON_REGISTRY) >= max_total:
        raise RuntimeError(f"Daemon limit reached (SC_MAX_DAEMONS={max_total})")
    max_per_user = config.max_daemons_per_user()
    if max_per_user is not None:
        user_daemons = sum(
            1
            for entry in _DAEMON_REGISTRY.values()
            if entry.get("user_id") == user_id
        )
        if user_daemons >= max_per_user:
            raise RuntimeError(
                "Per-user daemon limit reached"
                f" (SC_MAX_DAEMONS_PER_USER={max_per_user})"
            )


async def _launch_daemon(
    db_path: str,
    rscript: str | None = None,
    stop_after: int | None = None,
    output_dir: str | None = None,
    log_file: str | None = None,
    journal_mode: str = "WAL",
    tag: str = "",
    user_id: str | None = None,
) -> asyncio.subprocess.Process:
    """Spawn the R daemon as a subprocess.

    Returns the subprocess handle (caller should not wait on it — the daemon
    runs until idle timeout).
    """
    if rscript is None:
        rscript = config.rscript_bin()
    if stop_after is None:
        stop_after = config.daemon_stop_after()
    if user_id is None:
        from src.mcp_server import identity

        user_id = identity.current_user()
    mode = _validate_journal_mode(journal_mode)

    await _enforce_daemon_limits(user_id)

    daemon_r = Path(__file__).parent / "daemon.R"
    cmd: list[str] = [rscript, str(daemon_r), db_path]
    if stop_after is not None:
        cmd.append(f"--stop-after={stop_after}")
    if output_dir is not None:
        cmd.append(f"--output-dir={output_dir}")
    if log_file is not None:
        cmd.append(f"--log-file={log_file}")
    cmd.append(f"--journal-mode={mode}")

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    _DAEMON_PROCS.add(proc)
    _DAEMON_REGISTRY[db_path] = {
        "proc": proc,
        "user_id": user_id,
        "slurm_job_id": None,
        "tag": tag,
    }
    return proc


async def _launch_cluster_daemon(
    conn: aiosqlite.Connection,
    db_path: str,
    wdir: Path,
    *,
    tag: str,
    user_id: str,
    stop_after: int | None,
) -> str:
    """Submit an R daemon Slurm job and wait for its pid registration."""
    _DAEMON_REGISTRY.pop(db_path, None)
    await _enforce_daemon_limits(user_id)
    await conn.execute(
        "DELETE FROM daemon_state"
        " WHERE key IN ('pid', 'heartbeat', 'hostname', 'slurm_job_id')"
    )
    await conn.commit()

    log_dir_env = os.environ.get("SC_SLURM_LOG_DIR", "").strip()
    log_dir = (
        Path(log_dir_env).expanduser() if log_dir_env else wdir / "slurm-logs"
    )
    resolved_stop_after = (
        stop_after if stop_after is not None else config.daemon_stop_after()
    )
    job_id = await slurm.submit_daemon(
        db_path,
        log_dir=log_dir,
        output_dir=str(wdir / f"{tag}-output"),
        log_file=str(wdir / f"{tag}.log"),
        stop_after=resolved_stop_after,
        journal_mode="DELETE",
    )
    await conn.execute(
        "INSERT OR REPLACE INTO daemon_state (key, value)"
        " VALUES ('slurm_job_id', ?)",
        (job_id,),
    )
    await conn.commit()
    _DAEMON_REGISTRY[db_path] = {
        "proc": None,
        "user_id": user_id,
        "slurm_job_id": job_id,
        "tag": tag,
    }

    timeout = slurm.start_timeout()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        cursor = await conn.execute(
            "SELECT value FROM daemon_state WHERE key = 'pid'"
        )
        if await cursor.fetchone() is not None:
            return job_id
        if not await slurm.job_alive(job_id):
            state = await slurm.job_state(job_id)
            tail = slurm.read_job_log_tail(job_id, log_dir)
            _DAEMON_REGISTRY.pop(db_path, None)
            raise RuntimeError(
                "Compute job ended before daemon registered a pid"
                f" (job_id={job_id}, state={state}). Log tail:\n{tail}"
            )
        await asyncio.sleep(
            min(0.5, max(0.01, deadline - time.monotonic()))
        )

    state = await slurm.job_state(job_id)
    tail = slurm.read_job_log_tail(job_id, log_dir)
    _DAEMON_REGISTRY.pop(db_path, None)
    raise RuntimeError(
        f"Compute job did not register a pid within {timeout:g}s"
        f" (job_id={job_id}, state={state}). Log tail:\n{tail}"
    )


async def call_rfunction(
    rfunction: str,
    args: dict,
    tag: str,
    setup: str = "",
    force_setup: bool = False,
    rscript: str | None = None,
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
    db_path = str(daemon_db_path(wdir, tag))
    mode = config.mcp_compute_mode()
    journal_mode = "DELETE" if mode == "cluster" else "WAL"

    conn = await _init_db(db_path, journal_mode=journal_mode)

    try:
        alive = await _daemon_alive(conn, mode=mode)
        job_id: str | None = None

        # Launch daemon if needed.
        if not alive:
            from src.mcp_server import identity

            user_id = identity.effective_user(session_id)
            if mode == "cluster":
                job_id = await _launch_cluster_daemon(
                    conn,
                    db_path,
                    wdir,
                    tag=tag,
                    user_id=user_id,
                    stop_after=_stop_after,
                )
            else:
                await _launch_daemon(
                    db_path,
                    rscript=rscript,
                    stop_after=_stop_after,
                    output_dir=str(wdir / f"{tag}-output"),
                    log_file=str(wdir / f"{tag}.log"),
                    journal_mode=journal_mode,
                    tag=tag,
                    user_id=user_id,
                )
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
        elif mode == "cluster":
            cursor = await conn.execute(
                "SELECT value FROM daemon_state WHERE key = 'slurm_job_id'"
            )
            job_row = await cursor.fetchone()
            job_id = job_row[0] if job_row else None

        # Enqueue setup if the daemon is freshly launched or forced.
        if (not alive or force_setup) and setup:
            await conn.execute(
                "INSERT INTO calls (function, args, status) VALUES (?, ?, 'pending')",
                (".setup", json.dumps({"code": setup})),
            )
            await conn.commit()

        # Enqueue the actual call.
        cursor = await conn.execute(
            "INSERT INTO calls (function, args, status) VALUES (?, ?, 'pending')",
            (rfunction, json.dumps(args)),
        )
        await conn.commit()
        call_id = cursor.lastrowid

        # Poll for completion.
        deadline = time.monotonic() + _timeout
        last_job_check = float("-inf")
        job_check_interval = max(0.1, min(2.0, _poll_interval * 2))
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
            finished, value = _decode_call_outcome(status, error, result)
            if finished:
                return value

            if mode == "cluster":
                if job_id is None:
                    cursor = await conn.execute(
                        "SELECT value FROM daemon_state"
                        " WHERE key = 'slurm_job_id'"
                    )
                    job_row = await cursor.fetchone()
                    job_id = job_row[0] if job_row else None
                now = time.monotonic()
                if now - last_job_check >= job_check_interval:
                    last_job_check = now
                    if job_id is not None and not await slurm.job_alive(job_id):
                        # Re-read once in case the job committed done/error
                        # just before exiting.
                        cursor = await conn.execute(
                            "SELECT status, error, result FROM calls"
                            " WHERE id = ?",
                            (call_id,),
                        )
                        fresh = await cursor.fetchone()
                        if fresh is not None:
                            finished, value = _decode_call_outcome(*fresh)
                            if finished:
                                return value
                        state = await slurm.job_state(job_id)
                        error_msg = (
                            "Compute job ended"
                            f" (job_id={job_id}, state={state})"
                        )
                        await conn.execute(
                            "UPDATE calls SET status = 'error',"
                            " finished_at = datetime('now'),"
                            " error = ? WHERE id = ?",
                            (error_msg, call_id),
                        )
                        await conn.commit()
                        raise RuntimeError(error_msg)
            elif not await _daemon_alive(conn):
                # If the daemon died while our call is still pending/running,
                # mark it as error and raise.  Don't relaunch here — the next
                # call_rfunction invocation will handle that and re-run setup.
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
