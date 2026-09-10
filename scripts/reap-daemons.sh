#!/bin/bash
# Kill idle R daemons (daemon.R) left behind by test runs or long sessions.
#
# Each daemon holds its loaded Seurat object resident (~1 GB) for up to
# --stop-after seconds of idle time (default 3600), so a few abandoned ones
# are enough to OOM the machine. See CLAUDE.md, "Memory-efficient R daemon".
#
# Usage:
#   scripts/reap-daemons.sh                 # list all, kill those idle > 10 min
#   scripts/reap-daemons.sh --idle-min=30   # change the idle threshold
#   scripts/reap-daemons.sh --dry-run       # list only, kill nothing
#   scripts/reap-daemons.sh --all           # kill every daemon found
#
# A daemon whose calls table has a pending/running row is never killed, in
# any mode — that is a job in flight, and killing it loses work. Idle time is
# read from the daemon's own heartbeat, which it refreshes between calls.
set -euo pipefail

exec python3 - "$@" <<'PY'
import glob, os, re, signal, sqlite3, sys, time

DAEMON = re.compile(r"(^|/)daemon\.R$")
idle_min, dry_run, kill_all = 10.0, False, False
for arg in sys.argv[1:]:
    if arg.startswith("--idle-min="):
        idle_min = float(arg.split("=", 1)[1])
    elif arg == "--dry-run":
        dry_run = True
    elif arg == "--all":
        kill_all = True
    else:
        sys.exit(f"unknown option: {arg}")

def cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return fh.read().decode("utf8", "replace").split("\0")
    except OSError:
        return []

def rss_kb(pid):
    try:
        with open(f"/proc/{pid}/status") as fh:
            for line in fh:
                if line.startswith("VmRSS"):
                    return int(line.split()[1])
    except OSError:
        pass
    return 0

def uptime_s(pid):
    """Seconds since the process started (/proc/stat btime + starttime ticks)."""
    try:
        with open(f"/proc/{pid}/stat") as fh:
            start = int(fh.read().rsplit(")", 1)[1].split()[19])
        with open("/proc/stat") as fh:
            btime = next(int(l.split()[1]) for l in fh if l.startswith("btime"))
    except (OSError, StopIteration, IndexError, ValueError):
        return 0.0
    return time.time() - (btime + start / os.sysconf("SC_CLK_TCK"))

def daemons():
    """(pid, db_path) for every live daemon.R process.

    The spawn is ``R … --file=daemon.R --args <db_path> --stop-after=N``, so
    the DB path is the first non-flag argument after the script name.
    """
    found = []
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        pid = int(path.split("/")[2])
        args = cmdline(pid)
        idx = next((i for i, a in enumerate(args) if DAEMON.search(a)), None)
        if idx is not None:
            db = next((a for a in args[idx + 1:] if not a.startswith("--")), "")
            found.append((pid, db))
    return found

# A daemon is killable only if its DB says the PID claiming it is this very
# process and no call is queued or running. Anything we cannot verify (no DB,
# locked, no daemon_state row) counts as busy — never kill what we cannot read.
def state(db_path, pid):
    """(idle_seconds, reason_to_keep) — idle is None whenever reason_to_keep is set."""
    if not db_path or db_path not in cmdline(pid):
        return None, "not this daemon"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
        try:
            row = conn.execute(
                "SELECT value FROM daemon_state WHERE key = 'pid'").fetchone()
            if row is None or int(row[0]) != pid:
                return None, "pid mismatch"
            busy = conn.execute(
                "SELECT COUNT(*) FROM calls WHERE status IN ('pending','running')"
            ).fetchone()[0]
            hb = conn.execute(
                "SELECT value FROM daemon_state WHERE key = 'heartbeat'").fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, ValueError):
        return None, "unreadable db"
    if busy:
        return None, f"{busy} active call(s)"
    idle = time.time() - float(hb[0]) if hb is not None else None
    return idle, ""

rows, killed, kept, freed_kb = [], 0, 0, 0
for pid, db in daemons():
    idle, why = state(db, pid)
    session_dir = os.path.dirname(db) or "?"
    age = uptime_s(pid)
    idle_txt = f"{idle / 60:.0f}m" if idle is not None else "?"
    if kill_all and not why:
        verdict = "kill"
    elif why or idle is None or idle < idle_min * 60:
        verdict, why = "keep", why or f"idle {idle_txt}"
    else:
        verdict = "kill"
    rows.append((verdict, pid, rss_kb(pid), age, idle_txt, session_dir, why))

for verdict, pid, kb, age, idle_txt, session_dir, why in sorted(rows, key=lambda r: r[5]):
    tag = "KILL" if verdict == "kill" and not dry_run else "keep"
    note = f"  ({why})" if why else ""
    print(f"{tag}  pid {pid:<7} rss {kb / 1048576:5.2f} GB  "
          f"up {age / 60:5.1f}m  idle {idle_txt:>4}  {session_dir}{note}")
    if verdict == "kill":
        if dry_run:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            killed += 1
            freed_kb += kb
        except OSError:
            pass
    else:
        kept += 1

if not rows:
    print("no daemon.R processes found")
print(f"killed {killed}, kept {kept}, freed ~{freed_kb / 1048576:.2f} GB"
      + ("  (dry run)" if dry_run else ""))
PY
