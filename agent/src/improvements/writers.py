"""Write proposal artifacts: drafted R function, guidance note, skill."""

from __future__ import annotations

import json
import re
from pathlib import Path

from src.improvements.paths import artifacts_dir

_SEURAT_DOCS = Path(__file__).resolve().parents[1] / "mcp_server" / "seurat"


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40] or "item"


def _literals(code: str) -> list[str]:
    found = re.findall(r"\b\d+(?:\.\d+)?\b|\"[^\"]*\"|'[^']*'", code)
    seen, out = set(), []
    for value in found:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out[:12]


def write_function_proposal(
    user_id: str,
    key: str,
    occurrences: list[dict],
    signature: tuple[str, ...] | list[str],
) -> Path:
    d = artifacts_dir("functions", key, user_id)
    body = occurrences[-1]["code"].strip("\n")
    literals = _literals(body)
    header = [
        f"# Draft function generated from {len(occurrences)} run_r_code calls.",
        "# It is NOT active until approve_improvement() installs it.",
    ]
    if literals:
        header.append("# TODO: parameterise these literals: " + ", ".join(literals))
    (d / "candidate.R").write_text(
        "\n".join(header)
        + f"\nsmartcyto_ufn_{key} <- function(seurat_obj) {{\n"
        + "\n".join("  " + line for line in body.splitlines())
        + "\n}\n"
    )
    sessions = sorted({o["session_id"] for o in occurrences})
    (d / "candidate.md").write_text(
        f"{slugify(key)}\n\n"
        "Description:\n\n"
        f"     Extracted from {len(occurrences)} run_r_code calls across "
        f"{len(sessions)} session(s). Calls: {', '.join(signature) or 'n/a'}.\n\n"
        "Usage:\n\n"
        f"     smartcyto_ufn_{key}(seurat_obj)\n\n"
        "Arguments:\n\n"
        "     seurat_obj: A Seurat object — the session's active object.\n\n"
        "Value:\n\n"
        "     Whatever the recorded snippet returns. Review before use.\n"
    )
    (d / "evidence.json").write_text(
        json.dumps(
            {
                "key": key,
                "signature": list(signature),
                "sessions": sessions,
                "occurrences": [
                    {"id": o.get("id"), "session_id": o.get("session_id"), "ts": o.get("ts")}
                    for o in occurrences
                ],
            },
            indent=2,
        )
    )
    return d


def _catalog_usage(function_name: str) -> str:
    doc = _SEURAT_DOCS / f"{function_name}.md"
    if not doc.exists():
        return "(no catalog entry for this function)"
    text = doc.read_text()
    match = re.search(r"^Usage:\s*$(.*?)^Arguments:", text, re.S | re.M)
    if match:
        return "Usage:\n\n" + match.group(1).strip()
    return "(usage block not found)"


def write_guidance_proposal(
    user_id: str,
    key: str,
    function_name: str,
    error_class: str,
    failures: list[dict],
) -> Path:
    d = artifacts_dir("guidance", key, user_id)
    rows = [
        f"| {f.get('ts', '')} | {f.get('session_id', '')} | `{f.get('args_json', '')}` | "
        f"{str(f.get('error_text', '')).strip()[:120]} |"
        for f in failures
    ]
    (d / "guidance.md").write_text(
        f"# Guidance: {function_name} — {error_class}\n\n"
        f"Observed {len(failures)} failed call(s) with this class.\n\n"
        "| When | Session | Arguments | Error |\n|---|---|---|---|\n"
        + "\n".join(rows)
        + "\n\n## Correct usage, from the catalog\n\n```\n"
        + _catalog_usage(function_name)
        + "\n```\n\n## Checklist\n\n"
        "- Check every argument name against the catalog before calling.\n"
        "- Quote string values; do not pass numbers as strings.\n"
        "- Prefer `get_seurat_function_args` over guessing.\n"
    )
    (d / "evidence.json").write_text(
        json.dumps(
            {
                "function": function_name,
                "error_class": error_class,
                "failures": [
                    {"id": f.get("id"), "session_id": f.get("session_id"),
                     "ts": f.get("ts"), "args": f.get("args_json")}
                    for f in failures
                ],
            },
            indent=2,
        )
    )
    return d


def write_skill_proposal(
    user_id: str, key: str, sequence: list[str], sessions: list[str]
) -> Path:
    d = artifacts_dir("skills", key, user_id)
    steps = "\n".join(f"{i}. `{tool}`" for i, tool in enumerate(sequence, 1))
    (d / "SKILL.md").write_text(
        "---\n"
        f"name: {key}\n"
        "description: Repeated analysis sequence observed in this account.\n"
        "when_to_use: When the same staged analysis is requested again.\n"
        "---\n\n"
        f"# {key}\n\n"
        f"Observed in {len(sessions)} sessions: {', '.join(sessions)}\n\n"
        f"## Steps\n\n{steps}\n\n"
        "## Notes\n\n"
        "Each step's artifacts (object, sidecar, tables) are prerequisites for the next.\n"
    )
    (d / "evidence.json").write_text(
        json.dumps({"sequence": sequence, "sessions": sessions}, indent=2)
    )
    return d
