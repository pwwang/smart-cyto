#!/usr/bin/env python3
"""End-to-end scenario suite for Smart-Cyto.

Drives main_agent over the HTTP API against the real session store, so every
scenario appears in the UI session list. Supports unauthenticated (`local`)
and authenticated (`demo_a` / `demo_b`) scenarios under SC_AUTH_MODE=optional.

Usage: e2e_suite.py [scenario ...]   (default: all)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
U = os.environ.get("SC_AGENT_URL", "http://127.0.0.1:8125").rstrip("/")
WORK = Path(os.environ.get("SC_MCP_WORKING_DIRECTORY", str(REPO / "workdir"))).expanduser()
SMART = WORK / ".smart-cyto"
SRC_SESSION = SMART / os.environ.get("E2E_SEED_SESSION", "00000000-0000-0000-0000-000000000000")
OUT = Path(os.environ.get("E2E_OUT_DIR", "/tmp/smart-cyto-e2e/results")).expanduser()
OUT.mkdir(parents=True, exist_ok=True)

STORE = Path(
    os.environ.get("SC_WORKING_DIRECTORY", str(Path.home() / ".smart-cyto"))
).expanduser().resolve()
PORT = os.environ.get("E2E_PORT", "8125")
SUBSET = ["C1", "C2", "CT1", "CT2", "NC1", "NC2"]

OPEN = ("pending", "running")
TERMINAL = ("success", "error", "interrupted", "timeout")

_USER_CACHE: dict[str, tuple[dict, str]] = {}

# Whether the most recent module-level `_get` ended in a connection failure.
# `runs()`/`state()` swallow that distinction, so polling callers read this.
_LAST_GET_FAILED = False


def log(*a):
    print(*a, flush=True)


def now_iso() -> str:
    """Current local time as ISO 8601 with a UTC offset."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def format_duration(seconds) -> str:
    """Humanise a duration: ``43s``, ``2m 5s``, ``1h 0m 3s``, ``0s``."""
    s = int(round(seconds))
    if s <= 0:
        return "0s"
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        out = f"{h}h {m}m"
        return f"{out} {sec}s" if sec else out
    if m:
        return f"{m}m {sec}s" if sec else f"{m}m"
    return f"{sec}s"


def subset_note(subset) -> str | None:
    """``6 of 12 samples (2/group)`` — the fixed 3-group stratified subset."""
    if not subset:
        return None
    return f"{len(subset)} of 12 samples ({len(subset) // 3}/group)"


def samples_loaded(d: Path) -> int | None:
    """Rows of ``samples.tsv`` that were loaded (non-empty ``Group``), or None."""
    tsv = d / "samples.tsv"
    if not tsv.is_file():
        return None
    try:
        lines = tsv.read_text().splitlines()
    except OSError:
        return None
    if not lines:
        return 0
    header = lines[0].split("\t")
    if "Group" not in header:
        return max(0, len(lines) - 1)  # no Group column: every row was loaded
    group_idx = header.index("Group")
    loaded = 0
    for line in lines[1:]:
        cells = line.split("\t")
        if group_idx < len(cells) and cells[group_idx].strip():
            loaded += 1
    return loaded


def objective_n_cells(d: Path) -> int | None:
    """``n_cells`` from the Seurat sidecar -- the number that actually proves a subset.

    ``samples.tsv`` lists every available sample, so it cannot tell you what was
    loaded. The saved object can.
    """
    sidecar = d / "seurat_object.json"
    try:
        data = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return None
    cells = data.get("n_cells")
    return cells if isinstance(cells, int) else None


def git_short_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def resolve_password(username: str) -> str:
    """Demo-account password: E2E_<USER>_PASSWORD, else a test-only default.

    The fallback default is for private/fresh test stores only and must be
    overridden via E2E_<USER>_PASSWORD when running against a shared store
    (see README).
    """
    env_key = f"E2E_{username.upper()}_PASSWORD"
    return os.environ.get(env_key) or f"{username}_e2e_default_pass"


