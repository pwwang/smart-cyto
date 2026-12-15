"""Tests for the Slurm R-daemon backend and cluster compute mode wiring."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import pytest

from src.mcp_server import slurm, utils
from src.mcp_server.utils import call_rfunction, workdir

REPO_ROOT = Path(__file__).resolve().parents[4]
SLURM_ENV_VARS = (
    "SC_MCP_COMPUTE_MODE",
    "SC_SLURM_JOB_NAME",
    "SC_SLURM_PARTITION",
    "SC_SLURM_CPUS",
    "SC_SLURM_MEM",
    "SC_SLURM_TIME",
    "SC_SLURM_LOG_DIR",
    "SC_SLURM_EXTRA_ARGS",
    "SC_SLURM_START_TIMEOUT",
    "SC_SLURM_SBATCH_BIN",
    "SC_SLURM_SQUEUE_BIN",
    "SC_SLURM_SACCT_BIN",
    "SC_SLURM_SCANCEL_BIN",
    "SC_RSCRIPT",
    "SC_DAEMON_R_PATH",
    "SC_DAEMON_DB_DIR",
    "SC_DAEMON_STOP_AFTER",
    "SC_MAX_DAEMONS",
    "SC_MAX_DAEMONS_PER_USER",
)


@pytest.fixture(autouse=True)
def _clean_slurm_env(monkeypatch):
    for var in SLURM_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(utils, "_DAEMON_REGISTRY", {}, raising=False)
    monkeypatch.setattr(utils, "_DAEMON_PROCS", set(), raising=False)


def _write_exe(path: Path, body: str) -> Path:
    path.write_text(body)
    path.chmod(0o755)
    return path


@pytest.fixture
def fake_slurm_bin(tmp_path, monkeypatch):
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    state_dir = tmp_path / "fake_slurm_state"
    state_dir.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_SLURM_STATE", str(state_dir))
    monkeypatch.setenv("FAKE_SLURM_JOB_ID", "4321")

    _write_exe(
        bin_dir / "sbatch",
        r"""#!/usr/bin/env bash
set -euo pipefail
state_dir="${FAKE_SLURM_STATE:?}"
mkdir -p "$state_dir"
printf '%s\n' "$@" > "$state_dir/sbatch_args.txt"
printf '%s\n' "$*" >> "$state_dir/sbatch_calls"
{
  echo "SC_RSCRIPT=${SC_RSCRIPT:-}"
  echo "SC_DAEMON_R_PATH=${SC_DAEMON_R_PATH:-}"
} > "$state_dir/sbatch_env"

