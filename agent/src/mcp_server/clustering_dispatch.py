"""Parent-side guard on the clustering dispatch itself.

``run_seurat_clustering`` already refuses a re-run at resolutions the persisted
object was clustered at, but the parent agent never calls that tool — it
delegates to ``clustering_agent`` via ``start_async_task``. The guard must run
at that dispatch point, where the parent makes the decision, or it never sees
the request at all.

This module is the check the async-dispatch patch applies to
``start_async_task``. It only blocks a conservative, unambiguous case: a
``clustering_agent`` task whose description names resolutions that are *all*
already recorded on the session's object. A description with no explicit
resolution, an unknown resolution, or an explicit ``force_rerun`` passes
through untouched.
"""

from __future__ import annotations

import re

CLUSTERING_AGENT = "clustering_agent"

# `resolution 0.8`, `resolutions: [0.5, 1]`, `resolution = 0.8`. Conservative:
# only the first number run after the word is read, so a description without
# an explicit value (or phrased unusually) is never blocked.
_RESOLUTION_RE = re.compile(
    r"resolution[s]?\s*(?:=|:)?\s*\[?([0-9][0-9., \t]*)", re.IGNORECASE
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_FORCE_RERUN_RE = re.compile(r"\bforce[_ -]?rerun\b", re.IGNORECASE)


def _parse_resolutions(description: str) -> list[float]:
    """Resolutions named in a task description, or ``[]`` when none parse."""
    return [
        float(token)
        for match in _RESOLUTION_RE.finditer(description)
        for token in _NUMBER_RE.findall(match.group(1))
    ]


def _recorded_resolutions(session_id: str) -> list[float]:
    """The session object's recorded resolutions ([] when unknown)."""
    # Imported lazily: this module is loaded from the patch layer before the
    # MCP package's tool modules, and `_recorded_resolutions` is the helper
    # the round-1 tool guard added — one implementation, both callers.
    from src.mcp_server.seurat_prep import _recorded_resolutions as recorded
    from src.mcp_server.utils import active_qs2_path, session_dir

    return recorded(active_qs2_path(session_dir(session_id)))


def duplicate_clustering_dispatch(
    subagent_type: str, description: str, session_id: str
) -> dict | None:
    """Refuse a clustering dispatch that only repeats recorded resolutions.

    Returns the tool-shaped error response, or ``None`` to dispatch normally.
    Any uncertainty (other agent, no explicit resolution, unreadable sidecar,
    a resolution the object has not run, ``force_rerun``) means pass through.
    """
    if subagent_type != CLUSTERING_AGENT or not session_id:
        return None
    if _FORCE_RERUN_RE.search(description):
        return None

    requested = _parse_resolutions(description)
    if not requested:
        return None

    recorded = _recorded_resolutions(session_id)
    if not recorded or not set(requested) <= set(recorded):
        return None

    applied = ", ".join(f"{value:g}" for value in sorted(set(requested) & set(recorded)))
    alternatives = [
        value for value in (0.2, 0.5, 1.0, 1.5) if value not in set(recorded)
    ]
    suggestion = alternatives[0] if alternatives else max(recorded) * 2
    return {
        "status": "error",
        "guard": "duplicate-clustering",
        "content": (
            f"Clustering already ran at resolution(s) {applied}, recorded on "
            f"the persisted object — an identical re-run would reproduce the "
            f"same partition, so nothing was dispatched. Ask the user which "
            f"they mean: a different resolution, e.g. {suggestion:g}, or the "
            f"deliberate deterministic re-run, expressed by saying "
            f"`force_rerun` in the task description."
        ),
    }
