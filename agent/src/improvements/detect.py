"""Detectors over the per-user journal. Deterministic; no model calls."""

from __future__ import annotations

import hashlib
import time

from src.improvements import journal, proposals, similarity, writers

MIN_R_OCCURRENCES = 3
SIMILARITY_THRESHOLD = 0.85
MIN_CODE_CHARS = 20
RETRY_WINDOW_SECONDS = 600
SCAN_LIMIT = 500

_LAST_SCAN: dict[str, float] = {}
SCAN_INTERVAL_SECONDS = 20


def _within_retry_window(earlier: str, later: str) -> bool:
    from datetime import datetime

    try:
        a = datetime.fromisoformat(earlier)
        b = datetime.fromisoformat(later)
    except ValueError:
        return False
    return abs((b - a).total_seconds()) <= RETRY_WINDOW_SECONDS


def _distinct(rows: list[dict], key_fields: tuple[str, ...]) -> list[dict]:
    """Keep the first of a run of identical calls inside the retry window."""
    kept: list[dict] = []
    for row in sorted(rows, key=lambda r: r["ts"]):
        key = tuple(row.get(f, "") for f in key_fields)
        duplicate = False
        for prev in reversed(kept):
            if tuple(prev.get(f, "") for f in key_fields) != key:
                continue
            if _within_retry_window(prev["ts"], row["ts"]):
                duplicate = True
            break
        if not duplicate:
            kept.append(row)
    return kept


def function_key(medoid: str) -> str:
    return hashlib.sha1(medoid.encode("utf-8")).hexdigest()[:12]


def detect_function_candidates(user_id: str) -> list[dict]:
    rows = [
        r
        for r in journal.calls(user_id, tool="run_r_code", limit=SCAN_LIMIT)
        if r["ok"] and len(r["code_norm"]) >= MIN_CODE_CHARS
    ]
    clusters: list[dict] = []
    for row in rows:
        for cluster in clusters:
            if similarity.jaccard(row["code_norm"], cluster["medoid"]) >= SIMILARITY_THRESHOLD:
                cluster["rows"].append(row)
                break
        else:
            clusters.append({"medoid": row["code_norm"], "rows": [row]})

    created: list[dict] = []
    for cluster in clusters:
        occurrences = _distinct(cluster["rows"], ("session_id", "code_hash"))
        if len(occurrences) < MIN_R_OCCURRENCES:
            continue
        key = function_key(cluster["medoid"])
        if proposals.exists(user_id, "function", key):
            continue
        sig = similarity.signature(cluster["medoid"])
        directory = writers.write_function_proposal(user_id, key, occurrences, sig)
        created.append(
            proposals.create(
                user_id,
                "function",
                key,
                {
                    "occurrences": len(occurrences),
                    "sessions": sorted({o["session_id"] for o in occurrences}),
                    "signature": list(sig),
                },
                str(directory),
            )
        )
    return created


MIN_PARAM_FAILURES = 2


def guidance_key(function_name: str, error_class: str) -> str:
    safe = "".join(c if c.isalnum() else "-" for c in function_name.lower())
    return f"{safe}__{error_class or 'other'}"


def detect_guidance_candidates(user_id: str) -> list[dict]:
    rows = [
        r
        for r in journal.calls(user_id, tool="call_seurat_function", limit=SCAN_LIMIT)
        if not r["ok"] and r["function_name"]
    ]
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        groups.setdefault((row["function_name"], row["error_class"] or "other"), []).append(row)

    created: list[dict] = []
    for (function_name, error_class), items in groups.items():
        occurrences = _distinct(items, ("session_id", "args_json"))
        if len(occurrences) < MIN_PARAM_FAILURES:
            continue
        key = guidance_key(function_name, error_class)
        if proposals.exists(user_id, "guidance", key):
            continue
        directory = writers.write_guidance_proposal(
            user_id, key, function_name, error_class, occurrences
        )
        created.append(
            proposals.create(
                user_id,
                "guidance",
                key,
                {
                    "function": function_name,
                    "error_class": error_class,
                    "failures": len(occurrences),
                },
                str(directory),
            )
        )
    return created


MIN_SEQUENCE_OCCURRENCES = 3
SEQUENCE_MIN = 3
SEQUENCE_MAX = 6

BEHAVIOUR_TOOLS = {
    "discover_dataset", "prepare_dataset",
    "load_seurat", "run_qc", "run_contam_correction", "run_doublet_detection",
    "run_seurat_prep", "run_seurat_clustering", "get_cluster_markers",
    "set_cell_types", "run_de", "run_enrichment",
    "subset_seurat_object", "call_seurat_function", "run_r_code",
    "call_scplotter_function", "build_report",
}


def _collapse(sequence: list[str]) -> list[str]:
    out: list[str] = []
    for tool in sequence:
        if not out or out[-1] != tool:
            out.append(tool)
    return out


def _contains(longer: tuple[str, ...], shorter: tuple[str, ...]) -> bool:
    n = len(shorter)
    return any(longer[i:i + n] == shorter for i in range(len(longer) - n + 1))


def detect_skill_candidates(user_id: str) -> list[dict]:
    rows = [
        r
        for r in journal.calls(user_id, limit=2000)
        if r["tool"] in BEHAVIOUR_TOOLS and r["ok"]
    ]
    by_session: dict[str, list[str]] = {}
    for row in rows:
        by_session.setdefault(row["session_id"], []).append(row["tool"])

    support: dict[tuple[str, ...], set[str]] = {}
    for session, tools in by_session.items():
        sequence = _collapse(tools)
        for n in range(SEQUENCE_MIN, SEQUENCE_MAX + 1):
            for i in range(len(sequence) - n + 1):
                support.setdefault(tuple(sequence[i:i + n]), set()).add(session)

    keep = {g: s for g, s in support.items() if len(s) >= MIN_SEQUENCE_OCCURRENCES}
    maximal = {
        g: s
        for g, s in keep.items()
        if not any(h != g and _contains(h, g) and keep[h] == s for h in keep)
    }

    created: list[dict] = []
    for gram, sessions in maximal.items():
        key = f"{gram[0]}--{gram[-1]}--" + hashlib.sha1(">".join(gram).encode()).hexdigest()[:8]
        if proposals.exists(user_id, "skill", key):
            continue
        directory = writers.write_skill_proposal(
            user_id, key, list(gram), sorted(sessions)
        )
        created.append(
            proposals.create(
                user_id,
                "skill",
                key,
                {"sequence": list(gram), "sessions": sorted(sessions)},
                str(directory),
            )
        )
    return created


def on_call_recorded(user_id: str, session_id: str) -> list[dict]:
    """Run all detectors, at most once per ``SCAN_INTERVAL_SECONDS`` per user."""
    moment = time.monotonic()
    if moment - _LAST_SCAN.get(user_id, 0.0) < SCAN_INTERVAL_SECONDS:
        return []
    _LAST_SCAN[user_id] = moment
    created = (
        detect_function_candidates(user_id)
        + detect_guidance_candidates(user_id)
        + detect_skill_candidates(user_id)
    )
    return created