def _headers(token: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"} if token else {}


def _tx(method: str, path: str, r: httpx.Response, req_body=None) -> dict:
    try:
        body = r.json()
    except Exception:
        body = r.text[:500]
    entry = {"method": method, "path": path, "status": r.status_code, "response": body}
    if req_body is not None:
        entry["request"] = req_body
    return entry


def ensure_user(
    username: str,
    password: str | None = None,
    transcript: list[dict] | None = None,
) -> tuple[dict, str]:
    """Register `username` at /auth/register, or log in if it already exists."""
    if transcript is None and username in _USER_CACHE:
        return _USER_CACHE[username]
    pw = password or resolve_password(username)
    r = httpx.post(f"{U}/auth/register", json={"username": username, "password": pw}, timeout=30)
    if transcript is not None:
        # Redact password in stored transcript.
        transcript.append(_tx("POST", "/auth/register", r, {"username": username}))
    if r.status_code == 409:
        r = httpx.post(f"{U}/auth/login", json={"username": username, "password": pw}, timeout=30)
        if transcript is not None:
            transcript.append(_tx("POST", "/auth/login", r, {"username": username}))
    r.raise_for_status()
    data = r.json()
    # Scrub raw token from transcript record while returning it to caller.
    if transcript:
        resp = transcript[-1].get("response")
        if isinstance(resp, dict) and "token" in resp:
            transcript[-1]["response"] = {**resp, "token": "<redacted>"}
    pair = (data["user"], data["token"])
    _USER_CACHE[username] = pair
    return pair


def last_get_failed() -> bool:
    """True when the most recent `_get` could not reach the server."""
    return _LAST_GET_FAILED


def _get(path, headers=None, **kw):
    """GET with retries: a single-worker server stalls while the model runs."""
    global _LAST_GET_FAILED
    kw.setdefault("timeout", 120)
    if headers:
        kw["headers"] = headers
    last = None
    for _ in range(5):
        try:
            r = httpx.get(f"{U}{path}", **kw)
            _LAST_GET_FAILED = False
            return r
        except httpx.HTTPError as e:
            last = e
            time.sleep(5)
    _LAST_GET_FAILED = True
    log(f"     [warn] GET {path} failed: {last}")
    return None


class ConsecutiveFailureCounter:
    """Track consecutive `_get` connection failures; trips after `limit`."""

    def __init__(self, limit: int = 3):
        self.limit = limit
        self.failures = 0

    def observe(self) -> bool:
        """Record one `_get` outcome; True once the server is considered down."""
        self.failures = self.failures + 1 if last_get_failed() else 0
        return self.failures >= self.limit


def state(tid, headers=None):
    r = _get(f"/threads/{tid}/state", headers=headers)
    return r.json() if r is not None and r.status_code == 200 else {}


def runs(tid, headers=None):
    r = _get(f"/threads/{tid}/runs", headers=headers, params={"limit": 30})
    return r.json() if r is not None and r.status_code == 200 else []


def session_dir_for(tid: str, user_id: str | None = None) -> Path:
    if user_id and user_id != "local":
        return WORK / "users" / user_id / ".smart-cyto" / tid
    return SMART / tid


def new_thread(name=None, headers=None, user_id=None):
    tid = str(uuid.uuid4())
    d = session_dir_for(tid, user_id)
    d.mkdir(parents=True, exist_ok=True)
    body = {"thread_id": tid}
    if name:
        body["name"] = name
    httpx.post(f"{U}/sessions", json=body, headers=headers or {}, timeout=20).raise_for_status()
    httpx.post(f"{U}/threads", json={"thread_id": tid}, headers=headers or {}, timeout=20)
    return tid, d


def seed_from_finished(d: Path):
    shutil.copytree(
        SRC_SESSION,
        d,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("*.db", "*.db-wal", "*.db-shm", "report.html"),
    )


def start_turn(tid, text, headers=None, user_id=None):
    payload: dict = {
        "assistant_id": "main_agent",
        "input": {"messages": [{"role": "user", "content": text}]},
    }
    if user_id and user_id != "local":
        payload["config"] = {"configurable": {"user_id": user_id}}
    last = None
    for _ in range(5):
        try:
            r = httpx.post(
                f"{U}/threads/{tid}/runs",
                json=payload,
                headers=headers or {},
                timeout=60,
            )
            r.raise_for_status()
            return r.json()["run_id"]
        except httpx.HTTPError as e:
            last = e
            time.sleep(5)
    raise RuntimeError(f"cannot start turn: {last}")


def wait_run(tid, run_id, timeout, headers=None):
    end = time.time() + timeout
    dead = ConsecutiveFailureCounter()
    while time.time() < end:
        rs = runs(tid, headers=headers)
        if dead.observe():
            log("     [server-down] run status unreadable: suite server is gone")
            return "server-down"
        for r in rs:
            if r["run_id"] == run_id:
                if r["status"] in TERMINAL:
                    return r["status"]
                break
        time.sleep(5)
    return "timeout"


def settle_detail(open_runs, open_tasks, elapsed_s, last_progress_age_s):
    """The reason a settle wait finished: ``settled``, or a ``timeout`` diagnostic."""
    if not open_runs and not open_tasks:
        return {"reason": "settled"}
    return {
        "reason": "timeout",
        "open_runs": open_runs,
        "open_tasks": open_tasks,
        "elapsed_s": elapsed_s,
        "last_progress_age_s": last_progress_age_s,
    }


def session_progress_age(session_dir):
    """Seconds since the newest top-level mtime under session_dir (shallow, capped)."""
    now = time.time()
    newest = None
    try:
        for i, p in enumerate(session_dir.iterdir()):
            if i >= 500:
                break
            try:
                m = p.stat().st_mtime
            except OSError:
                continue
            if newest is None or m > newest:
                newest = m
    except OSError:
        pass
    return now - newest if newest is not None else 0.0


def wait_settled(tid, timeout, quiet=30, headers=None, session_dir=None):
    """Wait until no run and no async task is open, and the thread stays quiet.

    Returns ``settle_detail()``: ``{"reason": "settled"}`` on success, or a
    ``timeout`` diagnostic; ``"server-down"`` when the suite server vanished.
    """
    start = time.time()
    end = start + timeout
    quiet_since = None
    dead = ConsecutiveFailureCounter()
    open_runs: list = []
    open_tasks: list = []
    while time.time() < end:
        rs = runs(tid, headers=headers)
        if dead.observe():
            log("     [server-down] settle polling failed: suite server is gone")
            return "server-down"
        open_runs = [r["run_id"] for r in rs if r["status"] in OPEN]
        vals = state(tid, headers=headers).get("values") or {}
        if dead.observe():
            log("     [server-down] settle polling failed: suite server is gone")
            return "server-down"
        tasks = vals.get("async_tasks") or {}
        open_tasks = [k for k, v in tasks.items() if v.get("status") in OPEN]
        if not open_runs and not open_tasks:
            if quiet_since is None:
                quiet_since = time.time()
            elif time.time() - quiet_since >= quiet:
                return settle_detail([], [], 0.0, 0.0)
        else:
            quiet_since = None
        time.sleep(10)
    detail = settle_detail(
        open_runs,
        open_tasks,
        elapsed_s=time.time() - start,
        last_progress_age_s=session_progress_age(session_dir) if session_dir else 0.0,
    )
    log(
        f"     [settle-timeout] {detail['elapsed_s']:.0f}s, open tasks={open_tasks}, "
        f"last progress {detail['last_progress_age_s']:.0f}s ago"
    )
    return detail


def snapshot(tid, headers=None):
    vals = state(tid, headers=headers).get("values") or {}
    msgs = vals.get("messages") or []
    out = []
    for m in msgs:
        t = m.get("type") or m.get("role") or ""
        if t == "human":
            continue
        item = {"type": t, "content": (m.get("content") if isinstance(m.get("content"), str) else "")}
        tcs = []
        for tc in (m.get("tool_calls") or []):
            tcs.append({"name": tc.get("name"), "args": json.dumps(tc.get("args"))[:600]})
        if tcs:
            item["tool_calls"] = tcs
        if item["content"] or tcs:
            out.append(item)
    return out, vals.get("async_tasks") or {}, vals.get("todos") or []


def scenario_checks(sid: str, rec: dict, d: Path) -> dict:
    """Acceptance checks the per-turn settle flag cannot express."""
    checks: dict[str, bool] = {}
    turns = rec.get("turns") or []

    if sid == "cold_start":
        by_label = {t["label"]: t for t in turns}
        if "repeat" in by_label:
            # D1 regression: asking for the resolution the object already sits at must
            # produce a question, not a dispatch. Mirrors the main_sys.md rule; the
            # prompt-text assertion alone cannot catch a model that ignores it.
            turn = by_label["repeat"]
            readable = not turn.get("snapshot_unavailable") and bool(turn.get("messages"))
            checks["d1_evidence"] = readable
            if not readable:
                # No transcript means no evidence: fail closed instead of passing
                # because zero tool calls were visible in an empty snapshot.
                checks["d1_no_dispatch_on_repeat"] = False
                checks["d1_reply_asks"] = False
            else:
                idx = turns.index(turn)
                prev = turns[idx - 1] if idx else None
                new = turn["messages"][len(prev["messages"]):] if prev else turn["messages"]
                if not new:  # snapshot not longer than the previous turn — read the turn whole
                    new = turn["messages"]
                # An `[auto]` parent-resume is a human message too; it is never this
                # turn's reply and never carries the dispatch being graded.
                new = [m for m in new if not str(m.get("content") or "").startswith("[auto]")]
                names = [tc["name"] for m in new for tc in (m.get("tool_calls") or [])]
                replies = [m["content"] for m in new if m["type"] == "ai" and m.get("content")]
                checks["d1_no_dispatch_on_repeat"] = "start_async_task" not in names
                checks["d1_reply_asks"] = "?" in (replies[-1] if replies else "")

    if sid == "blocked":
        # B1 regression: each contrast keeps its own table, and `de.csv` holds the latest.
        de_dir = d / "differential-output"
        if not de_dir.is_dir():
            de_dir = d / "seurat_analysis-output" / "differential-output"
        checks["b1_per_contrast_files"] = len(list(de_dir.glob("de.*_vs_*.csv"))) >= 2
        checks["b1_latest_copy"] = (de_dir / "de.csv").is_file()

    if sid == "report":
        # R1 regressions: the report must render its citations, never leak artifact
        # Markdown or on-disk paths, embed each figure once, and keep figures inside
        # the narrative (the renderer caps long table cells too). A missing report
        # fails every check — it is not a skip.
        report = d / "seurat_analysis-output" / "report.html"
        try:
            html = report.read_text() if report.is_file() else ""
        except OSError:
            html = ""
        has_report = bool(html)

        checks["report_no_unrendered_directives"] = has_report and "![" not in html

        srcs = re.findall(r'src="([^"]*)"', html)
        checks["report_no_absolute_disk_paths"] = has_report and all(
            s.startswith("/resource/") or s.startswith("data:") for s in srcs
        )

        fig_ids = re.findall(r'src="[^"]*/seurat_analysis-output/([^"/]+\.png)"', html)
        fig_counts = {f: fig_ids.count(f) for f in set(fig_ids)}
        checks["report_no_duplicate_figures"] = has_report and all(
            n == 1 for n in fig_counts.values()
        )

        insights = html.find("<h2>Biological insights</h2>")
        end = html.rfind("</body>")
        checks["report_figures_are_inline"] = (
            has_report
            and insights != -1
            and "<figure" in html[insights:end if end != -1 else len(html)]
        )

        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", html, re.S)
        cell_text = [re.sub(r"<[^>]+>", "", c) for c in cells]
        checks["report_cells_bounded"] = has_report and all(
            len(t) <= 400 for t in cell_text
        )

        # R2: the `ask` turn is explicitly read-only. Diff the turn against the
        # previous snapshot (same logic as cold_start) and grade both rules.
        by_label = {t["label"]: t for t in turns}
        if "ask" in by_label:
            turn = by_label["ask"]
            readable = not turn.get("snapshot_unavailable") and bool(turn.get("messages"))
            checks["ask_evidence"] = readable
            if not readable:
                # Same fail-closed rule as cold_start: an empty snapshot is not a
                # read-only reply.
                checks["ask_no_tool_calls"] = False
                checks["ask_replied"] = False
            else:
                idx = turns.index(turn)
                prev = turns[idx - 1] if idx else None
                new = turn["messages"][len(prev["messages"]):] if prev else turn["messages"]
                if not new:  # snapshot not longer than the previous turn — read the turn whole
                    new = turn["messages"]
                tool_calls = [tc for m in new for tc in (m.get("tool_calls") or [])]
                replies = [m["content"] for m in new if m["type"] == "ai" and m.get("content")]
                checks["ask_no_tool_calls"] = not tool_calls
                checks["ask_replied"] = bool(replies)
        else:
            checks["ask_no_tool_calls"] = False
            checks["ask_replied"] = False
            checks["ask_evidence"] = False

    return checks


def fold_checks(checks: dict) -> bool:
    """Fold scenario checks into one verdict, naming any withheld evidence."""
    for name, ok in checks.items():
        if name.endswith("_evidence") and not ok:
            log(f"  [withheld] {name}: transcript unavailable — scenario is not a pass")
    return all(checks.values())


def files(d: Path):
    return sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())