args=("$@")
out_template=""
script=""
script_args=()
for ((i=0; i<${#args[@]}; i++)); do
  if [[ "${args[$i]}" == "-o" ]]; then
    out_template="${args[$((i+1))]}"
    i=$((i+1))
  elif [[ "${args[$i]}" == *.sbatch ]]; then
    script="${args[$i]}"
    script_args=("${args[@]:$((i+1))}")
    break
  fi
done

if [[ -n "${FAKE_SLURM_FAIL_SUBMIT:-}" ]]; then
  echo "sbatch: error: ${FAKE_SLURM_FAIL_SUBMIT}" >&2
  exit 1
fi

job_id="${FAKE_SLURM_JOB_ID:-4321}"
if [[ "${FAKE_SLURM_SPAWN:-1}" == "1" ]]; then
  log_path="${out_template//%j/$job_id}"
  mkdir -p "$(dirname "$log_path")"
  SLURM_JOB_ID="$job_id" nohup bash "$script" "${script_args[@]}" >"$log_path" 2>&1 < /dev/null &
  echo $! > "$state_dir/daemon_pid"
fi
echo "$job_id;fake"
""",
    )
    _write_exe(
        bin_dir / "squeue",
        r"""#!/usr/bin/env bash
set -euo pipefail
state_dir="${FAKE_SLURM_STATE:?}"
if [[ -f "$state_dir/state" ]]; then
  cat "$state_dir/state"
  exit 0
fi
pid_file="$state_dir/daemon_pid"
if [[ -f "$pid_file" ]] && kill -0 "$(cat "$pid_file")" 2>/dev/null; then
  echo "RUNNING"
else
  echo "COMPLETED"
fi
""",
    )
    _write_exe(
        bin_dir / "sacct",
        r"""#!/usr/bin/env bash
set -euo pipefail
state_dir="${FAKE_SLURM_STATE:?}"
if [[ -f "$state_dir/state" ]]; then
  cat "$state_dir/state"
  exit 0
fi
echo "COMPLETED"
""",
    )
    _write_exe(
        bin_dir / "scancel",
        r"""#!/usr/bin/env bash
set -euo pipefail
state_dir="${FAKE_SLURM_STATE:?}"
echo "${1:-}" > "$state_dir/cancelled"
if [[ -f "$state_dir/daemon_pid" ]]; then
  kill "$(cat "$state_dir/daemon_pid")" 2>/dev/null || true
fi
""",
    )
    return SimpleNamespace(bin_dir=bin_dir, state_dir=state_dir)


def test_sbatch_argv_zero_defaults_when_slurm_env_unset(tmp_path):
    assert slurm.r_daemon_sbatch_path() == (
        REPO_ROOT / "scripts" / "cluster" / "r-daemon.sbatch"
    )
    argv = slurm.build_sbatch_argv("/w/db.db", log_dir=tmp_path / "logs")
    assert argv == [
        "sbatch",
        "--parsable",
        "-J",
        "sc-r-daemon",
        "-o",
        str(tmp_path / "logs" / "r-daemon-%j.out"),
        str(REPO_ROOT / "scripts" / "cluster" / "r-daemon.sbatch"),
        "/w/db.db",
        "--journal-mode=DELETE",
    ]


def test_build_sbatch_argv_uses_all_slurm_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SC_SLURM_JOB_NAME", "custom-job")
    monkeypatch.setenv("SC_SLURM_PARTITION", "part-x")
    monkeypatch.setenv("SC_SLURM_CPUS", "8")
    monkeypatch.setenv("SC_SLURM_MEM", "16G")
    monkeypatch.setenv("SC_SLURM_TIME", "02:00:00")
    monkeypatch.setenv("SC_SLURM_EXTRA_ARGS", "--account acct --mail-type=END")
    monkeypatch.setenv("SC_SLURM_SBATCH_BIN", "/fake/sbatch")

    argv = slurm.build_sbatch_argv(
        "/w/db.db",
        log_dir=tmp_path / "logs",
        output_dir="/w/out",
        log_file="/w/log",
        stop_after=300,
        journal_mode="DELETE",
    )
    assert argv == [
        "/fake/sbatch",
        "--parsable",
        "-J",
        "custom-job",
        "-o",
        str(tmp_path / "logs" / "r-daemon-%j.out"),
        "-p",
        "part-x",
        "-c",
        "8",
        "--mem",
        "16G",
        "-t",
        "02:00:00",
        "--account",
        "acct",
        "--mail-type=END",
        str(REPO_ROOT / "scripts" / "cluster" / "r-daemon.sbatch"),
        "/w/db.db",
        "--journal-mode=DELETE",
        "--output-dir=/w/out",
        "--log-file=/w/log",
        "--stop-after=300",
    ]


@pytest.mark.asyncio
async def test_submit_daemon_missing_sbatch_raises_clear_error(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(
        "PATH", f"{tmp_path / 'empty-bin'}{os.pathsep}/usr/bin:/bin"
    )
    monkeypatch.setenv("SC_SLURM_SBATCH_BIN", "no-such-sbatch-xyz")

    with pytest.raises(
        RuntimeError, match="Slurm submit binary not found: no-such-sbatch-xyz"
    ):
        await slurm.submit_daemon(
            str(tmp_path / "db.db"), log_dir=tmp_path / "logs"
        )


@pytest.mark.asyncio
async def test_submit_daemon_passes_env_and_args(
    tmp_path, monkeypatch, fake_slurm_bin
):
    state_dir = fake_slurm_bin.state_dir
    monkeypatch.setenv("FAKE_SLURM_SPAWN", "0")
    monkeypatch.setenv("SC_RSCRIPT", "/custom/Rscript")
    monkeypatch.setenv("SC_SLURM_JOB_NAME", "job-name")

    log_dir = tmp_path / "logs"
    job_id = await slurm.submit_daemon(
        str(tmp_path / "db.db"),
        log_dir=log_dir,
        output_dir="/w/out",
        log_file="/w/log",
        stop_after=60,
        journal_mode="DELETE",
    )

    assert job_id == "4321"
    assert log_dir.is_dir()
    calls = (state_dir / "sbatch_calls").read_text()
    assert "--journal-mode=DELETE" in calls
    assert "--output-dir=/w/out" in calls
    assert "--log-file=/w/log" in calls
    assert "--stop-after=60" in calls
    env_text = (state_dir / "sbatch_env").read_text()
    assert "SC_RSCRIPT=/custom/Rscript" in env_text
    assert (
        f"SC_DAEMON_R_PATH={REPO_ROOT / 'agent' / 'src' / 'mcp_server' / 'daemon.R'}"
        in env_text
    )


@pytest.mark.asyncio
async def test_submit_daemon_nonzero_exit_includes_stderr(
    tmp_path, monkeypatch, fake_slurm_bin
):
    monkeypatch.setenv("FAKE_SLURM_SPAWN", "0")
    monkeypatch.setenv("FAKE_SLURM_FAIL_SUBMIT", "queue unavailable")

    with pytest.raises(RuntimeError, match="queue unavailable"):
        await slurm.submit_daemon(
            str(tmp_path / "db.db"), log_dir=tmp_path / "logs"
        )


@pytest.mark.asyncio
async def test_local_mode_never_invokes_sbatch(
    session_id, fake_slurm_bin
):
    state_dir = fake_slurm_bin.state_dir

    await call_rfunction(
        rfunction=".setup",
        args={"code": "local_only <- function() 1"},
        tag="local_only",
        session_id=session_id,
        _stop_after=5,
    )

    assert not (state_dir / "sbatch_calls").exists()


@pytest.mark.asyncio
async def test_cluster_mode_end_to_end_and_job_reuse(
    session_id, tmp_path, monkeypatch, fake_slurm_bin
):
    state_dir = fake_slurm_bin.state_dir
    log_dir = tmp_path / "slurm_logs"
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "cluster")
    monkeypatch.setenv("SC_SLURM_LOG_DIR", str(log_dir))
    monkeypatch.setenv("SC_SLURM_PARTITION", "p-test")
    monkeypatch.setenv("SC_SLURM_CPUS", "2")
    monkeypatch.setenv("SC_SLURM_MEM", "1G")
    monkeypatch.setenv("SC_SLURM_TIME", "00:10:00")
    tag = "seurat_analysis"

    setup_result = await call_rfunction(
        rfunction=".setup",
        args={"code": "double_it <- function(x) x * 2"},
        tag=tag,
        session_id=session_id,
        _stop_after=5,
    )
    assert setup_result is None
    result = await call_rfunction(
        rfunction="double_it",
        args={"x": 21},
        tag=tag,
        session_id=session_id,
        _stop_after=5,
    )
    assert result == 42

    wdir = await workdir(session_id)
    db_path = wdir / f"{tag}.db"
    assert db_path.exists()
    conn = await aiosqlite.connect(str(db_path))
    try:
        cursor = await conn.execute(
            "SELECT value FROM daemon_state WHERE key = 'slurm_job_id'"
        )
        row = await cursor.fetchone()
        assert row and row[0] == "4321"
        cursor = await conn.execute("PRAGMA journal_mode")
        mode_row = await cursor.fetchone()
        assert mode_row[0].lower() == "delete"
    finally:
        await conn.close()

    calls = (state_dir / "sbatch_calls").read_text().strip().splitlines()
    assert len(calls) == 1
    call_line = calls[0]
    assert "-p p-test" in call_line
    assert "-c 2" in call_line
    assert "--mem 1G" in call_line
    assert "-t 00:10:00" in call_line
    assert f"--output-dir={wdir / f'{tag}-output'}" in call_line
    assert f"--log-file={wdir / f'{tag}.log'}" in call_line

    log_file = log_dir / "r-daemon-4321.out"
    assert log_file.exists()
    log_text = log_file.read_text()
    assert "[r-daemon.sbatch]" in log_text
    assert "job=4321" in log_text
    assert "[r-daemon.sbatch]" in slurm.read_job_log_tail("4321", log_dir)

    assert await slurm.cancel_job("4321") is True
    assert (state_dir / "cancelled").read_text().strip() == "4321"


@pytest.mark.asyncio
async def test_dead_cluster_daemons_are_pruned_from_counts(monkeypatch):
    utils._DAEMON_REGISTRY.update(
        {
            "a.db": {
                "proc": None,
                "user_id": "u1",
                "slurm_job_id": "101",
                "tag": "t",
            },
            "b.db": {
                "proc": None,
                "user_id": "u1",
                "slurm_job_id": "102",
                "tag": "t",
            },
        }
    )

    async def fake_job_alive(job_id):
        return job_id == "102"

    monkeypatch.setattr(utils.slurm, "job_alive", fake_job_alive)
    assert await utils.active_daemon_counts_async() == (1, 1)
    assert list(utils._DAEMON_REGISTRY) == ["b.db"]


@pytest.mark.asyncio
async def test_per_user_limit_frees_after_cluster_job_ends(monkeypatch):
    monkeypatch.setenv("SC_MAX_DAEMONS_PER_USER", "1")
    utils._DAEMON_REGISTRY["a.db"] = {
        "proc": None,
        "user_id": "u1",
        "slurm_job_id": "101",
        "tag": "t",
    }

    async def dead(job_id):
        return False

    monkeypatch.setattr(utils.slurm, "job_alive", dead)
    await utils._enforce_daemon_limits("u1")
    assert utils._DAEMON_REGISTRY == {}

    async def alive(job_id):
        return True

    monkeypatch.setattr(utils.slurm, "job_alive", alive)
    utils._DAEMON_REGISTRY["b.db"] = {
        "proc": None,
        "user_id": "u1",
        "slurm_job_id": "102",
        "tag": "t",
    }
    with pytest.raises(RuntimeError, match="SC_MAX_DAEMONS_PER_USER"):
        await utils._enforce_daemon_limits("u1")


@pytest.mark.asyncio
async def test_cluster_mode_job_ended_mid_call_marks_error(
    session_id, monkeypatch, fake_slurm_bin
):
    state_dir = fake_slurm_bin.state_dir
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "cluster")
    (state_dir / "state").write_text("RUNNING\n")
    wdir = await workdir(session_id)
    tag = "mid_fail"
    db_path = wdir / f"{tag}.db"

    conn = await utils._init_db(str(db_path), journal_mode="DELETE")
    await conn.execute(
        "INSERT OR REPLACE INTO daemon_state (key, value)"
        " VALUES ('pid', '999999999')"
    )
    await conn.execute(
        "INSERT OR REPLACE INTO daemon_state (key, value)"
        " VALUES ('slurm_job_id', '777')"
    )
    await conn.commit()
    await conn.close()

    task = asyncio.create_task(
        call_rfunction(
            rfunction="never_runs",
            args={},
            tag=tag,
            session_id=session_id,
            _timeout=10,
            _poll_interval=0.05,
        )
    )
    deadline = time.monotonic() + 5
    pending = False
    while time.monotonic() < deadline:
        q = await aiosqlite.connect(str(db_path))
        try:
            cursor = await q.execute(
                "SELECT COUNT(*) FROM calls WHERE function = 'never_runs'"
            )
            count = (await cursor.fetchone())[0]
        finally:
            await q.close()
        if count:
            pending = True
            break
        await asyncio.sleep(0.02)
    assert pending, "call was never enqueued while job appeared alive"

    (state_dir / "state").write_text("FAILED\n")
    with pytest.raises(
        RuntimeError, match=r"Compute job ended \(job_id=777, state=FAILED\)"
    ):
        await task

    assert not (state_dir / "sbatch_calls").exists()
    q = await aiosqlite.connect(str(db_path))
    try:
        cursor = await q.execute(
            "SELECT status, error FROM calls WHERE function = 'never_runs'"
        )
        row = await cursor.fetchone()
        assert row == (
            "error",
            "Compute job ended (job_id=777, state=FAILED)",
        )
    finally:
        await q.close()
