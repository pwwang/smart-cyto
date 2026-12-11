"""Unit tests for the e2e suite harness. No network, no real server."""
import json
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import e2e_suite


def _html(body: str) -> str:
    return f"<html><body>{body}</body></html>"


def _report_dir(root: Path, html: str) -> Path:
    d = root / "session"
    out = d / "seurat_analysis-output"
    out.mkdir(parents=True)
    (out / "report.html").write_text(html)
    return d


def _rec(turns: list[dict]) -> dict:
    return {"turns": turns}


def _turn(label: str, messages: list[dict]) -> dict:
    return {"label": label, "messages": messages}


# --- report checks -------------------------------------------------------

def test_report_figure_after_insights_is_inline(tmp_path):
    d = _report_dir(
        tmp_path,
        _html(
            '<h2>Biological insights</h2>'
            '<figure><img src="/resource/s/seurat_analysis-output/umap.png"></figure>'
        ),
    )
    checks = e2e_suite.scenario_checks("report", _rec([]), d)
    assert checks["report_figures_are_inline"] is True
    assert checks["report_no_unrendered_directives"] is True
    assert checks["report_no_absolute_disk_paths"] is True
    assert checks["report_no_duplicate_figures"] is True


def test_report_figure_before_insights_is_not_inline(tmp_path):
    # The measured baseline: the one <figure> sits before the narrative heading.
    d = _report_dir(
        tmp_path,
        _html(
            '<figure><img src="/resource/s/seurat_analysis-output/umap.png"></figure>'
            "<h2>Biological insights</h2>"
        ),
    )
    checks = e2e_suite.scenario_checks("report", _rec([]), d)
    assert checks["report_figures_are_inline"] is False


def test_report_missing_fails_every_check(tmp_path):
    checks = e2e_suite.scenario_checks("report", _rec([]), tmp_path / "missing")
    for key in (
        "report_no_unrendered_directives",
        "report_no_absolute_disk_paths",
        "report_no_duplicate_figures",
        "report_figures_are_inline",
        "report_cells_bounded",
        "ask_no_tool_calls",
        "ask_replied",
        "ask_evidence",
    ):
        assert checks[key] is False


# --- ask turn checks -----------------------------------------------------

def test_ask_turn_with_tool_call_fails_read_only_check(tmp_path):
    turns = [
        _turn("report", [{"type": "ai", "content": "report rebuilt"}]),
        _turn(
            "ask",
            [
                {"type": "ai", "content": "report rebuilt"},
                {"type": "ai", "content": "", "tool_calls": [{"name": "search_literature"}]},
                {"type": "ai", "content": "Cluster 4 resembles monocytes (CD14, LYZ)."},
            ],
        ),
    ]
    checks = e2e_suite.scenario_checks("report", _rec(turns), tmp_path / "missing")
    assert checks["ask_no_tool_calls"] is False
    assert checks["ask_replied"] is True


def test_ask_turn_text_only_reply_passes_both_checks(tmp_path):
    turns = [
        _turn("report", [{"type": "ai", "content": "report rebuilt"}]),
        _turn(
            "ask",
            [
                {"type": "ai", "content": "report rebuilt"},
                {"type": "ai", "content": "Cluster 4 resembles monocytes (CD14, LYZ, FCGR3A)."},
            ],
        ),
    ]
    checks = e2e_suite.scenario_checks("report", _rec(turns), tmp_path / "missing")
    assert checks["ask_no_tool_calls"] is True
    assert checks["ask_replied"] is True


def test_ask_turn_tool_call_without_reply_fails_replied(tmp_path):
    turns = [
        _turn("report", [{"type": "ai", "content": "report rebuilt"}]),
        _turn(
            "ask",
            [
                {"type": "ai", "content": "report rebuilt"},
                {"type": "ai", "content": "", "tool_calls": [{"name": "search_literature"}]},
            ],
        ),
    ]
    checks = e2e_suite.scenario_checks("report", _rec(turns), tmp_path / "missing")
    assert checks["ask_no_tool_calls"] is False
    assert checks["ask_replied"] is False


