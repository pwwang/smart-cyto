"""Per-stage summaries, persisted for the report (DESIGN.md stage 14).

Each stage tool records the summary it already returns, so ``build_report``
can show the numbers behind the ``commands`` timeline. One JSON file per
session: ``<session dir>/seurat_analysis-output/stage_summaries.json``,
``{stage: payload}``.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from src.mcp_server.utils import session_dir, workdir

STAGES = ("qc", "contamination", "doublets", "prep", "clustering", "annotation")
FILENAME = "stage_summaries.json"


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, stage: str, payload: dict) -> None:
    data = _read(path)
    data[stage] = payload
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, default=str, indent=2))
    tmp.replace(path)


def read(session_id: str) -> dict:
    """``{stage: payload}``; ``{}`` for a missing or unreadable file."""
    return _read(session_dir(session_id) / "seurat_analysis-output" / FILENAME)


async def record(session_id: str, stage: str, payload: dict) -> None:
    """Best-effort: a failed write never fails the tool that produced it."""
    if not isinstance(payload, dict):
        return
    path = (await workdir(session_id)) / "seurat_analysis-output" / FILENAME
    try:
        await asyncio.to_thread(_write, path, stage, payload)
    except Exception:
        pass
