# Shared Hub & Slurm

When running Smart-Cyto across a workstation and a shared server or HPC cluster, the **MCP Hub** (`python -m src.mcp_hub`) hosts all six FastMCP servers on a single HTTP origin and dispatches per-session R daemons either locally on the hub host or as Slurm jobs.

## Trust boundary: `.env` vs `.mcp.env`

`agent/src/config.py` strictly loads **one** role-specific env file without overriding live environment variables:

| Process role | Detection rule | Default env file | Explicit override |
|--------------|----------------|------------------|-------------------|
| Workstation / Agent | Default (neither condition below) | `.env` (from repo root) | `SC_ENV_FILE` |
| MCP Hub / Server / Token CLI | `__MCP_SERVER=1` or non-empty `SC_MCP_ENV_FILE` | `.mcp.env` (from repo root) | `SC_MCP_ENV_FILE` |

Rules enforced by `.env.example` and `.mcp.env.example`:

- Keep LLM keys (`SC_LLM_*`), frontend settings, and client credentials (`SC_MCP_SERVER`, `SC_MCP_TOKEN`) in `.env`.
- Keep hub bind host/port, compute mode, Slurm resource flags, daemon caps, and hub `SC_INTERNAL_TOKEN` in `.mcp.env` on the hub host (`chmod 600 .mcp.env`).
- Never copy `.mcp.env` to a workstation and never commit either file to Git.
- If `SC_MCP_COMPUTE_MODE=cluster` is set on an agent process while `SC_MCP_SERVER` is empty, `config.py` logs a warning and ignores it — an empty `SC_MCP_SERVER` always spawns local STDIO MCP subprocesses.

## Compute placement: `local` vs `cluster`

Set `SC_MCP_COMPUTE_MODE` in `.mcp.env`:

| Value | Behavior | SQLite journal mode |
|-------|----------|---------------------|
| `local` *(default)* | Spawns R daemons (`daemon.R`) directly on the hub host using `SC_RSCRIPT` (default: `Rscript` from `PATH`). | `WAL` |
| `cluster` | Submits each session's R daemon as a Slurm job via `scripts/cluster/r-daemon.sbatch` and monitors job state with `squeue`/`sacct`/`scancel`. | `DELETE` (shared-filesystem safe) |

## Slurm configuration (`SC_SLURM_*`)

Used only when `SC_MCP_COMPUTE_MODE=cluster`. All site-specific flags are omitted from the `sbatch` command unless their environment variable is set (`agent/src/mcp_server/slurm.py`):

| Variable | Default | `sbatch` / behavior |
|----------|---------|---------------------|
| `SC_SLURM_JOB_NAME` | `sc-r-daemon` | `-J <name>` |
| `SC_SLURM_PARTITION` | *(omitted)* | `-p <partition>` |
| `SC_SLURM_PROBE_PARTITION` | *(unset)* | Partition used by `scripts/cluster/sc-recon.sh` compute probes |
| `SC_SLURM_CPUS` | *(omitted)* | `-c <cpus>` |
| `SC_SLURM_MEM` | *(omitted)* | `--mem <mem>` |
| `SC_SLURM_TIME` | *(omitted)* | `-t <time>` |
| `SC_SLURM_LOG_DIR` | `<session_workdir>/slurm-logs` | Directory for `r-daemon-%j.out` job logs |
| `SC_SLURM_EXTRA_ARGS` | *(omitted)* | Extra shell-quoted `sbatch` flags parsed with `shlex.split` |
| `SC_SLURM_START_TIMEOUT` | `300` | Seconds to wait for the submitted daemon to register its PID |
| `SC_SLURM_SBATCH_BIN` | `sbatch` | Path/name of `sbatch` |
| `SC_SLURM_SQUEUE_BIN` | `squeue` | Path/name of `squeue` |
| `SC_SLURM_SACCT_BIN` | `sacct` | Path/name of `sacct` |
| `SC_SLURM_SCANCEL_BIN` | `scancel` | Path/name of `scancel` |

The hub automatically passes `SC_DAEMON_R_PATH` (pointing to `agent/src/mcp_server/daemon.R`) and forwards `SC_RSCRIPT` when set.

## R daemon queue, lifetime, and concurrency caps

| Variable | Default | Purpose |
|----------|---------|---------|
| `SC_DAEMON_DB_DIR` | *(session workdir)* | Relocates daemon SQLite IPC database files to a separate directory while plots and logs remain in the session workdir |
| `SC_DAEMON_STOP_AFTER` | *(daemon.R default: `3600`)* | Idle timeout in seconds before an R daemon exits on its own |
| `SC_MAX_DAEMONS` | *(unlimited)* | Maximum concurrent R daemons across the hub |
| `SC_MAX_DAEMONS_PER_USER` | *(unlimited)* | Maximum concurrent R daemons per user account |
| `SC_HUB_IDLE_MINUTES` | `30` | Idle window (minutes) after which the hub's background reaper cancels idle Slurm cluster daemons (runs when `SC_MCP_COMPUTE_MODE=cluster` and value `> 0`) |

## Helper scripts in `scripts/cluster/`

| Script | Purpose |
|--------|---------|
| `sc-env.sh` | Shared env-loading helper for cluster scripts |
| `sc-mcp.sh` | Manages the hub process on the cluster host (`hub.pid`, `hub.log`, token commands) using `SC_REMOTE_*` layout overrides |
| `sc-mcp-job.sh` | Slurm-compatible runner that launches `python -m src.mcp_hub` using `SC_MCP_BIND_HOST`, `SC_MCP_BIND_PORT`, `SC_REMOTE_PYTHON`, `SC_REMOTE_AGENT_DIR` |
| `r-daemon.sbatch` | Slurm batch script launched by `slurm.py` to execute `daemon.R` on a compute node |
| `sc-recon.sh` | Environment probe checking hosts (`SC_PROBE_HOSTS`), R packages (`SC_PROBE_R_PACKAGES`), and optional compute-node probe jobs (`SC_SLURM_PROBE_PARTITION`, `SC_SLURM_LOG_DIR`) |

### Cluster probe variables

| Variable | Purpose |
|----------|---------|
| `SC_PROBE_HOSTS` | Comma- or space-separated host list checked by `scripts/cluster/sc-recon.sh` |
| `SC_PROBE_R_PACKAGES` | Comma-separated R package names verified on login and compute nodes by `scripts/cluster/sc-recon.sh` |

## SSH tunnel forwarding & `SC_MCP_ALLOWED_HOSTS`

To keep the hub bound to loopback on the remote host while connecting from a local workstation agent:

```bash
ssh -N -L 127.0.0.1:8900:127.0.0.1:8900 <user>@<hub-host>
```

Then configure the workstation `.env`:

```dotenv
SC_MCP_SERVER=http://127.0.0.1:8900
SC_MCP_TOKEN=sc_your_issued_token
```

DNS-rebinding protection behavior in `agent/src/mcp_server/hub.py`:

- If `SC_MCP_ALLOWED_HOSTS` is set, protection is **enabled** and only the comma-separated host patterns listed are allowed.
- If `SC_MCP_ALLOWED_HOSTS` is unset and the hub binds to loopback (`127.0.0.1`, `localhost`, `::1`), protection is enabled allowing `127.0.0.1:*`, `localhost:*`, and `[::1]:*`.
- If `SC_MCP_ALLOWED_HOSTS` is unset and the hub binds to a non-loopback address (such as `0.0.0.0` in a container), protection is disabled — set `SC_MCP_ALLOWED_HOSTS` explicitly whenever exposing the hub behind a proxy or tunnel.