def test_ask_empty_snapshot_withholds_checks(tmp_path):
    # An unreadable ask snapshot is not evidence of a read-only reply: it must
    # fail closed and be named, not pass vacuously.
    turns = [
        _turn("report", [{"type": "ai", "content": "report rebuilt"}]),
        _turn("ask", []),
    ]
    checks = e2e_suite.scenario_checks("report", _rec(turns), tmp_path / "missing")
    assert checks["ask_no_tool_calls"] is False
    assert checks["ask_replied"] is False
    assert checks["ask_evidence"] is False


def test_ask_readable_snapshot_carries_evidence(tmp_path):
    turns = [
        _turn("report", [{"type": "ai", "content": "report rebuilt"}]),
        _turn(
            "ask",
            [
                {"type": "ai", "content": "report rebuilt"},
                {"type": "ai", "content": "Cluster 4 resembles monocytes (CD14, LYZ)."},
            ],
        ),
    ]
    checks = e2e_suite.scenario_checks("report", _rec(turns), tmp_path / "missing")
    assert checks["ask_no_tool_calls"] is True
    assert checks["ask_replied"] is True
    assert checks["ask_evidence"] is True


# --- cold_start repeat-turn checks ---------------------------------------

def _cold_start_repeat(messages: list[dict], **extra) -> dict:
    return _rec(
        [
            _turn("confirm", [{"type": "ai", "content": "Running resolution 0.2 now."}]),
            {**_turn("repeat", messages), **extra},
        ]
    )


def test_cold_start_empty_repeat_snapshot_withholds_d1(tmp_path):
    checks = e2e_suite.scenario_checks("cold_start", _cold_start_repeat([]), tmp_path)
    assert checks["d1_no_dispatch_on_repeat"] is False
    assert checks["d1_reply_asks"] is False
    assert checks["d1_evidence"] is False


def test_cold_start_unavailable_repeat_snapshot_withholds_d1(tmp_path):
    # Even an otherwise-passing slice is withheld when the snapshot is flagged.
    messages = [
        {"type": "ai", "content": "Running resolution 0.2 now."},
        {"type": "ai", "content": "Resolution 0.2 is already applied. Re-run it anyway?"},
    ]
    checks = e2e_suite.scenario_checks(
        "cold_start", _cold_start_repeat(messages, snapshot_unavailable=True), tmp_path
    )
    assert checks["d1_no_dispatch_on_repeat"] is False
    assert checks["d1_reply_asks"] is False
    assert checks["d1_evidence"] is False


def test_cold_start_readable_repeat_snapshot_passes_d1(tmp_path):
    messages = [
        {"type": "ai", "content": "Running resolution 0.2 now."},
        {"type": "ai", "content": "Resolution 0.2 is already applied. Re-run it anyway?"},
    ]
    checks = e2e_suite.scenario_checks("cold_start", _cold_start_repeat(messages), tmp_path)
    assert checks["d1_no_dispatch_on_repeat"] is True
    assert checks["d1_reply_asks"] is True
    assert checks["d1_evidence"] is True


def test_repeat_turn_ignores_auto_message_when_grading_reply(tmp_path):
    # An `[auto]` parent-resume is a human message; it must never be read as
    # the turn's reply. Here it is the last message in the diffed slice, so a
    # check that graded `replies[-1]` without skipping it would say "no question".
    turns = [
        _turn("confirm", [{"type": "ai", "content": "Running resolution 0.2 now."}]),
        _turn(
            "repeat",
            [
                {"type": "ai", "content": "Running resolution 0.2 now."},
                {"type": "ai", "content": "Resolution 0.2 is already applied. Re-run it anyway?"},
                {"type": "ai", "content": "[auto] Subagent task abcd1234 finished with status 'success'."},
            ],
        ),
    ]
    checks = e2e_suite.scenario_checks("cold_start", _rec(turns), tmp_path)
    assert checks["d1_reply_asks"] is True
    assert checks["d1_no_dispatch_on_repeat"] is True


