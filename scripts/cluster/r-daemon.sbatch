#!/usr/bin/env bash
set -euo pipefail

# Positional arguments: <db_path> followed by any daemon.R flags.
# Slurm resource directives (partition, CPUs, memory, time) are passed to
# sbatch by agent/src/mcp_server/slurm.py from SC_SLURM_* environment values.

DAEMON_R="${SC_DAEMON_R_PATH:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)/agent/src/mcp_server/daemon.R}"

echo "[r-daemon.sbatch] host=$(hostname) job=${SLURM_JOB_ID:-none} db=${1:-}"
exec "${SC_RSCRIPT:-Rscript}" "$DAEMON_R" "$@"
