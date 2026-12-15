"""Slurm backend for R daemons used when SC_MCP_COMPUTE_MODE=cluster.

All site-specific Slurm settings come from SC_SLURM_* environment variables;
nothing is defaulted to a particular cluster.
"""

from __future__ import annotations

import asyncio
import os
import shlex
import shutil
from pathlib import Path

_ALIVE_STATES = {
    "PENDING",
    "CONFIGURING",
    "RUNNING",
    "COMPLETING",
    "STAGE_OUT",
}


def _slurm_bin(env_var: str, default: str) -> str:
    return os.environ.get(env_var, "").strip() or default


def start_timeout() -> float:
    raw = os.environ.get("SC_SLURM_START_TIMEOUT", "").strip()
    return float(raw) if raw else 300.0


def r_daemon_sbatch_path() -> Path:
    return Path(__file__).resolve().parents[3] / "scripts" / "cluster" / "r-daemon.sbatch"


def job_log_path(job_id: str, log_dir: Path) -> Path:
    return log_dir / f"r-daemon-{job_id}.out"


def build_sbatch_argv(
    db_path: str,
    *,
    log_dir: Path,
    output_dir: str | None = None,
    log_file: str | None = None,
    stop_after: int | None = None,
    journal_mode: str = "DELETE",
) -> list[str]:
    sbatch_bin = _slurm_bin("SC_SLURM_SBATCH_BIN", "sbatch")
    job_name = _slurm_bin("SC_SLURM_JOB_NAME", "sc-r-daemon")
    argv = [
        sbatch_bin,
        "--parsable",
        "-J",
        job_name,
        "-o",
        str(log_dir / "r-daemon-%j.out"),
    ]
    partition = os.environ.get("SC_SLURM_PARTITION", "").strip()
    if partition:
        argv += ["-p", partition]
    cpus = os.environ.get("SC_SLURM_CPUS", "").strip()
    if cpus:
        argv += ["-c", cpus]
    mem = os.environ.get("SC_SLURM_MEM", "").strip()
    if mem:
        argv += ["--mem", mem]
    time_limit = os.environ.get("SC_SLURM_TIME", "").strip()
    if time_limit:
        argv += ["-t", time_limit]
    extra = os.environ.get("SC_SLURM_EXTRA_ARGS", "").strip()
    if extra:
        argv += shlex.split(extra)
    argv += [
        str(r_daemon_sbatch_path()),
        db_path,
        f"--journal-mode={journal_mode}",
    ]
    if output_dir is not None:
        argv.append(f"--output-dir={output_dir}")
    if log_file is not None:
        argv.append(f"--log-file={log_file}")
    if stop_after is not None:
        argv.append(f"--stop-after={stop_after}")
    return argv


async def submit_daemon(
    db_path: str,
    *,
    log_dir: Path,
    output_dir: str | None = None,
    log_file: str | None = None,
    stop_after: int | None = None,
    journal_mode: str = "DELETE",
) -> str:
    """Submit the R daemon as a Slurm job and return its job id."""
    log_dir.mkdir(parents=True, exist_ok=True)
    sbatch_bin = _slurm_bin("SC_SLURM_SBATCH_BIN", "sbatch")
    if shutil.which(sbatch_bin) is None:
        raise RuntimeError(f"Slurm submit binary not found: {sbatch_bin}")

    argv = build_sbatch_argv(
        db_path,
        log_dir=log_dir,
        output_dir=output_dir,
        log_file=log_file,
        stop_after=stop_after,
        journal_mode=journal_mode,
    )
    env = os.environ.copy()
    rscript = os.environ.get("SC_RSCRIPT", "").strip()
    if rscript:
        env["SC_RSCRIPT"] = rscript
    env["SC_DAEMON_R_PATH"] = str(Path(__file__).resolve().parent / "daemon.R")

    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except OSError as exc:
        raise RuntimeError(f"Slurm submit binary not found: {sbatch_bin}") from exc
    out, err = await proc.communicate()
    stdout = out.decode(errors="replace")
    stderr = err.decode(errors="replace").strip()
    if proc.returncode != 0:
        raise RuntimeError(f"sbatch failed (exit {proc.returncode}): {stderr}")
    job_id = stdout.strip().split(";")[0].strip()
    if not job_id:
        raise RuntimeError(f"sbatch did not return a job id: {stderr}")
    return job_id


async def _run_capture(binary: str, *args: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        return ""
    out, _ = await proc.communicate()
    if proc.returncode != 0:
        return ""
    return out.decode(errors="replace")


def _first_state_token(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped.split()[0].upper()
    return None


async def job_state(job_id: str) -> str | None:
    squeue = _slurm_bin("SC_SLURM_SQUEUE_BIN", "squeue")
    state = _first_state_token(
        await _run_capture(squeue, "-h", "-j", str(job_id), "-o", "%T")
    )
    if state:
        return state
    sacct = _slurm_bin("SC_SLURM_SACCT_BIN", "sacct")
    return _first_state_token(
        await _run_capture(sacct, "-j", str(job_id), "-X", "-n", "-o", "State")
    )


async def job_alive(job_id: str) -> bool:
    state = await job_state(job_id)
    return state in _ALIVE_STATES


async def cancel_job(job_id: str) -> bool:
    binary = _slurm_bin("SC_SLURM_SCANCEL_BIN", "scancel")
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            str(job_id),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return False
    await proc.wait()
    return proc.returncode == 0


def read_job_log_tail(job_id: str, log_dir: Path, lines: int = 20) -> str:
    try:
        text = job_log_path(job_id, log_dir).read_text(errors="replace")
    except OSError:
        return ""
    if lines <= 0:
        return ""
    return "\n".join(text.splitlines()[-lines:])