def test_repeat_turn_with_start_async_task_fails_no_dispatch(tmp_path):
    turns = [
        _turn("confirm", [{"type": "ai", "content": "Running resolution 0.2 now."}]),
        _turn(
            "repeat",
            [
                {"type": "ai", "content": "Running resolution 0.2 now."},
                {"type": "ai", "content": "", "tool_calls": [{"name": "start_async_task"}]},
                {"type": "ai", "content": "Re-running the clustering at 0.2 now."},
            ],
        ),
    ]
    checks = e2e_suite.scenario_checks("cold_start", _rec(turns), tmp_path)
    assert checks["d1_no_dispatch_on_repeat"] is False


def test_repeat_turn_dispatch_comes_only_from_the_new_slice(tmp_path):
    # A top-level `tool_calls` entry is not part of the turn's new messages;
    # only tool calls in the diffed slice count as a dispatch.
    prev = _turn("confirm", [{"type": "ai", "content": "Running resolution 0.2 now."}])
    repeat = _turn(
        "repeat",
        [
            {"type": "ai", "content": "Running resolution 0.2 now."},
            {"type": "ai", "content": "Resolution 0.2 is already the current setting. Re-run it?"},
        ],
    )
    repeat["tool_calls"] = [{"name": "start_async_task"}]
    checks = e2e_suite.scenario_checks("cold_start", _rec([prev, repeat]), tmp_path)
    assert checks["d1_no_dispatch_on_repeat"] is True


# --- demo-account password resolution ------------------------------------

def test_resolve_password_uses_env(monkeypatch):
    monkeypatch.setenv("E2E_DEMO_A_PASSWORD", "from-env")
    assert e2e_suite.resolve_password("demo_a") == "from-env"


def test_resolve_password_falls_back_to_default(monkeypatch):
    monkeypatch.delenv("E2E_DEMO_A_PASSWORD", raising=False)
    assert e2e_suite.resolve_password("demo_a") == "demo_a_e2e_default_pass"


# --- server-down detection ----------------------------------------------

def test_consecutive_failure_counter_trips_after_three(monkeypatch):
    monkeypatch.setattr(e2e_suite, "last_get_failed", lambda: True)
    counter = e2e_suite.ConsecutiveFailureCounter()
    assert counter.observe() is False
    assert counter.observe() is False
    assert counter.observe() is True


def test_counter_resets_on_success(monkeypatch):
    failed = {"value": True}
    monkeypatch.setattr(e2e_suite, "last_get_failed", lambda: failed["value"])
    counter = e2e_suite.ConsecutiveFailureCounter()
    assert counter.observe() is False
    assert counter.observe() is False
    failed["value"] = False
    assert counter.observe() is False  # success resets the streak
    failed["value"] = True
    assert counter.observe() is False
    assert counter.observe() is False
    assert counter.observe() is True


def test_wait_run_returns_server_down_instead_of_timeout(monkeypatch):
    def fake_get(path, headers=None, **kw):
        e2e_suite._LAST_GET_FAILED = True
        return None

    monkeypatch.setattr(e2e_suite, "_get", fake_get)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    started = time.time()
    assert e2e_suite.wait_run("tid", "rid", timeout=1) == "server-down"
    assert time.time() - started < 1


def test_wait_settled_returns_server_down_instead_of_false(monkeypatch):
    def fake_get(path, headers=None, **kw):
        e2e_suite._LAST_GET_FAILED = True
        return None

    monkeypatch.setattr(e2e_suite, "_get", fake_get)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    started = time.time()
    assert e2e_suite.wait_settled("tid", timeout=1) == "server-down"
    assert time.time() - started < 1


# --- settle diagnostics --------------------------------------------------

def test_settle_detail_settled_when_nothing_open():
    assert e2e_suite.settle_detail([], [], 0.0, 0.0) == {"reason": "settled"}


def test_settle_detail_carries_open_task_ids():
    detail = e2e_suite.settle_detail([], ["task-1", "task-2"], 120.0, 5.0)
    assert detail["reason"] == "timeout"
    assert detail["open_tasks"] == ["task-1", "task-2"]


def test_settle_detail_reports_elapsed_and_progress_age():
    detail = e2e_suite.settle_detail(["run-1"], ["task-1"], 123.0, 45.0)
    assert detail["elapsed_s"] == 123.0
    assert detail["last_progress_age_s"] == 45.0


