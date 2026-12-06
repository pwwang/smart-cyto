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
import sys
import time
import uuid
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
U = os.environ.get("SC_AGENT_URL", "http://127.0.0.1:8125").rstrip("/")
WORK = Path(os.environ.get("SC_MCP_WORKING_DIRECTORY", str(REPO / "workdir"))).expanduser()
SMART = WORK / ".smart-cyto"
SRC_SESSION = SMART / os.environ.get("E2E_SEED_SESSION", "00000000-0000-0000-0000-000000000000")
OUT = Path(os.environ.get("E2E_OUT_DIR", "/tmp/smart-cyto-e2e/results")).expanduser()
OUT.mkdir(parents=True, exist_ok=True)

OPEN = ("pending", "running")
TERMINAL = ("success", "error", "interrupted", "timeout")

_USER_CACHE: dict[str, tuple[dict, str]] = {}


def log(*a):
    print(*a, flush=True)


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
    pw = password or f"{username}_e2e_default_pass"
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


def _get(path, headers=None, **kw):
    """GET with retries: a single-worker server stalls while the model runs."""
    kw.setdefault("timeout", 120)
    if headers:
        kw["headers"] = headers
    last = None
    for _ in range(5):
        try:
            return httpx.get(f"{U}{path}", **kw)
        except httpx.HTTPError as e:
            last = e
            time.sleep(5)
    log(f"     [warn] GET {path} failed: {last}")
    return None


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
    while time.time() < end:
        rs = runs(tid, headers=headers)
        for r in rs:
            if r["run_id"] == run_id:
                if r["status"] in TERMINAL:
                    return r["status"]
                break
        time.sleep(5)
    return "timeout"


def wait_settled(tid, timeout, quiet=30, headers=None):
    """Wait until no run and no async task is open, and the thread stays quiet."""
    end = time.time() + timeout
    quiet_since = None
    while time.time() < end:
        rs = runs(tid, headers=headers)
        open_runs = [r for r in rs if r["status"] in OPEN]
        vals = state(tid, headers=headers).get("values") or {}
        tasks = vals.get("async_tasks") or {}
        open_tasks = [k for k, v in tasks.items() if v.get("status") in OPEN]
        if not open_runs and not open_tasks:
            if quiet_since is None:
                quiet_since = time.time()
            elif time.time() - quiet_since >= quiet:
                return True
        else:
            quiet_since = None
        time.sleep(10)
    return False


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
            idx = turns.index(turn)
            prev = turns[idx - 1] if idx else None
            new = turn["messages"][len(prev["messages"]):] if prev else turn["messages"]
            if not new:  # snapshot not longer than the previous turn — read the turn whole
                new = turn["messages"]
            names = [tc["name"] for m in new for tc in (m.get("tool_calls") or [])]
            names += [tc["name"] for tc in (turn.get("tool_calls") or [])]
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

    return checks


def files(d: Path):
    return sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())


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


def run_turn(tid, label, text, turn_timeout=900, settle_timeout=1800, headers=None, user_id=None):
    log(f"  >> {label}: {text[:90]}...")
    rid = start_turn(tid, text, headers=headers, user_id=user_id)
    st = wait_run(tid, rid, turn_timeout, headers=headers)
    log(f"     run {rid[:8]} -> {st}")
    settled = wait_settled(tid, settle_timeout, headers=headers)
    log(f"     settled={settled}")
    msgs, tasks, todos = snapshot(tid, headers=headers)
    return {
        "label": label,
        "user": text,
        "run_id": rid,
        "run_status": st,
        "settled": settled,
        "messages": msgs,
        "async_tasks": tasks,
        "todos": todos,
    }


def run_isolation(sid: str, spec: dict) -> dict:
    """API-level multi-user isolation scenario for two accounts (demo_a, demo_b)."""
    name = spec["name"]
    log(f"=== {sid}: {name}")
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
    }
    log(f"  done: files={len(rec['files'])} session={rec['session_named']}")
    return rec


