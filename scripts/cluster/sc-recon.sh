#!/usr/bin/env bash
# Probe the hub/login host and (optionally) a compute node for readiness.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=sc-env.sh
source "$SCRIPT_DIR/sc-env.sh"

COMPUTE_PROBE=0
for arg in "$@"; do
  case "$arg" in
    --compute) COMPUTE_PROBE=1 ;;
    *)
      echo "ERROR: unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

RSCRIPT_BIN="${SC_RSCRIPT:-Rscript}"
PYTHON_BIN="${SC_REMOTE_PYTHON:-python3}"

echo "== Host =="
echo "hostname: $(hostname)"
echo "whoami: $(whoami)"
if command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "python: $PYTHON_BIN ($(command -v "$PYTHON_BIN"))"
  "$PYTHON_BIN" --version 2>&1 || true
else
  echo "python: $PYTHON_BIN not found"
fi
if command -v "$RSCRIPT_BIN" >/dev/null 2>&1; then
  echo "rscript: $(command -v "$RSCRIPT_BIN")"
else
  echo "rscript: $RSCRIPT_BIN not found"
fi

if command -v sinfo >/dev/null 2>&1; then
  echo "== sinfo =="
  sinfo 2>&1 || true
fi
if command -v squeue >/dev/null 2>&1; then
  echo "== squeue =="
  squeue -u "$(whoami)" 2>&1 || true
fi

if [[ -n "${SC_PROBE_HOSTS:-}" ]]; then
  echo "== Probe hosts =="
  read -r -a PROBE_HOSTS <<< "${SC_PROBE_HOSTS//,/ }"
  if (( ${#PROBE_HOSTS[@]} > 0 )); then
    for host in "${PROBE_HOSTS[@]}"; do
      [[ -n "$host" ]] || continue
      target="$host"
      if [[ "$target" != http://* && "$target" != https://* ]]; then
        target="http://$target"
      fi
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$target" || echo "000")"
      echo "$host: HTTP $code"
    done
  fi
fi

probe_r_packages() {
  local rscript="$1"
  local pkg
  for pkg in ${SC_PROBE_R_PACKAGES//,/ }; do
    [[ -n "$pkg" ]] || continue
    if "$rscript" -e "quit(status = if (requireNamespace('$pkg', quietly = TRUE)) 0 else 1)" >/dev/null 2>&1; then
      echo "$pkg: OK"
    else
      echo "$pkg: MISSING"
    fi
  done
}

if [[ -n "${SC_PROBE_R_PACKAGES:-}" ]]; then
  echo "== R packages =="
  if command -v "$RSCRIPT_BIN" >/dev/null 2>&1; then
    probe_r_packages "$RSCRIPT_BIN"
  else
    echo "Rscript not found: $RSCRIPT_BIN"
  fi
fi

if [[ "$COMPUTE_PROBE" -eq 1 ]]; then
  require_env SC_SLURM_PROBE_PARTITION SC_SLURM_LOG_DIR
  if ! command -v sbatch >/dev/null 2>&1; then
    echo "ERROR: sbatch not found" >&2
    exit 1
  fi
  mkdir -p "$SC_SLURM_LOG_DIR"
  echo "== Compute-node probe =="

  probe_script="$SC_SLURM_LOG_DIR/compute-probe-$$.sh"
  probe_log_template="$SC_SLURM_LOG_DIR/compute-probe-%j.out"
  cat > "$probe_script" <<'PROBE'
#!/usr/bin/env bash
set -euo pipefail
echo "hostname: $(hostname)"
echo "SLURM_JOB_ID: ${SLURM_JOB_ID:-}"
RSCRIPT_BIN="${SC_RSCRIPT:-Rscript}"
if command -v "$RSCRIPT_BIN" >/dev/null 2>&1; then
  echo "rscript: $(command -v "$RSCRIPT_BIN")"
  "$RSCRIPT_BIN" --version 2>&1 || true
else
  echo "rscript: $RSCRIPT_BIN not found"
fi
if [[ -n "${SC_PROBE_R_PACKAGES:-}" ]]; then
  for pkg in ${SC_PROBE_R_PACKAGES//,/ }; do
    [[ -n "$pkg" ]] || continue
    if "$RSCRIPT_BIN" -e "quit(status = if (requireNamespace('$pkg', quietly = TRUE)) 0 else 1)" >/dev/null 2>&1; then
      echo "$pkg: OK"
    else
      echo "$pkg: MISSING"
    fi
  done
fi
PROBE
  chmod +x "$probe_script"

  sbatch_argv=(sbatch --parsable -J sc-compute-probe -o "$probe_log_template" -p "$SC_SLURM_PROBE_PARTITION")
  [[ -n "${SC_SLURM_CPUS:-}" ]] && sbatch_argv+=(-c "$SC_SLURM_CPUS")
  [[ -n "${SC_SLURM_MEM:-}" ]] && sbatch_argv+=(--mem "$SC_SLURM_MEM")
  [[ -n "${SC_SLURM_TIME:-}" ]] && sbatch_argv+=(-t "$SC_SLURM_TIME")
  if [[ -n "${SC_SLURM_EXTRA_ARGS:-}" ]]; then
    read -r -a EXTRA_ARGS <<< "$SC_SLURM_EXTRA_ARGS"
    if (( ${#EXTRA_ARGS[@]} > 0 )); then
      sbatch_argv+=("${EXTRA_ARGS[@]}")
    fi
  fi

  job_id="$("${sbatch_argv[@]}" "$probe_script" | cut -d';' -f1)"
  echo "probe_job_id: $job_id"
  probe_log="${probe_log_template//%j/$job_id}"

  for _ in $(seq 1 60); do
    if [[ -f "$probe_log" ]]; then
      state=""
      if command -v sacct >/dev/null 2>&1; then
        state="$(sacct -j "$job_id" -X -n -o State 2>/dev/null | head -n 1 | awk '{print $1}')"
      fi
      if [[ "$state" == "COMPLETED" || "$state" == "FAILED" || "$state" == "CANCELLED" || "$state" == "TIMEOUT" ]]; then
        break
      fi
      if ! squeue -h -j "$job_id" -o "%T" 2>/dev/null | grep -q .; then
        break
      fi
    fi
    sleep 2
  done

  if [[ -f "$probe_log" ]]; then
    cat "$probe_log"
  else
    echo "probe log not found: $probe_log"
  fi
  rm -f "$probe_script"
fi