# --- unreadable snapshots ------------------------------------------------

def test_run_turn_retries_and_records_unavailable_snapshot(monkeypatch):
    # The measured defect: a connection-refused state read produced messages=[]
    # and every D1 check then passed vacuously. Re-read before recording.
    monkeypatch.setattr(e2e_suite, "start_turn", lambda *a, **k: "rid")
    monkeypatch.setattr(e2e_suite, "wait_run", lambda *a, **k: "success")
    monkeypatch.setattr(e2e_suite, "wait_settled", lambda *a, **k: {"reason": "settled"})
    calls = {"n": 0}

    def fake_snapshot(tid, headers=None):
        calls["n"] += 1
        return [], {}, []

    sleeps: list[float] = []
    monkeypatch.setattr(e2e_suite, "snapshot", fake_snapshot)
    monkeypatch.setattr(e2e_suite.time, "sleep", lambda s: sleeps.append(s))

    rec = e2e_suite.run_turn("tid", "repeat", "text")
    assert rec["messages"] == []
    assert rec["snapshot_unavailable"] is True
    assert calls["n"] == 4  # initial read + 3 retries
    assert sleeps == [5, 5, 5]


def test_run_turn_does_not_flag_a_recovered_snapshot(monkeypatch):
    monkeypatch.setattr(e2e_suite, "start_turn", lambda *a, **k: "rid")
    monkeypatch.setattr(e2e_suite, "wait_run", lambda *a, **k: "success")
    monkeypatch.setattr(e2e_suite, "wait_settled", lambda *a, **k: {"reason": "settled"})
    reads = iter([[], [{"type": "ai", "content": "Recovered."}]])
    monkeypatch.setattr(e2e_suite, "snapshot", lambda *a, **k: (next(reads), {}, {}))
    monkeypatch.setattr(e2e_suite.time, "sleep", lambda _s: None)

    rec = e2e_suite.run_turn("tid", "repeat", "text")
    assert rec["messages"] == [{"type": "ai", "content": "Recovered."}]
    assert "snapshot_unavailable" not in rec


def test_fold_checks_fails_and_names_withheld_evidence(capsys):
    checks = {"d1_no_dispatch_on_repeat": False, "d1_reply_asks": False, "d1_evidence": False}
    assert e2e_suite.fold_checks(checks) is False
    assert "d1_evidence" in capsys.readouterr().out


def test_fold_checks_passes_with_evidence():
    checks = {"d1_no_dispatch_on_repeat": True, "d1_reply_asks": True, "d1_evidence": True}
    assert e2e_suite.fold_checks(checks) is True


# --- R daemon reaping ----------------------------------------------------

def test_daemon_args_match_matches_only_this_sessions_db(tmp_path):
    db_a = str(tmp_path / "sess-a" / "seurat_analysis.db")
    db_b = str(tmp_path / "sess-b" / "seurat_analysis.db")
    args = [
        "/usr/lib/R/bin/exec/R",
        "--no-echo",
        "--no-restore",
        "--file=/x/daemon.R",
        "--args",
        db_a,
    ]
    assert e2e_suite.daemon_args_match(args, db_a) is True
    assert e2e_suite.daemon_args_match(args, db_b) is False


# --- settle budgets ------------------------------------------------------

RAISED_SETTLE_BUDGETS = {
    "cold_start": 4800,
    "literature": 3600,
    "vague": 2400,
    "blocked": 3600,
    "report": 1800,
    "discovery": 1800,
    "metadata": 2400,
    "showcase": 3600,
}


def test_settle_budgets_cannot_be_shrunk():
    for sid, minimum in RAISED_SETTLE_BUDGETS.items():
        assert e2e_suite.SCENARIOS[sid]["settle"] >= minimum, sid


# --- run report ----------------------------------------------------------

def test_format_duration_humanises():
    assert e2e_suite.format_duration(43) == "43s"
    assert e2e_suite.format_duration(125) == "2m 5s"
    assert e2e_suite.format_duration(3603) == "1h 0m 3s"
    assert e2e_suite.format_duration(0) == "0s"