SCENARIOS = {
    "cold_start": {
        "name": "Cold start: sample table to annotated object",
        "seed": "empty",
        "turns": [
            ("start", "There are 12 10x Genomics PBMC samples (C1–C4, CT1–CT4, NC1–NC4) under "
                      "workdir/prepared-data. Build the sample table and run the standard pipeline "
                      "through cell-type annotation. Do not run differential expression or the report "
                      "yet. Tell me when each stage finishes."),
            ("revise", "Stop there. The clustering looks too granular for this dataset: re-run the "
                       "clustering at resolution 0.8 and re-annotate the clusters at that resolution. "
                       "Do not run differential expression."),
            # D1 acceptance turn: 0.8 is now the object's current resolution, so this must
            # produce a clarifying question and no dispatch (scenario_checks asserts it).
            ("repeat", "Now re-run the clustering at resolution 0.8 again, and re-annotate the clusters."),
        ],
        "settle": 2400,
    },
    "literature": {
        "name": "Literature-grounded interpretation with selective approval",
        "seed": "finished",
        "turns": [
            ("request", "Use the insights subagent to deepen this dataset with external literature. "
                        "Groups: C = control, CT = treated, NC = non-responder. Question: do monocyte "
                        "proportions and exhaustion-marker expression differ between groups? Produce "
                        "the report."),
            ("approve", "Approve only proposal 1. Explicitly skip proposals 2 and 3 — do not dispatch "
                        "clustering or re-annotation. Tell me what you dispatched."),
        ],
        "settle": 1200,
    },
    "vague": {
        "name": "Interpretation with missing context, then a supplied question",
        "seed": "finished",
        "turns": [
            ("vague", "Give me a literature-grounded interpretation of this dataset and a report."),
            ("answer", "The groups are C = control, CT = treated, NC = non-responder. The question is "
                       "whether exhaustion-marker expression differs between groups. Please continue."),
        ],
        "settle": 1200,
    },
    "blocked": {
        "name": "Blocked prerequisite, then a narrowed QC scope",
        "seed": "empty",
        "turns": [
            ("de", "Run differential expression between the C, CT and NC groups and give me the DE table."),
            ("scope", "Understood. Then just load the samples and run QC — nothing else, no clustering, "
                      "no DE, no report."),
        ],
        "settle": 1800,
    },
    "report": {
        "name": "Report regeneration, figure preview, and a read-only question",
        "seed": "finished",
        "turns": [
            ("report", "Regenerate the report for this session and show me the QC figure."),
            ("ask", "Which cluster looks most like monocytes, and which marker genes support that call?"),
        ],
        "settle": 600,
    },
    "discovery": {
        "name": "Dataset discovery and sample table annotation",
        "seed": "empty",
        "turns": [
            ("discover", "Find the scRNA-seq datasets under workdir/prepared-data, build the "
                         "sample table, and tell me the samples and groups."),
            ("groups", "Add a Group column: C=control, CT=treated, NC=non-responder."),
        ],
        "settle": 600,
    },
    "metadata": {
        "name": "Metadata column mutation and report rebuild",
        "seed": "finished",
        "turns": [
            ("mutate_and_report", "Add a column `Response` from the Group column "
                                  "(CT→responder, NC→non-responder, C→control) and rebuild the report, "
                                  "then show the counts by Response."),
        ],
        "settle": 900,
    },
    "showcase": {
        "name": "Showcase: exhaustion and monocytes in PBMC, literature to final report",
        "user": "demo_a",
        "seed": "finished",
        "turns": [
            ("literature", "This is a human PBMC dataset (10x Genomics, 12 samples). Groups: C = control, "
                           "CT = treated, NC = non-responder. My question: do monocyte abundance and "
                           "T-cell exhaustion markers (PDCD1, HAVCR2, LAG3, TIGIT, TOX) differ between "
                           "groups? Use the insights subagent: search the literature, keep it separate "
                           "from what this dataset shows, and propose follow-up analyses. Do not run them yet."),
            ("contrasts", "Good. Run proposal 1 and also the two contrasts CT vs C and NC vs C as "
                          "differential expression. Keep each contrast's table."),
            ("metadata", "Add a column `Response` from Group (CT = responder, NC = non-responder, "
                         "C = control) and show me how many samples fall in each."),
            ("figures", "Show a UMAP coloured by cell type, and a dot plot of PDCD1, HAVCR2, LAG3, "
                        "TIGIT and TOX by cell type."),
            ("final", "Now fold everything we did into the insights: the literature, the two contrasts "
                      "and the Response column. Rebuild the full report and give me the link."),
        ],
        "settle": 1500,
    },
    "isolation": {
        "name": "Multi-user session and file isolation",
        "kind": "isolation",
        "user": "demo_a",
        "peer": "demo_b",
    },
}


def main(selected):
    results = {}
    for sid in selected:
        spec = SCENARIOS[sid]
        if spec.get("kind") == "isolation":
            rec = run_isolation(sid, spec)
            results[sid] = rec
            (OUT / f"{sid}.json").write_text(json.dumps(rec, indent=2))
            continue

        name = spec["name"]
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
        rec = {"id": sid, "name": name, "thread_id": tid, "turns": []}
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
        rec["checks"] = scenario_checks(sid, rec, d)
        if rec["checks"]:
            rec["settled"] = rec["settled"] and all(rec["checks"].values())
            log(f"  checks={rec['checks']}")
        rec["session"] = session_row(tid, headers=headers)
        name_session(tid, name, headers=headers)
        rec["session_named"] = session_row(tid, headers=headers)
        results[sid] = rec
        (OUT / f"{sid}.json").write_text(json.dumps(rec, indent=2))
        log(f"  done: settled={rec['settled']} files={len(rec['files'])} session={rec['session_named']}")
    (OUT / "results.json").write_text(json.dumps(results, indent=2))
    log("ALL DONE")


if __name__ == "__main__":
    sel = [a for a in sys.argv[1:] if a in SCENARIOS] or list(SCENARIOS)
    main(sel)