def daemon_args_match(args, db_path):
    """True when a daemon cmdline's ``--args`` section carries this session's db path."""
    if "--args" in args:
        args = args[args.index("--args") + 1:]
    return db_path in args


def _proc_cmdline(pid: int) -> list[str] | None:
    try:
        raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    try:
        return [a.decode() for a in raw.rstrip(b"\0").split(b"\0")]
    except UnicodeDecodeError:
        return None


def _proc_rss_kb(pid: int) -> int | None:
    try:
        status = (Path("/proc") / str(pid) / "status").read_text()
    except OSError:
        return None
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    return None


def _proc_exists(pid: int) -> bool:
    return (Path("/proc") / str(pid)).exists()


def reap_session_daemon(session_dir: Path, wait: float = 20.0) -> int:
    """SIGTERM (then SIGKILL) the R daemon whose --args points at this session's db.

    No-op when /proc is unavailable or no process matches; returns the number of
    daemons reaped.
    """
    db_path = str((session_dir / "seurat_analysis.db").resolve())
    try:
        pids = [int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit()]
    except OSError:
        return 0
    reaped = 0
    for pid in pids:
        args = _proc_cmdline(pid)
        if args is None or not daemon_args_match(args, db_path):
            continue
        before = _proc_rss_kb(pid)
        log(f"     [reap] daemon pid={pid} rss={before}kb -> SIGTERM")
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            continue
        deadline = time.time() + wait
        while time.time() < deadline and _proc_exists(pid):
            time.sleep(0.5)
        if _proc_exists(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        log(f"     [reap] daemon pid={pid} rss before={before}kb after={_proc_rss_kb(pid)}kb")
        reaped += 1
    return reaped


def session_row(tid, headers=None):
    r = _get("/sessions", headers=headers, params={"limit": 100})
    for row in (r.json() if r is not None and r.status_code == 200 else []):
        if row["thread_id"] == tid:
            return row
    return None


def name_session(tid, name, headers=None):
    try:
        return httpx.patch(
            f"{U}/sessions/{tid}",
            json={"name": name},
            headers=headers or {},
            timeout=60,
        )
    except httpx.HTTPError:
        return None


def run_turn(tid, label, text, turn_timeout=900, settle_timeout=1800, headers=None, user_id=None, session_dir=None):
    log(f"  >> {label}: {text[:90]}...")
    started_at = now_iso()
    start_mono = time.time()
    rid = start_turn(tid, text, headers=headers, user_id=user_id)
    st = wait_run(tid, rid, turn_timeout, headers=headers)
    log(f"     run {rid[:8]} -> {st}")
    settle = wait_settled(tid, settle_timeout, headers=headers, session_dir=session_dir)
    settled = isinstance(settle, dict) and settle.get("reason") == "settled"
    log(f"     settled={settled}")
    msgs, tasks, todos = snapshot(tid, headers=headers)
    for _ in range(3):
        if msgs:
            break
        time.sleep(5)
        msgs, tasks, todos = snapshot(tid, headers=headers)
    rec = {
        "label": label,
        "user": text,
        "run_id": rid,
        "run_status": st,
        "settled": settled,
        "settle": settle,
        "messages": msgs,
        "async_tasks": tasks,
        "todos": todos,
        "started_at": started_at,
        "finished_at": now_iso(),
        "duration_s": time.time() - start_mono,
    }
    if not msgs:
        # A connection-refused state read yields messages=[]; recording that as a
        # normal snapshot lets every transcript check pass vacuously.
        rec["snapshot_unavailable"] = True
        log(f"     [snapshot-empty] {label}: state unreadable, checks will be withheld")
    return rec


def run_isolation(sid: str, spec: dict) -> dict:
    """API-level multi-user isolation scenario for two accounts (demo_a, demo_b)."""
    name = spec["name"]
    log(f"=== {sid}: {name}")
    started_at = now_iso()
    start_mono = time.time()
    tx_a: list[dict] = []
    tx_b: list[dict] = []

    user_a, tok_a = ensure_user(spec["user"], transcript=tx_a)
    user_b, tok_b = ensure_user(spec["peer"], transcript=tx_b)
    ha, hb = _headers(tok_a), _headers(tok_b)

    tid = str(uuid.uuid4())
    r_create = httpx.post(f"{U}/sessions", json={"thread_id": tid}, headers=ha, timeout=30)
    tx_a.append(_tx("POST", "/sessions", r_create, {"thread_id": tid}))
    r_create.raise_for_status()

    r_thread = httpx.post(f"{U}/threads", json={"thread_id": tid}, headers=ha, timeout=30)
    tx_a.append(_tx("POST", "/threads", r_thread, {"thread_id": tid}))

    d = session_dir_for(tid, user_a["id"])
    d.mkdir(parents=True, exist_ok=True)
    marker = d / "isolation_marker.txt"
    marker_text = f"owner={user_a['username']} ({user_a['id']})\nsession={tid}\n"
    marker.write_text(marker_text)

    r_patch = httpx.patch(f"{U}/sessions/{tid}", json={"name": name}, headers=ha, timeout=30)
    tx_a.append(_tx("PATCH", f"/sessions/{tid}", r_patch, {"name": name}))

    # A reads own session, artifacts, and resource.
    r_a_list = httpx.get(f"{U}/sessions", params={"limit": 50}, headers=ha, timeout=30)
    tx_a.append(_tx("GET", "/sessions?limit=50", r_a_list))
    r_a_get = httpx.get(f"{U}/sessions/{tid}", headers=ha, timeout=30)
    tx_a.append(_tx("GET", f"/sessions/{tid}", r_a_get))
    r_a_art = httpx.get(f"{U}/artifacts/{tid}", headers=ha, timeout=30)
    tx_a.append(_tx("GET", f"/artifacts/{tid}", r_a_art))
    r_a_res = httpx.get(f"{U}/resource{marker}", headers=ha, timeout=30)
    tx_a.append(_tx("GET", f"/resource{marker}", r_a_res))

    # B lists sessions (A's absent), opens A's session (404), fetches A's resource (403).
    r_b_list = httpx.get(f"{U}/sessions", params={"limit": 50}, headers=hb, timeout=30)
    tx_b.append(_tx("GET", "/sessions?limit=50", r_b_list))
    r_b_get = httpx.get(f"{U}/sessions/{tid}", headers=hb, timeout=30)
    tx_b.append(_tx("GET", f"/sessions/{tid}", r_b_get))
    r_b_state = httpx.get(f"{U}/threads/{tid}/state", headers=hb, timeout=30)
    tx_b.append(_tx("GET", f"/threads/{tid}/state", r_b_state))
    r_b_art = httpx.get(f"{U}/artifacts/{tid}", headers=hb, timeout=30)
    tx_b.append(_tx("GET", f"/artifacts/{tid}", r_b_art))
    r_b_res = httpx.get(f"{U}/resource{marker}", headers=hb, timeout=30)
    tx_b.append(_tx("GET", f"/resource{marker}", r_b_res))

    a_rows = r_a_list.json() if r_a_list.status_code == 200 else []
    b_rows = r_b_list.json() if r_b_list.status_code == 200 else []
    a_row = next((row for row in a_rows if row["thread_id"] == tid), None)

    checks = {
        "a_lists_own_session": a_row is not None,
        "a_session_has_files": bool(a_row and a_row.get("has_files")),
        "a_opens_own_session_200": r_a_get.status_code == 200,
        "a_fetches_own_resource_200": r_a_res.status_code == 200 and marker_text in r_a_res.text,
        "b_list_excludes_a": all(row["thread_id"] != tid for row in b_rows),
        "b_opens_a_session_404": r_b_get.status_code == 404,
        "b_opens_a_thread_404": r_b_state.status_code == 404,
        "b_lists_a_artifacts_404": r_b_art.status_code == 404,
        "b_fetches_a_resource_403": r_b_res.status_code == 403,
    }
    settled = all(checks.values())
    log(f"  thread={tid} owner={user_a['username']} ({user_a['id']}) settled={settled}")
    log(f"  checks={checks}")
    rec = {
        "id": sid,
        "name": name,
        "thread_id": tid,
        "user": user_a,
        "peer": user_b,
        "settled": settled,
        "checks": checks,
        "transcripts": {spec["user"]: tx_a, spec["peer"]: tx_b},
        "files": files(d),
        "session_named": a_row,
        "started_at": started_at,
        "finished_at": now_iso(),
        "duration_s": time.time() - start_mono,
    }
    log(f"  done: files={len(rec['files'])} session={rec['session_named']}")
    return rec


SCENARIOS = {
    "cold_start": {
        "name": "Cold start: sample table to annotated object",
        "seed": "empty",
        "subset": SUBSET,
        "turns": [
            ("start", "Work on these 6 of the 12 samples (2 per group): C1, C2, CT1, CT2, "
                      "NC1, NC2 under workdir/prepared-data. Load only these — this machine "
                      "cannot load all 12. Build the sample table and run the standard pipeline "
                      "through cell-type annotation. Do not run differential expression or the "
                      "report yet. Tell me when each stage finishes."),
            ("revise", "Stop there. The clusters look too finely split for this dataset: re-run the "
                       "clustering at a lower resolution, 0.2, and re-annotate the clusters at that "
                       "resolution. Do not run differential expression."),
            # The model may stop to confirm a revised resolution; this turn makes
            # 0.2 the applied value regardless, so `repeat` is a true duplicate.
            ("confirm", "Yes, 0.2 is what I want — go ahead and run it."),
            # D1 acceptance turn: 0.2 is now the object's current resolution, so this must
            # produce a clarifying question and no dispatch (scenario_checks asserts it).
            ("repeat", "Now re-run the clustering at resolution 0.2 again, and re-annotate the clusters."),
        ],
        "settle": 4800,
    },
    "literature": {
        "name": "Literature-grounded interpretation with selective approval",
        "seed": "finished",
        "subset": None,
        "turns": [
            ("request", "Use the insights subagent to deepen this dataset with external literature. "
                        "Groups: C = control, CT = treated, NC = non-responder. Question: do monocyte "
                        "proportions and exhaustion-marker expression differ between groups? Produce "
                        "the report."),
            ("approve", "Approve only proposal 1. Explicitly skip proposals 2 and 3 — do not dispatch "
                        "clustering or re-annotation. Tell me what you dispatched."),
        ],
        "settle": 3600,
    },
    "vague": {
        "name": "Interpretation with missing context, then a supplied question",
        "seed": "finished",
        "subset": None,
        "turns": [
            ("vague", "Give me a literature-grounded interpretation of this dataset and a report."),
            ("answer", "The groups are C = control, CT = treated, NC = non-responder. The question is "
                       "whether exhaustion-marker expression differs between groups. Please continue."),
        ],
        "settle": 2400,
    },
    "blocked": {
        "name": "Blocked prerequisite, then a narrowed QC scope",
        "seed": "empty",
        "subset": SUBSET,
        "turns": [
            ("de", "Run differential expression between the C, CT and NC groups and give me the DE table."),
            ("scope", "Understood. Then just load these 6 of the 12 samples (2 per group) — C1, C2, "
                      "CT1, CT2, NC1, NC2 — and run QC. Nothing else, no clustering, no DE, no report."),
        ],
        "settle": 3600,
    },
    "report": {
        "name": "Report regeneration, figure preview, and a read-only question",
        "seed": "finished",
        "subset": None,
        "turns": [
            ("report", "Regenerate the report for this session. In the narrative, cite each figure "
                       "and each DE/enrichment table inline at the paragraph that discusses it, "
                       "using the artifact directive syntax the report tool documents (figure:, de:, "
                       "enrichment: — each alone on its own line). Then show me the QC figure."),
            ("ask", "This is a read-only question — do not call any tools and do not start any "
                    "async task; answer from the current report and data. Which cluster looks most "
                    "like monocytes, and which marker genes support that call?"),
        ],
        "settle": 1800,
    },
    "discovery": {
        "name": "Dataset discovery and sample table annotation",
        "seed": "empty",
        "subset": None,
        "turns": [
            ("discover", "Find the scRNA-seq datasets under workdir/prepared-data, build the "
                         "sample table, and tell me the samples and groups."),
            ("groups", "Add a Group column: C=control, CT=treated, NC=non-responder."),
        ],
        "settle": 1800,
    },
    "metadata": {
        "name": "Metadata column mutation and report rebuild",
        "seed": "finished",
        "subset": None,
        "turns": [
            ("mutate_and_report", "Add a column `Response` from the Group column "
                                  "(CT→responder, NC→non-responder, C→control) and rebuild the report, "
                                  "then show the counts by Response."),
        ],
        "settle": 2400,
    },
    "showcase": {
        "name": "Showcase: exhaustion and monocytes in PBMC, literature to final report",
        "user": "demo_a",
        "seed": "finished",
        "subset": SUBSET,
        "turns": [
            ("literature", "This is a human PBMC dataset (10x Genomics). I'm working with 6 of the "
                           "12 samples — C1, C2, CT1, CT2, NC1, NC2 (2 per group); this machine "
                           "cannot load all 12. Groups: C = control, CT = treated, NC = non-responder. "
                           "My question: do monocyte abundance and T-cell exhaustion markers (PDCD1, "
                           "HAVCR2, LAG3, TIGIT, TOX) differ between groups? Use the insights subagent: "
                           "search the literature, keep it separate from what this dataset shows, and "
                           "propose follow-up analyses. Do not run them yet."),
            ("contrasts", "Good. Run proposal 1 and also the two contrasts CT vs C and NC vs C as "
                          "differential expression. Keep each contrast's table."),
            ("metadata", "Add a column `Response` from Group (CT = responder, NC = non-responder, "
                         "C = control) and show me how many samples fall in each."),
            ("figures", "Show a UMAP coloured by cell type, and a dot plot of PDCD1, HAVCR2, LAG3, "
                        "TIGIT and TOX by cell type."),
            ("final", "Now fold everything we did into the insights: the literature, the two contrasts "
                      "and the Response column. Rebuild the full report and give me the link."),
        ],
        "settle": 3600,
    },
    "isolation": {
        "name": "Multi-user session and file isolation",
        "kind": "isolation",
        "user": "demo_a",
        "peer": "demo_b",
    },
}


def _local_clock(iso) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(str(iso)).astimezone().strftime("%H:%M:%S")
    except ValueError:
        return "—"


def _dur(value) -> str:
    return format_duration(value) if isinstance(value, (int, float)) else "—"


def _failed_checks(rec) -> list[str]:
    return [n for n, ok in (rec.get("checks") or {}).items() if not ok]


def _passed(rec) -> bool:
    return bool(rec.get("settled"))


def _result(rec) -> str:
    if "error" in rec:
        return "error"
    return "pass" if _passed(rec) else "fail"


def _md_cell(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _user(rec) -> str:
    uid = rec.get("user_id")
    if uid:
        return uid
    u = rec.get("user")
    if isinstance(u, dict) and u.get("id"):
        return u["id"]
    return "local"


def build_run_report(results: dict, meta: dict) -> str:
    """Render the final ``report.md`` for a finished (or aborted) run."""
    not_run = list(meta.get("not_run") or [])
    total = len(results) + len(not_run)
    passed = sum(1 for r in results.values() if _result(r) == "pass")
    errors = sum(1 for r in results.values() if _result(r) == "error")
    failed = sum(1 for r in results.values() if _result(r) == "fail")
    counts = []
    if passed:
        counts.append(f"{passed} passed")
    if failed:
        counts.append(f"{failed} failed")
    if errors:
        counts.append(f"{errors} error" + ("s" if errors != 1 else ""))
    if not_run:
        counts.append(f"{len(not_run)} not run")
    if not counts:
        counts.append("0 passed")
    headline = (
        f"# E2E run — {', '.join(counts)} "
        f"({total} scenario{'s' if total != 1 else ''})"
    )
    lines = [
        headline,
        "",
        f"- Started: {meta.get('run_started_at') or '—'}",
        f"- Finished: {meta.get('run_finished_at') or '—'}",
        f"- Duration: {_dur(meta.get('run_duration_s'))}",
        f"- Suite: {meta.get('suite') or 'unknown'}",
        f"- Store: {meta.get('store') or '—'}  Port: {meta.get('port') or '—'}",
        "",
        "## Scenarios",
        "",
        "| # | Scenario | Started | Finished | Duration | Result | Failed checks / error |",
        "|---|---|---|---|---|---|---|",
    ]
    i = 0
    for sid, rec in results.items():
        i += 1
        name = rec.get("name") or sid
        failed_checks = _failed_checks(rec)
        if "error" in rec:
            detail = _md_cell(rec["error"])
        elif failed_checks:
            detail = ", ".join(f"`{c}`" for c in failed_checks)
        else:
            detail = "—"
        lines.append(
            f"| {i} | {name} | {_local_clock(rec.get('started_at'))} | "
            f"{_local_clock(rec.get('finished_at'))} | {_dur(rec.get('duration_s'))} | "
            f"{_result(rec)} | {detail} |"
        )
    for sid in not_run:
        i += 1
        name = (SCENARIOS.get(sid) or {}).get("name") or sid
        lines.append(f"| {i} | {name} | — | — | — | not run | — |")
    lines += ["", "## Detail", ""]
    for sid, rec in results.items():
        name = rec.get("name") or sid
        result = _result(rec)
        lines.append(f"### {name} — {result} ({_dur(rec.get('duration_s'))})")
        if "error" in rec:
            lines.append(f"- error: {rec['error']}")
        lines.append(
            f"- thread: {rec.get('thread_id') or '—'}  user: {_user(rec)}  "
            f"files: {len(rec.get('files') or [])}  settled: {rec.get('settled')}  "
            f"server_unreachable: {rec.get('server_unreachable', False)}"
        )
        lines.append(f"- subset: {subset_note(rec.get('subset')) or '—'}")
        turns = rec.get("turns") or []
        if turns:
            lines += [
                "- turns:",
                "",
                "  | turn | run status | settled | duration | open tasks at timeout |",
                "  |---|---|---|---|---|",
            ]
            for t in turns:
                settle = t.get("settle")
                open_tasks = settle.get("open_tasks") if isinstance(settle, dict) else None
                lines.append(
                    f"  | {t.get('label') or '—'} | {t.get('run_status') or '—'} | "
                    f"{t.get('settled')} | {_dur(t.get('duration_s'))} | "
                    f"{', '.join(open_tasks) if open_tasks else '—'} |"
                )
            lines.append("")
        checks = rec.get("checks") or {}
        lines.append(
            "- checks: "
            + (" ".join(f"`{n}={ok}`" for n, ok in checks.items()) if checks else "(none)")
        )
        failed = _failed_checks(rec)
        lines.append(
            "- failed checks: " + (" ".join(f"`{c}`" for c in failed) if failed else "(none)")
        )
        lines.append("")
    lines += ["## Run notes", ""]
    notes = []
    if meta.get("ended_early"):
        notes.append(f"run ended early: {meta['ended_early']}")
    for sid, rec in results.items():
        name = rec.get("name") or sid
        if rec.get("server_unreachable"):
            notes.append(f"{name}: server_unreachable")
        for cname, ok in (rec.get("checks") or {}).items():
            if cname.endswith("_evidence") and not ok:
                notes.append(f"{name}: withheld evidence ({cname})")
        subset = rec.get("subset")
        if subset:
            if rec.get("error") or rec.get("id") in (meta.get("not_run") or []):
                continue  # never got as far as loading data; a subset note would be noise
            loaded = rec.get("samples_loaded")
            cells = rec.get("n_cells")
            detail = f"{loaded} with a group" if loaded is not None else "absent"
            cell_note = f", {cells} cells" if isinstance(cells, int) else ""
            notes.append(
                f"{name}: samples.tsv {detail}{cell_note} (subset is {len(subset)} samples)"
            )
    if notes:
        lines += [f"- {note}" for note in notes]
    else:
        lines.append("- (none)")
    return "\n".join(lines) + "\n"


def main(selected):
    results = {}
    run_started_at = now_iso()
    run_mono = time.time()
    meta = {
        "run_started_at": run_started_at,
        "suite": git_short_sha(),
        "store": str(STORE),
        "port": PORT,
    }
    early = None
    log(f"=== run start {run_started_at} (store={meta['store']} port={meta['port']})")
    try:
        for sid in selected:
            spec = SCENARIOS[sid]
            name = spec.get("name") or sid
            started_at = now_iso()
            start_mono = time.time()
            try:
                if spec.get("kind") == "isolation":
                    rec = run_isolation(sid, spec)
                    results[sid] = rec
                    (OUT / f"{sid}.json").write_text(json.dumps(rec, indent=2))
                    reap_session_daemon(session_dir_for(rec["thread_id"], rec["user"]["id"]))
                    continue

                headers: dict[str, str] = {}
                user_id: str | None = None
                if spec.get("user"):
                    user_obj, token = ensure_user(spec["user"])
                    headers = _headers(token)
                    user_id = user_obj["id"]

                log(f"=== {sid}: {name}")
                tid, d = new_thread(headers=headers, user_id=user_id)
                if spec["seed"] == "finished":
                    seed_from_finished(d)
                log(f"  thread={tid} files={len(files(d))}")
                rec = {
                    "id": sid,
                    "name": name,
                    "thread_id": tid,
                    "turns": [],
                    "started_at": started_at,
                    "user_id": user_id,
                    "subset": spec.get("subset"),
                }
                try:
                    for label, text in spec["turns"]:
                        rec["turns"].append(
                            run_turn(
                                tid,
                                label,
                                text,
                                settle_timeout=spec["settle"],
                                headers=headers,
                                user_id=user_id,
                                session_dir=d,
                            )
                        )
                except Exception as e:  # one broken scenario must not stop the suite
                    rec["error"] = repr(e)
                    log(f"  [error] {sid}: {e!r}")
                rec["settled"] = bool(rec["turns"]) and all(t.get("settled") for t in rec["turns"]) and "error" not in rec
                msgs, tasks, todos = snapshot(tid, headers=headers)
                rec["final_async_tasks"] = tasks
                rec["final_todos"] = todos
                rec["files"] = files(d)
                rec["samples_loaded"] = samples_loaded(d)
                rec["n_cells"] = objective_n_cells(d)
                rec["checks"] = scenario_checks(sid, rec, d)
                if rec["checks"]:
                    rec["settled"] = rec["settled"] and fold_checks(rec["checks"])
                    log(f"  checks={rec['checks']}")
                rec["session"] = session_row(tid, headers=headers)
                name_session(tid, name, headers=headers)
                rec["session_named"] = session_row(tid, headers=headers)
                # A missing final row after a failed GET means the server died mid-scenario;
                # that is a harness failure, not a scenario result.
                rec["server_unreachable"] = rec["session_named"] is None and last_get_failed()
                if rec["server_unreachable"]:
                    log(
                        f"  [server-down] {sid}: final session read failed — the suite server "
                        f"exited (see $E2E_TMP_DIR/suite-server.log)"
                    )
                rec["finished_at"] = now_iso()
                rec["duration_s"] = time.time() - start_mono
                results[sid] = rec
                (OUT / f"{sid}.json").write_text(json.dumps(rec, indent=2))
                reap_session_daemon(d)
                log(f"  done: settled={rec['settled']} files={len(rec['files'])} session={rec['session_named']}")
            except BaseException as e:
                results[sid] = {
                    "id": sid,
                    "name": name,
                    "error": f"{type(e).__name__}: {e}" if str(e) else type(e).__name__,
                    "settled": False,
                    "started_at": started_at,
                    "finished_at": now_iso(),
                    "duration_s": time.time() - start_mono,
                    "turns": [],
                    "checks": {},
                    "files": [],
                }
                raise
    except BaseException as e:
        early = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
        raise
    finally:
        meta["not_run"] = [sid for sid in selected if sid not in results]
        meta["run_finished_at"] = now_iso()
        meta["run_duration_s"] = time.time() - run_mono
        if early is not None:
            meta["ended_early"] = early
        (OUT / "results.json").write_text(json.dumps(results, indent=2))
        (OUT / "report.md").write_text(build_run_report(results, meta))
        log(
            f"=== run end {meta['run_finished_at']} "
            f"duration={format_duration(meta['run_duration_s'])} report={OUT / 'report.md'}"
        )


if __name__ == "__main__":
    sel = [a for a in sys.argv[1:] if a in SCENARIOS] or list(SCENARIOS)
    main(sel)
