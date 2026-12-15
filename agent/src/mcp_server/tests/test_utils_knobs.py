"""Tests for R launcher knobs, daemon.R flags, relocated DBs, and daemon caps."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import socket
import sqlite3
from pathlib import Path

import aiosqlite
import pytest

from src.mcp_server import main, utils
from src.mcp_server.utils import call_rfunction, workdir

AGENT_DIR = Path(__file__).resolve().parents[3]
ANALYSIS_R = AGENT_DIR / "src" / "mcp_server" / "seurat" / "analysis.R"


class _FakeProc:
    def __init__(self):
        self.returncode = None
        self.pid = None


@pytest.fixture(autouse=True)
def _isolated_daemon_globals(monkeypatch):
    """Keep registry/procs per test and isolate daemon knob env vars."""
    monkeypatch.setattr(utils, "_DAEMON_REGISTRY", {}, raising=False)
    monkeypatch.setattr(utils, "_DAEMON_PROCS", set(), raising=False)
    for var in (
        "SC_RSCRIPT",
        "SC_DAEMON_DB_DIR",
        "SC_DAEMON_STOP_AFTER",
        "SC_MAX_DAEMONS",
        "SC_MAX_DAEMONS_PER_USER",
        "SC_MCP_COMPUTE_MODE",
    ):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def launch_capture(monkeypatch):
    """Capture argv passed to asyncio.create_subprocess_exec."""
    calls: list[list[str]] = []
    procs: list[_FakeProc] = []

    async def fake_exec(*cmd, **kwargs):
        proc = _FakeProc()
        calls.append(list(cmd))
        procs.append(proc)
        return proc

    monkeypatch.setattr(utils.asyncio, "create_subprocess_exec", fake_exec)
    return calls, procs


def test_analysis_r_has_no_scdbg_debug_write():
    assert "/tmp/scdbg.txt" not in ANALYSIS_R.read_text()


@pytest.mark.asyncio
async def test_sc_rscript_override_passed_to_launch_daemon(
    tmp_path, monkeypatch, launch_capture
):
    calls, _ = launch_capture
    monkeypatch.setenv("SC_RSCRIPT", "/opt/custom/Rscript")

    await utils._launch_daemon(str(tmp_path / "x.db"), tag="x", user_id="u")

    assert calls[0][0] == "/opt/custom/Rscript"


@pytest.mark.asyncio
async def test_sc_daemon_stop_after_forwarded(
    tmp_path, monkeypatch, launch_capture
):
    calls, _ = launch_capture
    monkeypatch.setenv("SC_DAEMON_STOP_AFTER", "1234")

    await utils._launch_daemon(str(tmp_path / "x.db"), tag="x", user_id="u")

    assert "--stop-after=1234" in calls[0]


@pytest.mark.asyncio
async def test_launch_daemon_passes_output_log_and_journal_flags(
    tmp_path, launch_capture
):
    calls, _ = launch_capture
    out_dir = tmp_path / "wdir" / "x-output"
    log_file = tmp_path / "wdir" / "x.log"

    await utils._launch_daemon(
        str(tmp_path / "dbs" / "x.db"),
        tag="x",
        user_id="u",
        stop_after=7,
        output_dir=str(out_dir),
        log_file=str(log_file),
        journal_mode="DELETE",
    )

    cmd = calls[0]
    assert f"--output-dir={out_dir}" in cmd
    assert f"--log-file={log_file}" in cmd
    assert "--journal-mode=DELETE" in cmd
    assert "--stop-after=7" in cmd


@pytest.mark.asyncio
async def test_daemon_db_path_relocates_and_report_finds_db(
    tmp_path, monkeypatch
):
    db_dir = tmp_path / "db-store"
    monkeypatch.setenv("SC_DAEMON_DB_DIR", str(db_dir))
    wdir = tmp_path / "session"
    wdir.mkdir()

    expected_name = (
        hashlib.sha256(str(wdir).encode()).hexdigest()[:16]
        + "_seurat_analysis.db"
    )
    db_path = utils.daemon_db_path(wdir, "seurat_analysis")
    assert db_path == db_dir / expected_name
    assert db_dir.is_dir()

    monkeypatch.delenv("SC_DAEMON_DB_DIR")
    assert utils.daemon_db_path(wdir, "seurat_analysis") == wdir / "seurat_analysis.db"
    monkeypatch.setenv("SC_DAEMON_DB_DIR", str(db_dir))

    conn = sqlite3.connect(db_path)
    conn.executescript(utils._SCHEMA_SQL)
    conn.execute(
        "INSERT INTO calls (function, args, status, result)"
        " VALUES ('make_plot', '{}', 'done', 'plot:///tmp/plot.png')"
    )
    conn.commit()
    conn.close()

    assert main._report_plot_call_ids(wdir) == [1]


@pytest.mark.asyncio
async def test_sc_daemon_db_dir_moves_db_but_keeps_output_and_log_in_wdir(
    session_id, tmp_path, monkeypatch
):
    db_dir = tmp_path / ".smart-cyto" / "dbstore"
    monkeypatch.setenv("SC_DAEMON_DB_DIR", str(db_dir))
    tag = "seurat_analysis"
    setup = (
        "library(ggplot2)\n"
        "make_plot <- function() ggplot(mtcars, aes(mpg, wt)) + geom_point()\n"
    )
    await call_rfunction(
        rfunction=".setup",
        args={"code": setup},
        tag=tag,
        session_id=session_id,
        _stop_after=5,
    )
    result = await call_rfunction(
        rfunction="make_plot",
        args={},
        tag=tag,
        session_id=session_id,
        _stop_after=5,
    )

    wdir = await workdir(session_id)
    relocated = utils.daemon_db_path(wdir, tag)
    assert relocated.parent == db_dir
    assert relocated.exists()
    assert not (wdir / f"{tag}.db").exists()
    assert (wdir / f"{tag}.log").exists()
    assert isinstance(result, str) and result.startswith(
        f"plot://{wdir / (tag + '-output')}/"
    )
    assert Path(result.removeprefix("plot://")).exists()
    assert main._report_plot_call_ids(wdir) == [2]


@pytest.mark.asyncio
async def test_max_daemons_refuses_new_launch_until_exited(
    tmp_path, monkeypatch, launch_capture
):
    _, procs = launch_capture
    monkeypatch.setenv("SC_MAX_DAEMONS", "1")

    await utils._launch_daemon(str(tmp_path / "a.db"), tag="a", user_id="u1")
    assert utils.active_daemon_counts() == (1, 1)

    with pytest.raises(
        RuntimeError, match=r"Daemon limit reached \(SC_MAX_DAEMONS=1\)"
    ):
        await utils._launch_daemon(str(tmp_path / "b.db"), tag="b", user_id="u2")

    procs[0].returncode = 0
    assert utils.active_daemon_counts() == (0, 0)

    await utils._launch_daemon(str(tmp_path / "c.db"), tag="c", user_id="u2")
    assert utils.active_daemon_counts() == (1, 1)


@pytest.mark.asyncio
async def test_max_daemons_per_user_refuses_same_user_allows_other(
    tmp_path, monkeypatch, launch_capture
):
    monkeypatch.setenv("SC_MAX_DAEMONS_PER_USER", "1")

    await utils._launch_daemon(str(tmp_path / "a.db"), tag="a", user_id="alice")
    with pytest.raises(
        RuntimeError,
        match=r"Per-user daemon limit reached \(SC_MAX_DAEMONS_PER_USER=1\)",
    ):
        await utils._launch_daemon(
            str(tmp_path / "b.db"), tag="b", user_id="alice"
        )

    await utils._launch_daemon(str(tmp_path / "c.db"), tag="c", user_id="bob")
    assert utils.active_daemon_counts() == (2, 2)


async def _poll_one(db_path: Path, sql: str, params: tuple = ()):
    conn = await aiosqlite.connect(str(db_path))
    try:
        cursor = await conn.execute(sql, params)
        return await cursor.fetchone()
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_real_daemon_delete_journal_output_log_and_hostname(tmp_path):
    base = tmp_path / ".smart-cyto" / "direct"
    db_path = base / "daemon.db"
    out_dir = base / "daemon-output"
    log_file = base / "daemon.log"
    db_path.parent.mkdir(parents=True)
    conn = await utils._init_db(str(db_path), journal_mode="WAL")
    await conn.close()

    proc = await utils._launch_daemon(
        str(db_path),
        rscript=shutil.which("Rscript") or "Rscript",
        stop_after=5,
        output_dir=str(out_dir),
        log_file=str(log_file),
        journal_mode="DELETE",
        tag="direct",
        user_id="test-user",
    )
    try:
        deadline = asyncio.get_event_loop().time() + 30
        pid_row = None
        while asyncio.get_event_loop().time() < deadline:
            pid_row = await _poll_one(
                db_path, "SELECT value FROM daemon_state WHERE key = 'pid'"
            )
            if pid_row:
                break
            await asyncio.sleep(0.2)
        assert pid_row, "daemon did not register its pid"

        assert log_file.exists()
        assert "Daemon starting" in log_file.read_text()

        mode_row = await _poll_one(db_path, "PRAGMA journal_mode")
        assert mode_row[0].lower() == "delete"

        host_row = await _poll_one(
            db_path, "SELECT value FROM daemon_state WHERE key = 'hostname'"
        )
        assert host_row and host_row[0] == socket.gethostname()

        conn = await aiosqlite.connect(str(db_path))
        await conn.execute(
            "INSERT INTO calls (function, args, status) VALUES (?, ?, 'pending')",
            (
                ".setup",
                json.dumps({"code": "double_it <- function(x) x * 2"}),
            ),
        )
        await conn.execute(
            "INSERT INTO calls (function, args, status) VALUES (?, ?, 'pending')",
            ("double_it", json.dumps({"x": 21})),
        )
        await conn.commit()
        await conn.close()

        deadline = asyncio.get_event_loop().time() + 30
        row = None
        while asyncio.get_event_loop().time() < deadline:
            row = await _poll_one(
                db_path,
                "SELECT status, result FROM calls"
                " WHERE function = 'double_it' ORDER BY id DESC LIMIT 1",
            )
            if row and row[0] in ("done", "error"):
                break
            await asyncio.sleep(0.2)
        assert row and row[0] == "done", f"unexpected call row: {row}"
        assert json.loads(row[1]) == 42
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