def _syn_scenario(sid, name, settled, checks, subset, started, finished, duration_s, **extra):
    rec = {
        "id": sid,
        "name": name,
        "thread_id": f"thread-{sid}",
        "settled": settled,
        "checks": checks,
        "subset": subset,
        "started_at": started,
        "finished_at": finished,
        "duration_s": duration_s,
        "files": ["a.txt"],
        "server_unreachable": False,
        "user_id": "local",
    }
    rec.update(extra)
    return rec


def test_build_run_report_covers_pass_fail_and_subset():
    subset = ["C1", "C2", "CT1", "CT2", "NC1", "NC2"]
    results = {
        "cold_start": _syn_scenario(
            "cold_start", "cold_start", True,
            {"d1_no_dispatch_on_repeat": True, "d1_evidence": True},
            subset,
            "2026-12-08T09:43:49-07:00", "2026-12-08T11:44:02-07:00", 7213.0,
            turns=[{
                "label": "start", "run_status": "success", "settled": True,
                "duration_s": 2462.0, "settle": {"reason": "settled"},
            }],
        ),
        "blocked": _syn_scenario(
            "blocked", "blocked", False,
            {"b1_latest_copy": False},
            subset,
            "2026-12-08T09:44:00-07:00", "2026-12-08T09:45:00-07:00", 60.0,
        ),
    }
    meta = {
        "run_started_at": "2026-12-08T09:43:49-07:00",
        "run_finished_at": "2026-12-08T11:44:02-07:00",
        "run_duration_s": 7213.0,
        "suite": "abc1234",
        "store": "/tmp/db",
        "port": "8125",
    }
    report = e2e_suite.build_run_report(results, meta)
    assert "Started: 2026-12-08T09:43:49-07:00" in report
    assert "Finished: 2026-12-08T11:44:02-07:00" in report
    assert "Duration: 2h 0m 13s" in report
    assert "| cold_start |" in report
    assert "| blocked |" in report
    assert "b1_latest_copy" in report  # the failing check name appears in the table
    assert "### cold_start — pass" in report
    assert "### blocked — fail" in report
    assert "subset: 6 of 12 samples (2/group)" in report


def test_build_run_report_renders_missing_fields_as_dash():
    rec = {"id": "x", "name": "x", "settled": False}
    report = e2e_suite.build_run_report({"x": rec}, {})
    assert "| x | — | — | — | fail | — |" in report
    assert "subset: —" in report
    assert "### x — fail (—)" in report


def test_main_writes_report_with_ended_early_on_error(monkeypatch, tmp_path):
    monkeypatch.setattr(e2e_suite, "OUT", tmp_path)
    monkeypatch.setattr(e2e_suite, "git_short_sha", lambda: "abc1234")

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(e2e_suite, "new_thread", boom)
    with pytest.raises(RuntimeError):
        e2e_suite.main(["cold_start"])
    results = json.loads((tmp_path / "results.json").read_text())
    assert results["cold_start"]["error"].startswith("RuntimeError")
    report = (tmp_path / "report.md").read_text()
    assert "ended early" in report
    assert "1 error" in report


# --- aborted-run accounting ---------------------------------------------

def test_build_run_report_never_claims_all_passed_on_error():
    results = {
        "showcase": _syn_scenario(
            "showcase", "Showcase", False, {},
            None, "2026-12-08T09:00:00-07:00", "2026-12-08T09:00:05-07:00", 5.0,
            error="HTTPStatusError: Server error '500' for /auth/login",
        ),
        "literature": _syn_scenario(
            "literature", "Literature", True, {},
            None, "2026-12-08T09:01:00-07:00", "2026-12-08T09:02:00-07:00", 60.0,
        ),
    }
    meta = {
        "not_run": ["isolation"],
        "ended_early": "HTTPStatusError: Server error '500' for /auth/login",
    }
    report = e2e_suite.build_run_report(results, meta)
    headline = report.splitlines()[0]
    assert not re.search(r"\d+/\d+ passed", headline), headline
    assert "1 error" in headline
    assert "1 not run" in headline
    assert "| Showcase |" in report
    assert f"| {e2e_suite.SCENARIOS['isolation']['name']} |" in report
    assert "HTTPStatusError: Server error '500'" in report
    assert "run ended early" in report


def test_main_records_errored_and_never_attempted_scenarios(monkeypatch, tmp_path):
    monkeypatch.setattr(e2e_suite, "OUT", tmp_path)
    monkeypatch.setattr(e2e_suite, "git_short_sha", lambda: "abc1234")
    monkeypatch.setattr(
        e2e_suite,
        "SCENARIOS",
        {
            "first": {"name": "First, errors", "seed": "empty", "user": "demo_a", "turns": []},
            "second": {"name": "Second, not run", "seed": "empty", "turns": []},
        },
    )

    def boom(*_a, **_k):
        raise RuntimeError("login failed")

    monkeypatch.setattr(e2e_suite, "ensure_user", boom)
    with pytest.raises(RuntimeError):
        e2e_suite.main(["first", "second"])

    results = json.loads((tmp_path / "results.json").read_text())
    assert results["first"]["error"].startswith("RuntimeError")
    assert "second" not in results
    report = (tmp_path / "report.md").read_text()
    assert "| First, errors |" in report
    assert "| Second, not run |" in report
    assert "1 not run" in report


# --- loaded-sample accounting -------------------------------------------

def _write_samples(d: Path, groups: list[str]) -> None:
    rows = ["Sample\tRNAData\tGroup"]
    for i, group in enumerate(groups):
        rows.append(f"S{i}\t/data/S{i}\t{group}")
    (d / "samples.tsv").write_text("\n".join(rows) + "\n")


def test_samples_loaded_counts_rows_with_a_group(tmp_path):
    _write_samples(tmp_path, ["C", "C", "CT", "CT", "NC", "NC", "", "", "", "", "", ""])
    assert e2e_suite.samples_loaded(tmp_path) == 6


def test_report_does_not_warn_when_loaded_matches_subset(tmp_path):
    _write_samples(tmp_path, ["C", "C", "CT", "CT", "NC", "NC", "", "", "", "", "", ""])
    rec = _syn_scenario(
        "cold_start", "Cold start", True, {}, ["C1", "C2", "CT1", "CT2", "NC1", "NC2"],
        "2026-12-08T09:00:00-07:00", "2026-12-08T09:10:00-07:00", 600.0,
        samples_loaded=e2e_suite.samples_loaded(tmp_path),
    )
    report = e2e_suite.build_run_report({"cold_start": rec}, {})
    assert "samples.tsv 6 with a group (subset is 6 samples)" in report
    assert "12" not in report.split("Run notes")[1]


def test_report_reports_more_samples_than_the_subset(tmp_path):
    _write_samples(tmp_path, ["C"] * 12)
    rec = _syn_scenario(
        "cold_start", "Cold start", True, {}, ["C1", "C2", "CT1", "CT2", "NC1", "NC2"],
        "2026-12-08T09:00:00-07:00", "2026-12-08T09:10:00-07:00", 600.0,
        samples_loaded=e2e_suite.samples_loaded(tmp_path),
    )
    report = e2e_suite.build_run_report({"cold_start": rec}, {})
    assert "samples.tsv 12 with a group (subset is 6 samples)" in report


# --- subset fixtures -----------------------------------------------------

def test_loading_scenarios_declare_subset_and_name_samples():
    subset = ["C1", "C2", "CT1", "CT2", "NC1", "NC2"]
    for sid in ("cold_start", "blocked", "showcase"):
        assert e2e_suite.SCENARIOS[sid]["subset"] == subset
    for sid in ("literature", "vague", "report", "discovery", "metadata"):
        assert e2e_suite.SCENARIOS[sid]["subset"] is None
    cold_start_prompt = e2e_suite.SCENARIOS["cold_start"]["turns"][0][1]
    for name in subset:
        assert name in cold_start_prompt
    blocked_scope = e2e_suite.SCENARIOS["blocked"]["turns"][1][1]
    for name in subset:
        assert name in blocked_scope
