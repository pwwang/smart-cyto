from __future__ import annotations

"""MCP tools for the main agent"""

"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.
"""
from datetime import datetime, timezone
import asyncio
import csv
import hashlib
import html as html_lib
import json
import math
import os
import re
import sqlite3
import tempfile
from pathlib import Path, PurePosixPath
from functools import lru_cache

from mcp.server.fastmcp import FastMCP
from src.mcp_server import artifacts, http, identity, literature, stage_summaries, utils
from src.mcp_server import improvement_tools
from src.improvements.instrument import recorded_tool
from src.mcp_server.param_guard import check_or_reject
from src.mcp_server.utils import (
    active_qs2_path, active_sidecar_path,
    sample_key,
    samples_table_path, write_samples_table, build_samples_table_preview,
    call_rfunction, workdir,
)

SEURAT_FUNCTIONS_PATH = Path(__file__).parent / "seurat" / "functions.json"
SCPLOTTER_FUNCTIONS_PATH = Path(__file__).parent / "scplotter" / "functions.json"


@lru_cache()
def _get_seurat_functions() -> dict:
    """Get Seurat functions from the catalog"""
    with SEURAT_FUNCTIONS_PATH.open() as f:
        return json.load(f)


@lru_cache()
def _get_scplotter_functions() -> dict:
    """Get scplotter functions from the catalog"""
    with SCPLOTTER_FUNCTIONS_PATH.open() as f:
        return json.load(f)

mcp = FastMCP("SmartCyto Tools for the main agent", mount_path="/main")

# Session files live with the MCP server: their listing, preview and
# /resource routes ship with it, and the agent app proxies here.
artifacts.register(mcp)
identity.register_admin_routes(mcp)
literature.register(mcp)
improvement_tools.register(mcp)


@mcp.tool()
def get_current_time() -> str:
    """Return the current UTC time in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _merge_clinical_by_sample_key(df, clinical):
    """Left-merge ``clinical`` columns onto ``df`` by canonical Sample key.

    ``Sample`` is matched through :func:`sample_key` so numeric-looking labels
    read as different dtypes still align, while leading-zero/string labels stay
    verbatim. Blank/NA Sample rows never match (or cross-match) each other, and
    the table's original Sample values are kept.
    """
    import pandas as pd

    key_col = "__sample_key__"
    while key_col in df.columns or key_col in clinical.columns:
        key_col += "_"

    right = clinical.copy()
    right[key_col] = right["Sample"].map(sample_key)
    right = right.loc[right[key_col].notna()].drop(columns=["Sample"])

    left = df.copy()
    left[key_col] = left["Sample"].map(sample_key)
    merged = left.merge(right, on=key_col, how="left")
    return merged.drop(columns=[key_col])


@mcp.tool()
async def edit_sampletable(
    clinical_file: str | None = None,
    group_assignments: dict[str, str] | None = None,
    session_id: str = "",
) -> dict:
    """Add clinical/meta information/columns to a session's sample table.

    Two modes:
    - File mode: provide a path to a TSV/CSV with a 'Sample' column to merge.
    - Group mode: provide a dict mapping sample names to group labels.

    At least one of clinical_file or group_assignments must be provided.

    Args:
        clinical_file: Path to a TSV/CSV file with clinical data.
        group_assignments: Dict of {sample_name: group_label}.

    Returns:
        Dict with updated preview, column names, and group counts.
    """
    import pandas as pd

    if not session_id:
        return {"error": "session_id is required but was not provided."}

    if clinical_file is None and group_assignments is None:
        return {
            "error": "Either clinical_file or group_assignments must be provided."
        }

    table_path = await samples_table_path(session_id)
    if not table_path.exists():
        return {
            "error": f"No sample table found for session '{session_id}'. "
            f"Run the `sampletable_agent` (discover_dataset) first."
        }

    try:
        # Read Sample as text so numeric-looking labels ("71") and leading
        # zeros ("02") survive verbatim; keys are compared canonically.
        df = pd.read_csv(table_path, sep="\t", dtype={"Sample": str})
    except Exception as e:
        return {"error": f"Error reading sample table: {e}"}

    if clinical_file:
        try:
            if clinical_file.endswith(".csv"):
                clinical = pd.read_csv(clinical_file, dtype={"Sample": str})
            else:
                clinical = pd.read_csv(
                    clinical_file, sep="\t", dtype={"Sample": str}
                )

            if "Sample" not in clinical.columns:
                return {
                    "error": "Clinical file must have a 'Sample' column."
                }

            df = _merge_clinical_by_sample_key(df, clinical)
        except Exception as e:
            return {"error": f"Error reading clinical file: {e}"}

    if group_assignments:
        sample_keys = df["Sample"].map(sample_key)
        known_keys = {key for key in sample_keys if key is not None}
        assignments: dict[str, str] = {}
        unmatched = []
        for sample, group in group_assignments.items():
            key = sample_key(sample)
            if key is None or key not in known_keys:
                unmatched.append(sample)
                continue
            assignments[key] = group
        if unmatched:
            return {
                "error": f"Some samples in group_assignments not found "
                f"in sample table: {unmatched}"
            }
        # Blank/NA Sample rows have no canonical key and stay unassigned.
        df["Group"] = [
            assignments.get(key) if key is not None else None
            for key in sample_keys
        ]

    await write_samples_table(df, session_id)

    group_counts = None
    if "Group" in df.columns:
        group_counts = df["Group"].value_counts().to_dict()

    return {
        "preview": build_samples_table_preview(df),
        "columns": df.columns.tolist(),
        "group_counts": group_counts,
        "message": "Clinical info added successfully.",
    }


@mcp.tool()
def list_seurat_functions() -> str:
    """List available Seurat analysis functions and their descriptions.

    Returns:
        A list of function names with their descriptions.
    """
    out = []
    for key, val in _get_seurat_functions().items():
        out.append(f"- {key}: {val}")
    return "\n".join(out)


@mcp.tool()
def validate_seurat_function(func: str) -> bool:
    """Validate whether a function name is in the Seurat analysis catalog.

    Args:
        func: The function name to validate.

    Returns:
        True if the function is in the catalog, False otherwise.
    """
    return func in _get_seurat_functions()


@mcp.tool()
def get_seurat_function_args(func: str) -> str:
    """Get the documentation (parameters) for a Seurat analysis function.

    Args:
        func: The name of the Seurat function (e.g. "NormalizeData").

    Returns:
        The R documentation text for the function, listing all parameters.
    """
    func_file = Path(__file__).parent / "seurat" / f"{func}.md"
    if not func_file.exists():
        return f"No documentation found for '{func}'."
    out = func_file.read_text()
    out += (
        "\n\nFootnotes:\n\n"
        "     Arguments that are not plain JSON values — R ranges/expressions\n\n"
        "     such as ``1:30``, or references to in-memory objects — must be\n\n"
        "     passed as strings with the ``r:`` prefix, e.g. ``\"dims\": \"r:1:30\"``.\n\n"
        "     A bare ``\"1:30\"`` is passed verbatim as a string and fails inside R.\n"
    )
    return out


@mcp.tool()
async def get_seurat_object_status(session_id: str = "") -> dict:
    """Check whether a prepared Seurat object (``seurat_object.qs2``) exists for this session.

    The Seurat object produced by ``load_seurat`` (via the
    ``preprocessing_agent``), overwritten by ``run_seurat_prep`` /
    ``run_seurat_clustering`` and re-saved by every
    modifying call is persisted to ``seurat_object.qs2`` in the session's
    working directory, alongside a ``seurat_object.json`` sidecar written at
    save time.
    Call this BEFORE deciding how to get the Seurat object:

    - ``found`` — a persisted object exists; analysis can start directly
      (``call_seurat_function`` / ``call_scplotter_function`` reload it from
      the file automatically). Do NOT delegate loading again. The content
      also carries the ``stage`` recorded at save time (``loaded`` after
      ``load_seurat``, ``prepared`` after ``run_seurat_prep`` /
      ``run_seurat_clustering``, ``modified`` after a modifying analysis
      call) together with ``has_clusters`` (whether the clustering step has
      run — ``stage`` alone cannot say, since clustering saves ``prepared``)
      and ``reductions``; when the sidecar is missing or unreadable the stage
      is reported as ``unknown``. ``has_celltype`` (with ``n_celltypes``) says
      whether the object carries an LLM-derived ``celltype`` column from the
      ``celltype_annotation`` subagent — when it does, ``group.by =
      "celltype"`` works in ``call_scplotter_function`` and analysis can be
      grouped by cell type.

      **``commands`` is the authoritative stage record** — the names in the
      object's ``commands`` slot, in the order the stages ran (e.g.
      ``LoadSeuratSamples``, ``PerformSeuratQC``, ``NormalizeData.RNA``, …,
      ``FindClusters``, ``RunSeuratCellTypeAnnotation``,
      ``RunSeuratDEAnalysis``). Every stage-writing step appends its own
      name, so it says exactly which stages are done; plan from it, not from
      ``stage``. Empty when the sidecar predates this field.
    - ``not_found`` — no persisted object yet; delegate loading + QC to the
      ``preprocessing_agent`` first.

    Args:
        session_id: Session ID provided in your task description.

    Returns:
        Dict with status and content keys. On ``found``, also ``stage``,
        ``saved_at``, ``commands``, ``has_clusters``, ``reductions``,
        ``has_celltype`` and ``n_celltypes``; when clustering has run, also
        ``resolutions`` (and ``clustered_at`` when recorded).
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return {
            "status": "not_found",
            "content": (
                "No seurat_object.qs2 for this session yet. Delegate Seurat "
                "loading + QC to the preprocessing_agent (start_async_task with "
                "subagent_type=\"preprocessing_agent\") before analysis."
            ),
        }
    stat = qs2_file.stat()
    is_subset = qs2_file.name == "seurat_object_subset.qs2"
    active_file = qs2_file.name

    # The sidecar written by smartcyto_save_seurat records what the object
    # contains; without it (older session, or an unreadable file) the stage
    # is simply unknown — the found/not_found behaviour is unchanged.
    sidecar = qs2_file.with_suffix(".json")
    stage, saved_at, has_clusters, reductions = "unknown", "", None, []
    has_celltype, n_celltypes = None, 0
    n_cells, n_features = None, None
    resolutions: list[float] = []
    clustered_at = ""
    n_clusters = None
    commands: list[str] = []
    try:
        meta = json.loads(sidecar.read_text())
        stage = meta.get("stage", "unknown")
        saved_at = meta.get("saved_at", "")
        commands = list(meta.get("commands") or [])
        has_clusters = meta.get("has_clusters")
        reductions = meta.get("reductions", [])
        has_celltype = meta.get("has_celltype")
        n_celltypes = meta.get("n_celltypes", 0)
        n_cells = meta.get("n_cells")
        n_features = meta.get("n_features")
        clustered_at = meta.get("clustered_at", "")
        n_clusters = meta.get("n_clusters")
        raw = meta.get("resolutions") or []
        try:
            resolutions = [float(v) for v in (
                raw if isinstance(raw, (list, tuple)) else [raw]
            )]
        except (TypeError, ValueError):
            resolutions = []
    except Exception:
        pass

    # No sidecar ⇒ keep today's message exactly; the stage is simply unknown.
    subset_msg = ""
    if is_subset:
        full_note = (
            " (full seurat_object.qs2 is preserved on disk)."
            if (wdir / "seurat_object.qs2").exists()
            else "."
        )
        subset_msg = f" Active object is the subset{full_note}"
    dims_msg = ""
    if n_cells is not None and n_features is not None:
        dims_msg = f" Dimensions: {n_cells:,} cells x {n_features:,} features."
    elif n_cells is not None:
        dims_msg = f" Cells: {n_cells:,}."
    stage_msg = ""
    if stage != "unknown":
        stage_msg = f" Stage: {stage} (clusters: {'yes' if has_clusters else 'no'}"
        if reductions:
            stage_msg += f", reductions: {', '.join(reductions)}"
        stage_msg += ")."
    commands_msg = ""
    if commands:
        commands_msg = f" Stages recorded: {', '.join(commands)}."
    celltype_msg = ""
    if has_celltype:
        celltype_msg = (
            f" Cell types: annotated ({n_celltypes} in the `celltype` column) —"
            " the annotation is an LLM-derived proposal, not ground truth."
        )
    # Clustering is cheap to re-run and deterministic at a fixed resolution,
    # so the parent can see — before deciding to delegate — that an identical
    # re-run would reproduce the same partition.
    clustered_msg = ""
    if resolutions:
        at = ", ".join(f"{value:g}" for value in sorted(set(resolutions)))
        counted = f" ({n_clusters} clusters)" if isinstance(n_clusters, int) else ""
        repeat = (
            f"Re-clustering at {at} reproduces the identical partition; ask "
            "the user before doing so."
            if len(set(resolutions)) == 1
            else "Re-clustering at those resolutions reproduces the identical "
            "partition; ask the user before doing so."
        )
        clustered_msg = f" Clustered at resolution(s) {at}{counted}. {repeat}"

    response = {
        "status": "found",
        "content": (
            f"{active_file} exists ({stat.st_size / 1e6:.1f} MB, updated "
            f"{datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()})."
            f"{subset_msg}{dims_msg}{stage_msg}{commands_msg}{celltype_msg}"
            f"{clustered_msg} "
            "The Seurat object is prepared — analysis can start directly."
        ),
        "stage": stage,
        "saved_at": saved_at,
        "commands": commands,
        "has_clusters": has_clusters,
        "reductions": reductions,
        "has_celltype": has_celltype,
        "n_celltypes": n_celltypes,
        "n_cells": n_cells,
        "n_features": n_features,
        "is_subset": is_subset,
        "active_file": active_file,
    }
    if resolutions:
        response["resolutions"] = resolutions
        if clustered_at:
            response["clustered_at"] = clustered_at
    return response


@mcp.tool()
@recorded_tool("call_seurat_function")
async def call_seurat_function(
    function_name: str = "",
    params: str = "{}",
    session_id: str = "",
) -> dict:
    """Call a Seurat analysis function on the loaded Seurat object via the R daemon.

    The Seurat object must already be loaded via ``load_seurat`` (or a prior
    ``call_seurat_function`` that modified it).  The object is automatically
    passed as the ``object`` argument via the ``r:`` protocol — do NOT pass
    ``object`` yourself.  For functions that use ``x`` instead of ``object``
    (e.g. ``subset``, ``merge``), pass ``x`` explicitly.

    Args:
        function_name: Name of the Seurat function to call
            (e.g. "NormalizeData", "FindVariableFeatures", "RunPCA").
            Use ``list_seurat_functions`` to see available functions.
        params: JSON string of keyword arguments for the function
            (excluding ``object``, which is auto-injected).
            Example: ``{"normalization.method": "LogNormalize", "scale.factor": 10000}``
        session_id: Session ID provided in your task description.

    Returns:
        Dict with status and content keys.
    """
    if not function_name:
        return {
            "status": "error",
            "content": "Call `list_seurat_functions` first to find the right function.",
        }

    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    # Stage functions bypass the subagents' persisted-object contract, so
    # reject them before params parsing and name the owning tool.
    stage_rejection = _stage_guard(function_name)
    if stage_rejection:
        return stage_rejection

    # Parse params JSON
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": f"`params` must be valid JSON. {e}\nReceived: {params[:200]}",
        }

    if not isinstance(r_args, dict):
        return {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }

    # R's `...` swallows a misspelled argument silently (Seurat's `group.by`
    # for scplotter's `group_by` produced a wrong plot and a `success`), so
    # check the caller's keys against the function's documented arguments.
    # Before the injection below: `object`/`x` are the tool's own additions.
    rejection, guard_warnings = check_or_reject("seurat", function_name, r_args)
    if rejection:
        return rejection

    # Auto-inject the Seurat object (unless the caller explicitly passes object or x)
    if "object" not in r_args and "x" not in r_args:
        r_args["object"] = "r:seurat_obj"

    tag = "seurat_analysis"

    # Reload the persisted Seurat object when another agent has overwritten
    # seurat_object.qs2 (e.g. run_seurat_clustering). The guard is a
    # no-op when the file is missing or not newer than the in-memory object.
    # Feature-taking functions silently ignore features absent from the
    # object; remember what was requested so a successful call can say so.
    requested_features = _feature_names(r_args)

    wdir = await workdir(session_id)
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    qs2_file = active_qs2_path(wdir)
    setup = (
        f"library(Seurat)\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    reduction_rejection = await _resolve_reduction(r_args, tag, setup, session_id)
    if reduction_rejection:
        return reduction_rejection

    try:
        result = await call_rfunction(
            rfunction=function_name,
            args=r_args,
            tag=tag,
            setup=setup,
            force_setup=True,  # re-runs the reload guard before every call
            session_id=session_id,
            _timeout=600,  # 10 min — most Seurat ops complete within this
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                f"Seurat function '{function_name}' timed out (10 minute limit). "
                f"Try a different approach or check the data."
            ),
        }
    except RuntimeError as e:
        hint = ""
        from src.mcp_server.improvement_tools import guidance_for

        known = guidance_for(identity.effective_user(session_id), function_name)
        if known:
            hint = "\n\nKnown guidance for this function:\n" + known.split("## Checklist")[0][:1200]
        return {
            "status": "error",
            "content": f"R error in '{function_name}': {e}{hint}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    missing = await _missing_features(requested_features, tag, setup, session_id)

    # A modifying function (one whose R call returned a Seurat object) is
    # autosaved to qs2 by the daemon — report that so the agent knows the
    # object is durable. Read-only results keep their original shape.
    if isinstance(result, dict) and result.get("modified"):
        response = {
            "status": "success",
            "content": result,
            "object_modified": True,
            "persisted": bool(result.get("persisted")),
            "note": result.get("message", ""),
        }
    else:
        response = {
            "status": "success",
            "content": result,
            "object_modified": False,
        }

    # Undocumented arguments went to R as-is and may have been ignored —
    # report which, without failing a call that did run.
    if guard_warnings:
        response["warnings"] = guard_warnings

    # The call succeeded — only add to it, never fail it (the object may not
    # even be loaded, in which case the helper returns nothing).
    if missing:
        response["missing_features"] = missing
        note = (
            f"{function_name} ignored {len(missing)} requested feature(s) not "
            f"present in the object: {', '.join(missing)}"
        )
        response["note"] = (
            f"{response['note']}; {note}" if response.get("note") else note
        )

    return response


# Params that name features for a Seurat function. Only these are checked —
# a full scan of every string argument would flag things like `group.by`.
_FEATURE_PARAM_NAMES = ("features", "genes", "gene.list", "markers", "gene.column")

# A quoted R string inside an `r:` expression — "CD3D", 'CD3D' or `CD3D`.
_QUOTED_IN_R_RE = re.compile(r"[\"']([^\"']+)[\"']|`([^`]+)`")


def _feature_names(r_args: dict) -> list[str]:
    """Extract requested feature names from a call's params, or [].

    Handles both forms the agent writes: a JSON list
    (``{"features": ["CD3D", "MS4A1"]}``) and an ``r:`` expression
    (``{"features": "r:c('CD3D', 'MS4A1')"}``). Nested lists (e.g.
    AddModuleScore's ``list(c(...))``) are flattened.
    """
    names: list[str] = []
    for key in _FEATURE_PARAM_NAMES:
        value = r_args.get(key)
        if value is None:
            continue
        if isinstance(value, str) and value.startswith("r:"):
            matches = _QUOTED_IN_R_RE.findall(value)
            names += [(a or b) for a, b in matches]
        elif isinstance(value, list):
            flat = []
            stack = list(value)
            while stack:
                item = stack.pop(0)
                if isinstance(item, list):
                    stack = list(item) + stack
                elif isinstance(item, str):
                    flat.append(item)
            names += flat
        elif isinstance(value, str):
            names.append(value)
    return names


async def _missing_features(
    requested: list[str], tag: str, setup: str, session_id: str
) -> list[str]:
    """Return the requested features absent from the object ([] when unknown).

    One extra daemon call, and the only check that runs after a call has
    succeeded — so it swallows every failure and reports "nothing missing".
    """
    if not requested:
        return []
    try:
        missing = await call_rfunction(
            rfunction="smartcyto_missing_features",
            args={"requested": requested},
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=60,  # a setdiff over rownames is instant
        )
    except Exception:
        return []
    # `auto_unbox = TRUE` on the R side serializes a single missing feature as
    # a bare string rather than a one-element array — normalize both shapes.
    if isinstance(missing, str):
        return [missing]
    if not isinstance(missing, list):
        return []
    return [str(f) for f in missing]


_REDUCTION_PROBE = "smartcyto_reduction_names"


async def _reduction_names(tag: str, setup: str, session_id: str) -> list[str]:
    """The loaded object's ``Reductions()``; [] when it cannot be read.

    One daemon call, and a failure here must never fail the plotting call —
    no object loaded (or a non-Seurat object) simply yields nothing, and R
    reports whatever is actually wrong.
    """
    try:
        names = await call_rfunction(
            rfunction=_REDUCTION_PROBE,
            args={},
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=60,
        )
    except Exception:
        return []
    # `auto_unbox = TRUE` turns a one-reduction object into a bare string.
    if isinstance(names, str):
        return [names]
    if not isinstance(names, list):
        return []
    return [str(n) for n in names]


async def _resolve_reduction(
    r_args: dict, tag: str, setup: str, session_id: str
) -> dict | None:
    """Rewrite a case-variant ``reduction`` to its canonical name.

    ``CellDimPlot(reduction = "UMAP")`` failed although ``Reductions()``
    returns ``umap``. Returns an error response when nothing matches, and
    None when the value is canonical, ambiguous (R reports that), an ``r:``
    expression, or the lookup could not run. Only letter case may change.
    """
    requested = r_args.get("reduction")
    if not isinstance(requested, str) or requested.startswith("r:"):
        return None
    available = await _reduction_names(tag, setup, session_id)
    if not available or requested in available:
        return None
    matches = [name for name in available if name.lower() == requested.lower()]
    if len(matches) == 1:
        r_args["reduction"] = matches[0]
        return None
    if matches:
        return None  # ambiguous — let R report it
    return {
        "status": "error",
        "content": (
            f"reduction '{requested}' not found; available: "
            f"{', '.join(available)}"
        ),
    }


def _resource_url(result):
    """Convert a daemon ``plot://`` path to the ``/resource/`` URL the UI serves."""
    if isinstance(result, str) and result.startswith("plot://"):
        return "/resource/" + result.removeprefix("plot://").lstrip("/")
    return result


# -- run_r_code — guarded escape hatch --------------------------------------

# Maximum snippet length. The tool exists for small summaries, not for
# pasting whole analysis pipelines.
RUN_R_CODE_MAX_CHARS = 4000

# Denied patterns, mirroring `smartcyto_run_code_denylist` in
# seurat/run_code.R (checked here too so a denied snippet never reaches the
# daemon; the CWD-derived entry below has no R counterpart).
#
# GUARD, NOT A SANDBOX: `eval(parse(text = ...))` in .GlobalEnv can reach
# anything the R process can, so this list is best-effort — it stops
# accidents and obvious escapes, not a determined caller. SC_ALLOW_R_CODE is
# the real control.
_R_CODE_DENYLIST: dict[str, str] = {
    "system(": r"\bsystem\s*\(",
    "system2(": r"\bsystem2\s*\(",
    "shell(": r"\bshell\s*\(",
    "pipe(": r"\bpipe\s*\(",
    "download.file(": r"\bdownload\.file\s*\(",
    "url(": r"\burl\s*\(",
    "socketConnection(": r"\bsocketConnection\s*\(",
    "install.packages(": r"\binstall\.packages\s*\(",
    "dyn.load(": r"\bdyn\.load\s*\(",
    "quit(": r"\bquit\s*\(",
    "q(": r"\bq\s*\(",
    "setwd(": r"\bsetwd\s*\(",
    "unlink(": r"\bunlink\s*\(",
    "file.remove(": r"\bfile\.remove\s*\(",
    "file.rename(": r"\bfile\.rename\s*\(",
    "writeLines(": r"\bwriteLines\s*\(",
    "write.csv(": r"\bwrite\.csv\s*\(",
    "write.table(": r"\bwrite\.table\s*\(",
    "saveRDS(": r"\bsaveRDS\s*\(",
    "fwrite(": r"\bfwrite\s*\(",
    "write_*(file)": r"\bwrite_(?:csv|csv2|tsv|delim|excel_csv|excel_csv2|lines|file)\s*\(",
    "write.*(file)": r"\bwrite\.(?:csv2|delim|xlsx2?|ftable)\s*\(",
    "write(": r"\bwrite\s*\(",
    "writeBin/writeChar(": r"\bwrite(?:Bin|Char)\s*\(",
    "save(": r"\bsave(?:\.image)?\s*\(",
    "dump/dput(": r"\b(?:dump|dput)\s*\(",
    "sink(": r"\bsink\s*\(",
    "dir.create/file.*(": r"\b(?:dir\.create|file\.(?:create|copy|symlink|link|append))\s*\(",
    # The regex handles shallow nesting and quoted strings; _has_cat_file_write
    # is the authoritative quote-aware balanced scanner for this entry (see
    # _check_r_code) and is mirrored in run_code.R.
    "cat(file=)": r"""\bcat\s*\((?:(?:[^()"']|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\((?:(?:[^()"']|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\((?:(?:[^()"']|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\((?:(?:[^()"']|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|\((?:[^()"']|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')*\))*\))*\))*\))*\bfile\s*=(?!=)""",
    "capture.output(": r"\bcapture\.output\s*\(",
    "write_rds(": r"\bwrite_rds\s*\(",
    "write_xlsx(": r"\bwrite_xlsx\s*\(",
    "ggsave(": r"\bggsave\s*\(",
    "graphics device(": r"\b(?:pdf|png|jpe?g|tiff|bmp|svg|dev\.print)\s*\(",
    "savehistory(": r"\bsavehistory\s*\(",
    "write_feather(": r"\bwrite_feather\s*\(",
    "write_parquet(": r"\bwrite_parquet\s*\(",
    "file(": r"\bfile\s*\(",
    "qsave/qs_save(": r"\b(?:qsave|qs_save)\s*\(",
    "Sys.setenv(": r"\bSys\.setenv\s*\(",
    "options(": r"\boptions\s*\(",
    "eval(parse(": r"\beval\s*\(\s*parse\s*\(",
    "parse(text=": r"\bparse\s*\(\s*text\s*=",
    "backtick": "`",
    ":::": ":::",
    "Rscript": r"\bRscript\b",
    "source(abs)": r"\bsource\s*\(\s*[\"']?\s*(?:/|~|[A-Za-z]:[\\/])",
    ".GlobalEnv": r"\.GlobalEnv",
    ".smartcyto_": r"\.smartcyto_",
    "file writes": r"<<-|\]\s*<-",
    # The MCP subprocess CWD is agent/ — a bare relative path in the snippet
    # would read/write there by accident.
    "relative path": r"[\"']\.[/\\]",
    "absolute path": r"[\"'](?:/|~|[A-Za-z]:[\\/])",
}


_FILE_WRITE_GUARDS = frozenset({
    "unlink(",
    "file.remove(",
    "file.rename(",
    "writeLines(",
    "write.csv(",
    "write.table(",
    "saveRDS(",
    "fwrite(",
    "write_*(file)",
    "write.*(file)",
    "write(",
    "writeBin/writeChar(",
    "save(",
    "dump/dput(",
    "sink(",
    "dir.create/file.*(",
    "cat(file=)",
    "capture.output(",
    "write_rds(",
    "write_xlsx(",
    "ggsave(",
    "graphics device(",
    "savehistory(",
    "write_feather(",
    "write_parquet(",
    "file(",
    "qsave/qs_save(",
})


def _skip_r_string(code: str, i: int) -> int:
    """Return the index just past the R string literal starting at ``i``."""
    quote = code[i]
    n = len(code)
    i += 1
    while i < n:
        if code[i] == "\\":
            i += 2
            continue
        if code[i] == quote:
            return i + 1
        i += 1
    return n


def _is_r_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch in "._"


def _cat_args_have_file(code: str, i: int) -> bool:
    """Scan a ``cat(`` argument list for a top-level ``file =`` argument."""
    n = len(code)
    depth = 1
    while i < n:
        ch = code[i]
        if ch in ('"', "'", "`"):
            i = _skip_r_string(code, i)
            continue
        if ch == "#":
            nl = code.find("\n", i)
            if nl == -1:
                return False
            i = nl + 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth -= 1
            i += 1
            if depth == 0:
                return False
            continue
        if (
            depth == 1
            and ch == "f"
            and code.startswith("file", i)
            and (i == 0 or not _is_r_ident_char(code[i - 1]))
            and (i + 4 >= n or not _is_r_ident_char(code[i + 4]))
        ):
            j = i + 4
            while j < n and code[j].isspace():
                j += 1
            if (
                j < n
                and code[j] == "="
                and (j + 1 >= n or code[j + 1] != "=")
            ):
                return True
        i += 1
    return False


def _has_cat_file_write(code: str) -> bool:
    """Quote-aware balanced scan for ``cat(..., file = ...)`` at any depth."""
    if not re.search(r"\bcat\s*\(", code):
        return False
    n = len(code)
    i = 0
    while i < n:
        ch = code[i]
        if ch in ('"', "'", "`"):
            i = _skip_r_string(code, i)
            continue
        if ch == "#":
            nl = code.find("\n", i)
            if nl == -1:
                return False
            i = nl + 1
            continue
        if (
            ch == "c"
            and code.startswith("cat", i)
            and (i == 0 or not _is_r_ident_char(code[i - 1]))
        ):
            j = i + 3
            while j < n and code[j].isspace():
                j += 1
            if j < n and code[j] == "(" and _cat_args_have_file(code, j + 1):
                return True
        i += 1
    return False


def _check_r_code(code: str) -> str | None:
    """Return the name of the first denied pattern matched, or None."""
    for name, pattern in _R_CODE_DENYLIST.items():
        if re.search(pattern, code):
            return name
        if name == "cat(file=)" and _has_cat_file_write(code):
            return name
    return None


# DE entry points — routing, not security: these belong to
# `differential_agent`. Kept separate from the denylist because the message
# ("delegate it") differs from "this is not allowed".
_DE_DELEGATION = {
    name: rf"\b{re.escape(name)}\s*\("
    for name in (
        "FindAllMarkers",
        "FindMarkers",
        "FindConservedMarkers",
        "RunSeuratDEAnalysis",
        "RunEnrichment",
        "enrichit",
    )
}


def _check_delegation(code: str) -> str | None:
    """Return the DE entry point named in the snippet, or None."""
    for name, pattern in _DE_DELEGATION.items():
        if re.search(pattern, code):
            return name
    return None


# Stage entry points — routing, not security. Normalization, clustering,
# loading and QC are owned by their subagents' tools, which run the stage as
# a whole and persist the object (qs2 + stage sidecar). Calling the individual
# steps through `call_seurat_function` skips that contract and leaves the
# object in a state no later agent expects. Maps the stage function to the
# tool that replaces it.
_STAGE_DELEGATION = {
    "NormalizeData": ("run_seurat_prep", "seurat_prep_agent"),
    "FindVariableFeatures": ("run_seurat_prep", "seurat_prep_agent"),
    "ScaleData": ("run_seurat_prep", "seurat_prep_agent"),
    "RunPCA": ("run_seurat_prep", "seurat_prep_agent"),
    "SCTransform": ("run_seurat_prep", "seurat_prep_agent"),
    "SeuratPrep": ("run_seurat_prep", "seurat_prep_agent"),
    "FindNeighbors": ("run_seurat_clustering", "seurat_prep_agent"),
    "FindClusters": ("run_seurat_clustering", "seurat_prep_agent"),
    "RunUMAP": ("run_seurat_clustering", "seurat_prep_agent"),
    "RunTSNE": ("run_seurat_clustering", "seurat_prep_agent"),
    "SeuratCluster": ("run_seurat_clustering", "seurat_prep_agent"),
    "RunSeuratCellTypeAnnotation": ("get_cluster_markers", "seurat_prep_agent"),
    "LoadSeuratSamples": ("load_seurat", "seurat_qc_agent"),
    "LoadSeuratAndPerformQC": ("load_seurat", "seurat_qc_agent"),
    "RunContamCorrection": ("run_contam_correction", "seurat_qc_agent"),
    "RunSeuratDoubletDetection": ("run_doublet_detection", "seurat_qc_agent"),
}


def _stage_guard(function_name: str) -> dict | None:
    """Reject a stage function called one step at a time, naming its owner."""
    replacement = _STAGE_DELEGATION.get(function_name)
    if replacement is None:
        return None
    tool, agent = replacement
    return {
        "status": "error",
        "guard": "delegation",
        "content": (
            f"`{function_name}` is a pipeline stage, not an ad-hoc Seurat "
            f"call. Delegate it to `{agent}` with `start_async_task` "
            f'(subagent_type="{agent}"), which runs the stage as a whole via '
            f"`{tool}` and persists the object. Do not run the stage's steps "
            f"one at a time."
        ),
    }


def _r_code_enabled() -> bool:
    """SC_ALLOW_R_CODE — default enabled; "false" (any case) disables."""
    return os.environ.get("SC_ALLOW_R_CODE", "true").strip().lower() != "false"


@mcp.tool()
@recorded_tool("run_r_code")
async def run_r_code(code: str = "", session_id: str = "") -> dict:
    """Run a short, guarded R snippet against the session's Seurat object.

    A **fallback** for what the catalog tools cannot express — summarising or
    filtering a metadata column, computing a quick statistic, inspecting the
    object. Prefer ``call_seurat_function`` / ``call_scplotter_function``
    whenever a catalog function fits.

    Args:
        code: R code to evaluate in the session's R session. The Seurat
            object is available as ``seurat_obj``; it is also stored under
            that name for the rest of the session. Prefer returning a value
            (a table, vector or scalar) — keep the snippet short and
            read-only.
        session_id: Session ID provided in your task description.

    Returns:
        Dict with ``executed`` and the result. On a guard rejection,
        ``executed`` is False, ``guard`` names the denied pattern (or the
        length/rejection reason) and ``error`` explains it. A snippet that
        fails in R returns an error like any other R call.
    """
    if not session_id:
        return {
            "status": "error",
            "executed": False,
            "content": "`session_id` is required. It was provided in your task description.",
        }

    if not _r_code_enabled():
        return {
            "status": "disabled",
            "executed": False,
            "guard": "SC_ALLOW_R_CODE",
            "content": (
                "run_r_code is disabled for this deployment "
                "(SC_ALLOW_R_CODE=false). Use `list_seurat_functions` and "
                "`call_seurat_function` instead."
            ),
        }

    if not code.strip():
        return {
            "status": "error",
            "executed": False,
            "guard": "empty",
            "content": "`code` must be a non-empty R snippet.",
        }

    if len(code) > RUN_R_CODE_MAX_CHARS:
        return {
            "status": "error",
            "executed": False,
            "guard": "too_long",
            "content": (
                f"`code` is {len(code)} characters; the limit is "
                f"{RUN_R_CODE_MAX_CHARS}. Keep snippets short — use "
                f"`call_seurat_function` for real analysis steps."
            ),
        }

    denied = _check_r_code(code)
    if denied:
        hint = (
            "run_r_code's denylist is best-effort and blocks the common file "
            "writers — use `write_artifact` to save text/data files (.csv, "
            ".tsv, .json, .txt, .md) inside the session, or a typed stage tool "
            "for analysis outputs (.qs2, HTML reports)."
            if denied in _FILE_WRITE_GUARDS
            else "This is a guard, not a sandbox — use a catalog function or a "
            "typed stage tool instead."
        )
        return {
            "status": "error",
            "executed": False,
            "guard": denied,
            "content": (
                f"run_r_code guard: the snippet uses '{denied}', which is not "
                f"allowed and was not executed. {hint}"
            ),
        }

    de_stage = _check_delegation(code)
    if de_stage:
        return {
            "status": "error",
            "executed": False,
            "guard": "delegation",
            "error": (
                f"`{de_stage}` is a differential-expression stage, not an "
                "ad-hoc snippet. Delegate it to `differential_agent` with "
                "`start_async_task` (subagent_type=\"differential_agent\"); "
                "it owns markers, two-group contrasts and enrichment, and "
                "writes the tables to the session."
            ),
        }

    # Same setup as call_seurat_function (reload guard + qs2 registration),
    # plus the run_code helper itself.
    wdir = await workdir(session_id)
    seurat_dir = Path(__file__).parent / "seurat"
    qs2_file = active_qs2_path(wdir)
    from src.improvements.paths import r_lib_setup

    user_lib = r_lib_setup(identity.effective_user(session_id))
    setup = (
        f"library(Seurat)\n"
        f"{user_lib}"
        f"source('{seurat_dir / 'seurat_persist.R'}')\n"
        f"source('{seurat_dir / 'run_code.R'}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    try:
        result = await call_rfunction(
            rfunction="smartcyto_run_code",
            args={"code": code},
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=600,
        )
    except TimeoutError:
        return {
            "status": "error",
            "executed": False,
            "content": "run_r_code timed out (10 minute limit).",
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "executed": False,
            "content": f"R error: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "executed": False,
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    result = _resource_url(result)

    # A snippet returning a Seurat object took the daemon's capture branch
    # (autosave reports itself in `modified`).
    if isinstance(result, dict) and result.get("modified"):
        return {
            "status": "success",
            "executed": True,
            "content": result,
            "object_modified": True,
            "persisted": bool(result.get("persisted")),
            "note": result.get("message", ""),
        }

    return {
        "status": "success",
        "executed": True,
        "content": result,
        "object_modified": False,
    }


@mcp.tool()
async def subset_seurat_object(
    session_id: str = "",
    n_per_sample: int = 2000,
    stratify_by: str = "",
    seed: int = 42,
) -> dict:
    """Draw a reproducible, stratified subset of the session's object.

    Use this when the full object is too large to analyse within the tool
    timeouts or the host's memory — e.g. 76,299 cells x 36,601 genes (~1.7 GB
    qs2) on a 23 GB WSL host with 1800 s ceilings. The same request with the
    same ``seed`` always selects the same cells, so a later run reproduces it.

    The subset is a **new object**: it is written to
    ``seurat_object_subset.qs2`` with its own sidecar (stage ``subset``,
    ``SubsetSeuratObject`` in ``commands``) and becomes the session's
    in-memory ``seurat_obj`` for downstream analysis. The full
    ``seurat_object.qs2`` on disk is not overwritten by this tool.

    Args:
        session_id: Session ID provided in your task description.
        n_per_sample: Maximum cells kept per group. Default 2000.
        stratify_by: Metadata column defining the groups (e.g. ``"Sample"``
            or ``"Group"``), so every group keeps at most ``n_per_sample``
            cells and none is dropped. Empty treats the object as one group.
        seed: Random seed for reproducibility. Default 42.

    Returns:
        Dict with status and content keys. ``content`` carries ``subset``,
        ``n_cells_before``, ``n_cells``, ``n_features``, ``n_per_sample``,
        ``seed``, ``stratify_by``, ``subset_file``, ``by_stratum`` and
        ``commands``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    if n_per_sample < 1:
        return {
            "status": "error",
            "content": "`n_per_sample` must be a positive integer.",
        }
    if seed < 0:
        return {
            "status": "error",
            "content": "`seed` must be a non-negative integer.",
        }

    wdir = await workdir(session_id)
    seurat_dir = Path(__file__).parent / "seurat"
    qs2_file = wdir / "seurat_object.qs2"
    setup = (
        f"library(Seurat)\n"
        f"source('{seurat_dir / 'seurat_persist.R'}')\n"
        f"source('{seurat_dir / 'subset.R'}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    try:
        result = await call_rfunction(
            rfunction="smartcyto_subset_seurat",
            args={
                "qs2_file": str(qs2_file),
                "n_per_sample": n_per_sample,
                "stratify_by": stratify_by,
                "seed": seed,
            },
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=1800,
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": "subset_seurat_object timed out (30 minute limit).",
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error in subset_seurat_object: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    if not result.get("subset"):
        return {
            "status": "success",
            "content": result,
            "object_modified": False,
            "note": result.get("message", ""),
        }

    return {
        "status": "success",
        "content": result,
        "object_modified": True,
        "persisted": True,
        "subset_file": result.get("subset_file", ""),
        "note": (
            f"Subset saved to {result.get('subset_file')} and loaded as the "
            f"session's in-memory object; the full object on disk is unchanged."
        ),
    }


@mcp.tool()
async def mutate_meta(mutaters: str = "{}", session_id: str = "") -> dict:
    """Add, recode or derive metadata columns on the session's Seurat object.

    The structured metadata path (``biopipen.utils::MutateSeuratMeta``): give
    a JSON object of ``"<new column>": "<R expression>"``, each expression
    evaluated against the metadata columns by name (dplyr ``mutate``
    semantics), e.g. ``{"group": "'control'", "log_counts":
    "log10(nCount_RNA)", "mito_high": "percent.mt > 10"}``. Name a mutater
    ``"<column>:ident"`` to also make it the object's identity column
    (``Idents``). The modified object is autosaved to
    ``seurat_object.qs2`` and ``MutateSeuratMeta`` is appended to
    ``commands``.

    The mutation must not change the cells: an expression that changes the
    number of metadata rows is refused and nothing is saved. For anything
    this cannot express (multi-step work), use ``run_r_code``.

    Args:
        mutaters: JSON object mapping each column name to an R expression
            string. Use the metadata column names as they are.
        session_id: Session ID provided in your task description.

    Returns:
        Dict with status and content keys, plus ``object_modified``,
        ``persisted`` and a ``note``. ``content`` carries
        ``columns_added``, ``columns_changed``, ``columns_removed``,
        ``values`` (the value counts of each mutated column), the object's
        ``active_idents`` and the resulting ``commands``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    try:
        parsed = json.loads(mutaters)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": (
                f"`mutaters` must be valid JSON. {e}\n"
                f"Received: {mutaters[:200]}"
            ),
        }
    if not isinstance(parsed, dict) or not parsed:
        return {
            "status": "error",
            "content": (
                "`mutaters` must be a non-empty JSON object, e.g. "
                '{"group": "\'control\'", "log_counts": "log10(nCount_RNA)"}.'
            ),
        }
    bad = [
        k for k, v in parsed.items()
        if not isinstance(k, str) or not isinstance(v, str) or not v.strip()
    ]
    if bad:
        return {
            "status": "error",
            "content": (
                "Every mutater must map a column name to a non-empty R "
                f"expression string. Offending entries: {bad}."
            ),
        }

    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return {
            "status": "error",
            "content": (
                f"No seurat_object.qs2 found for session '{session_id}'. "
                "Load the object (load_seurat) before mutating its metadata."
            ),
        }

    seurat_dir = Path(__file__).parent / "seurat"
    setup = (
        f"source('{seurat_dir / 'analysis.R'}')\n"
        f"source('{seurat_dir / 'seurat_persist.R'}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    try:
        result = await call_rfunction(
            rfunction="smartcyto_mutate_meta",
            args={
                "object": "r:seurat_obj",
                "qs2_file": str(qs2_file),
                # A JSON array of [column, expression] pairs, not an object:
                # jsonlite's unboxing mangles a map keyed by column names.
                "mutaters": [[k, v] for k, v in parsed.items()],
            },
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=600,
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": "mutate_meta timed out (10 minute limit).",
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error mutating metadata (nothing was saved): {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    # The helper refuses a cell-changing mutation by raising, so a success
    # here is a saved one (it saves before returning the summary).
    return {
        "status": "success",
        "content": result,
        "object_modified": True,
        "persisted": True,
    }


# -- scplotter visualization tools -----------------------------------------


@mcp.tool()
def list_scplotter_functions() -> str:
    """List available scplotter visualization functions and their descriptions.

    scplotter is an R package for scRNA-seq data visualization that works with
    Seurat objects. Use these functions to create single-cell-specific plots:
    UMAP/tSNE embeddings, feature expression, violin plots, dot plots,
    heatmaps, composition plots, and more.

    Returns:
        A list of function names with their descriptions.
    """
    out = []
    for key, val in _get_scplotter_functions().items():
        out.append(f"- {key}: {val}")
    return "\n".join(out)


@mcp.tool()
def validate_scplotter_function(func: str) -> bool:
    """Validate whether a function name is in the scplotter catalog.

    Args:
        func: The function name to validate.

    Returns:
        True if the function is in the catalog, False otherwise.
    """
    return func in _get_scplotter_functions()


@mcp.tool()
def get_scplotter_function_args(func: str) -> str:
    """Get the documentation (parameters) for a scplotter visualization function.

    Args:
        func: The name of the scplotter function (e.g. "CellDimPlot", "CellStatPlot").

    Returns:
        The R documentation text for the function, listing all parameters.
    """
    func_file = Path(__file__).parent / "scplotter" / f"{func}.md"
    if not func_file.exists():
        return f"No documentation found for '{func}'."
    out = func_file.read_text()
    out += (
        "\n\nFootnotes:\n\n"
        "     Arguments that are not plain JSON values — R ranges/expressions\n\n"
        "     such as ``1:30``, or references to in-memory objects — must be\n\n"
        "     passed as strings with the ``r:`` prefix, e.g. ``\"dims\": \"r:1:30\"``.\n\n"
        "     A bare ``\"1:30\"`` is passed verbatim as a string and fails inside R.\n\n"
        "     You can also pass an argument ``devpars`` to define the\n\n"
        "     device parameters for saving the plot.\n\n"
        "     It is a dict (R list) with 3 keys: res, width and\n\n"
        "     height, for the resolution, width and height, respectively.\n\n"
        "     The resolution defaults to 70. The default width and height will\n\n"
        "     be obtained from attr(p, 'width') and attr(p, 'height'). If not\n\n"
        "     available, 10 and 7 will be used, respectively.\n"
    )
    return out


@mcp.tool()
async def call_scplotter_function(
    function_name: str = "",
    params: str = "{}",
    session_id: str = "",
) -> dict:
    """Call a scplotter visualization function on the loaded Seurat object.

    The Seurat object must already be loaded via ``load_seurat`` (or a prior
    ``call_seurat_function`` that modified it).  The object is automatically
    passed as the ``object`` argument via the ``r:`` protocol — do NOT pass
    ``object`` yourself.

    Args:
        function_name: Name of the scplotter function to call
            (e.g. "CellDimPlot", "CellStatPlot", "CellVelocityPlot", "MarkersPlot").
            Use ``list_scplotter_functions`` to see available functions.
        params: JSON string of keyword arguments for the function
            (excluding ``object``, which is auto-injected).
            Example: ``{"reduction": "umap", "group.by": "seurat_clusters"}``
        session_id: Session ID provided in your task description.

    Returns:
        Dict with status and content keys.
        On success, content is a ``/resource/`` URL to the plot image —
        embed it in your response as a markdown image: ``![plot title](<url>)``.
    """
    if not function_name:
        return {
            "status": "error",
            "content": "Call `list_scplotter_functions` first to find the right function.",
        }

    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    # Parse params JSON
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": f"`params` must be valid JSON. {e}\nReceived: {params[:200]}",
        }

    if not isinstance(r_args, dict):
        return {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }

    # scplotter's argument names are not Seurat's (`group_by`, not
    # `group.by`) and R's `...` swallows the difference silently — reject a
    # name the function's doc does not document before anything is enqueued.
    rejection, guard_warnings = check_or_reject("scplotter", function_name, r_args)
    if rejection:
        return rejection

    # Auto-inject the Seurat object (unless the caller explicitly passes object or x)
    if "object" not in r_args and "x" not in r_args:
        r_args["object"] = "r:seurat_obj"

    # Namespace-qualify the function — the daemon resolves bare names in
    # .GlobalEnv, and scplotter functions only exist in the package namespace.
    if not function_name.startswith("scplotter:"):
        function_name = f"scplotter::{function_name}"

    tag = "seurat_analysis"

    # Same reload guard as call_seurat_function — scplotter shares the
    # seurat_analysis daemon and must see the latest persisted object too.
    wdir = await workdir(session_id)
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    qs2_file = active_qs2_path(wdir)
    setup = (
        f"library(scplotter)\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    reduction_rejection = await _resolve_reduction(r_args, tag, setup, session_id)
    if reduction_rejection:
        return reduction_rejection

    try:
        result = await call_rfunction(
            rfunction=function_name,
            args=r_args,
            tag=tag,
            setup=setup,
            force_setup=True,  # re-runs the reload guard before every call
            session_id=session_id,
            _timeout=600,  # 10 min — most plots complete within this
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                f"scplotter function '{function_name}' timed out (10 minute limit). "
                f"Try a simpler plot or check the data."
            ),
        }
    except RuntimeError as e:
        content = f"R error in '{function_name}': {e}"
        # A render failure naming a zero-sized viewport is a label-layout
        # problem, not a data problem: the in-situ labels do not fit the device
        # at the requested size. The bare message is vague, so say what to change
        # instead. The failing params already name the grouping column, so this
        # needs no extra round trip to R.
        if "Viewport has zero dimension" in str(e):
            col = r_args.get("group_by") or r_args.get("ident")
            content += (
                "\n\nThe group labels do not fit the device at this size"
                + (f" (grouped by {col!r})" if col else "")
                + (", with `label = TRUE`" if r_args.get("label") else "")
                + ". Retry once with `label = FALSE` and let the legend carry"
                " identity, or enlarge the device with `devpars`"
                ' {"width": 16, "height": 12, "res": 100} (about 1600x1200,'
                " enough for ~21 cell-type labels of up to ~84 characters)."
                " Repeating the same call fails the same way."
            )
        return {"status": "error", "content": content}
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    # A scplotter function that returned a Seurat object modified it — the
    # daemon autosaved it (see call_seurat_function).
    if isinstance(result, dict) and result.get("modified"):
        response = {
            "status": "success",
            "content": result,
            "object_modified": True,
            "persisted": bool(result.get("persisted")),
            "note": result.get("message", ""),
        }
    # Plot results come back as plot:// paths — convert to /resource/ URLs
    elif isinstance(result, str) and result.startswith("plot://"):
        response = {
            "status": "success",
            "content": _resource_url(result),
            "object_modified": False,
        }
    else:
        response = {
            "status": "success",
            "content": result,
            "object_modified": False,
        }

    # Undocumented arguments went to R as-is and may have been ignored —
    # report which, without failing a call that did run.
    if guard_warnings:
        response["warnings"] = guard_warnings

    return response


# -- Report assembly ---------------------------------------------------------


def _report_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _report_sort_key(row: dict, p_key: str = "p_val_adj") -> tuple:
    """Adjusted p-value first, then descending log2 fold change; NA last."""
    p = _report_float(row.get(p_key))
    if p is None:
        p = _report_float(row.get("p_val"))
    lfc = _report_float(row.get("avg_log2FC")) or 0.0
    return (p is None, p if p is not None else 0.0, -lfc)


def _report_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8", errors="replace") as f:
        return list(csv.DictReader(f))


_REPORT_CELL_MAX = 160
_REPORT_TITLE_MAX = 2000


def _report_cell(value) -> str:
    """One escaped ``<td>``, truncating an over-long cell to a hover title.

    The raw value is cut first and escaped after, so a truncated entity is
    never left half-written. Exactly-at-the-limit values are left alone.
    """
    raw = "" if value is None else str(value)
    if len(raw) <= _REPORT_CELL_MAX:
        return f"<td>{html_lib.escape(raw)}</td>"
    title = html_lib.escape(raw[:_REPORT_TITLE_MAX])
    return (
        f'<td title="{title}">{html_lib.escape(raw[:_REPORT_CELL_MAX])}&#8230;</td>'
    )


def _report_table(headers: list[str], rows: list[dict]) -> str:
    out = ["<table><thead><tr>"]
    out += [f"<th>{html_lib.escape(h)}</th>" for h in headers]
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>")
        out += [_report_cell(row.get(h, "")) for h in headers]
        out.append("</tr>")
    out.append("</tbody></table>")
    return "\n".join(out)


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")

# ``![caption](scheme:name)`` — the schemes map to the session's artifact
# directories. ``fig``/``enr`` are short aliases.
_ARTIFACT_RE = re.compile(
    r"!\[([^\]]*)\]\((figure|fig|de|enrichment|enr):([^)]+)\)"
)
# Any standalone image line, with the scheme parsed separately. A scheme-less
# target that names a filesystem path (``../x``, ``/etc/passwd``, ``~/x``) is a
# refused artifact reference, not prose, and must never reach the page raw.
_ARTIFACT_LINE_RE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)$")
_ARTIFACT_TARGET_RE = re.compile(r"^(figure|fig|de|enrichment|enr):(.*)$")
_FIGURE_SCHEMES = frozenset({"figure", "fig"})


def _report_inline(text: str) -> str:
    """Inline Markdown for one line of narrative: ``code`` and ``**bold**``.

    Order matters. The text is escaped first, so the only ``<`` left in it is
    markup this function adds; running the patterns over raw text would let a
    report's own ``<script>`` through. ``code`` is matched before ``bold`` so
    the backticks inside a bold span survive.
    """
    escaped = html_lib.escape(text)

    def code(match: re.Match[str]) -> str:
        return f"<code>{match.group(1)}</code>"

    def bold(match: re.Match[str]) -> str:
        return f"<strong>{match.group(1)}</strong>"

    escaped = _INLINE_CODE_RE.sub(code, escaped)
    return _BOLD_RE.sub(bold, escaped)


def _report_markdown(text: str, resolver=None) -> str:
    """Escape the narrative and give it paragraph, list and heading structure.

    Headings keep their level, clamped to ``h2``-``h6``: the report already
    owns ``h2`` for its own sections, so a ``#`` in the narrative becomes an
    ``h3`` and ``###`` becomes an ``h5``. Every level is rendered — an
    unhandled level falls through to a paragraph, which is how ``### Dataset-
    derived results`` reached the page as literal text beside a stray ``<br>``.

    ``resolver``, when given, takes ``(scheme, name)`` and returns the HTML
    for an artifact directive (``![caption](figure:119.png)``, ``fig:``,
    ``de:``, ``enrichment:``/``enr:``) or ``None``. A directive that is the
    whole paragraph becomes that HTML; one embedded in a sentence is dropped
    so the surrounding text still reads as one paragraph. Without a resolver
    no directive is recognised, so rendering is unchanged.
    """
    blocks = re.split(r"\n\s*\n", text.strip())
    out = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if resolver is not None:
            if len(lines) == 1:
                directive = _ARTIFACT_LINE_RE.match(lines[0])
                if directive:
                    alt, target = directive.groups()
                    scheme_directive = _ARTIFACT_TARGET_RE.match(target)
                    if scheme_directive:
                        scheme, name = scheme_directive.groups()
                        resolved = resolver(scheme, name)
                        label = f"{scheme}:{name}"
                    elif _report_unsafe_target(target):
                        # No artifact scheme, but the target is a filesystem
                        # path. Render a note: emitting the line literally
                        # would leak the raw directive into the page.
                        scheme = name = None
                        resolved, label = None, target
                    else:
                        # A plain image with a safe filename is ordinary
                        # Markdown, not an artifact directive.
                        resolved = label = None
                    if label is not None:
                        if resolved is None:
                            out.append(
                                '<p class="note">Missing artifact: '
                                + html_lib.escape(label)
                                + "</p>"
                            )
                        else:
                            if scheme in _FIGURE_SCHEMES and resolved.endswith(
                                "</figure>"
                            ):
                                caption = alt.strip() or name
                                resolved = (
                                    resolved[: -len("</figure>")]
                                    + f"<figcaption>{html_lib.escape(caption)}"
                                    "</figcaption></figure>"
                                )
                            out.append(resolved)
                        continue
            # A directive mid-sentence resolves to nothing; splitting the
            # paragraph around it would break the prose.
            lines = [
                line
                for line in (
                    _ARTIFACT_RE.sub("", line).strip() for line in lines
                )
                if line
            ]
            if not lines:
                continue
        if all(line.startswith(("- ", "* ")) for line in lines):
            items = "".join(
                f"<li>{_report_inline(line[2:])}</li>" for line in lines
            )
            out.append(f"<ul>{items}</ul>")
            continue
        heading = _HEADING_RE.match(lines[0])
        if heading:
            level = min(len(heading.group(1)) + 2, 6)
            out.append(f"<h{level}>{_report_inline(heading.group(2))}</h{level}>")
            # A heading takes the rest of its block: a narrative that writes
            # "### Dataset-derived results" and continues on the next line
            # without a blank line still means a heading, not a paragraph.
            rest = lines[1:]
            if rest:
                out.append(
                    "<p>" + "<br>".join(_report_inline(line) for line in rest) + "</p>"
                )
            continue
        out.append(
            "<p>"
            + "<br>".join(_report_inline(line) for line in lines)
            + "</p>"
        )
    return "\n".join(out)



def _report_source(path: Path | str) -> str:
    return f'<p class="src">Source: <code>{html_lib.escape(str(path))}</code></p>'


# Arguments that determine *what* a plot shows. Everything else the daemon
# records (devpars, palette, labels, cutoffs, …) only changes its rendering,
# so two calls with the same content arguments are one figure re-plotted.
_PLOT_CONTENT_ARGS = (
    "data", "markers", "features", "ident", "group_by", "reduction", "frac",
    "code",
)


def _report_figure_key(path: Path) -> tuple:
    """Numeric call-id PNGs first (2 < 10), named PNGs after, by name."""
    stem = path.stem
    return (0, int(stem), "") if stem.isdigit() else (1, 0, stem)


def _report_plot_signature(function: str, args_json: str) -> tuple:
    try:
        args = json.loads(args_json)
    except (TypeError, json.JSONDecodeError):
        return (function, args_json)
    if not isinstance(args, dict):
        return (function, args_json)
    content = {key: args[key] for key in _PLOT_CONTENT_ARGS if key in args}
    if not content:
        return (function, args_json)
    return (function, json.dumps(content, sort_keys=True, default=str))


def _report_plot_call_ids(wdir: Path) -> list[int] | None:
    """The final plot-render call ids from the daemon DB, or ``None``.

    Each plot call writes ``<call_id>.png``. Re-plots share a content
    signature, so only the highest id of each signature is kept. ``None``
    means the DB could not be read; an empty list means it recorded no plots.
    Either way the caller falls back to every PNG rather than dropping
    figures.
    """
    db_path = utils.daemon_db_path(wdir, "seurat_analysis")
    try:
        conn = sqlite3.connect(
            db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5
        )
        try:
            rows = conn.execute(
                "SELECT id, function, args FROM calls"
                " WHERE status = 'done' AND result LIKE '%plot://%'"
                " ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return None

    latest: dict[tuple, int] = {}
    for call_id, function, args_json in rows:
        latest[_report_plot_signature(function, args_json)] = int(call_id)
    return sorted(latest.values())


def _report_figures(out_dir: Path, wdir: Path) -> tuple[list[Path], bool]:
    """Select the final figure set; second item says whether it fell back."""
    figures = sorted(out_dir.glob("*.png"), key=_report_figure_key)
    call_ids = _report_plot_call_ids(wdir)
    if not call_ids:
        return figures, True
    by_id = {int(path.stem): path for path in figures if path.stem.isdigit()}
    selected = [by_id[call_id] for call_id in call_ids if call_id in by_id]
    if not selected:
        return figures, True
    return selected, False


_STAGE_COMMAND_HINTS = {
    "qc": ("PerformSeuratQC",),
    "contamination": ("Contamination",),
    "doublets": ("Doublet",),
    "prep": ("NormalizeData", "FindVariableFeatures", "ScaleData", "RunPCA"),
    "clustering": ("FindNeighbors", "FindClusters", "RunUMAP", "RunSeuratClustering"),
    "annotation": ("CellTypeAnnotation", "RunSeuratAnnotation", "AnnotateCellType"),
}


def _attempted_stages(sidecar: dict) -> set[str]:
    """Stages whose commands appear in the session's own timeline.

    Absence of an artifact from a stage that never ran is not a defect, and
    reporting it as one makes a complete report look broken. The commands
    timeline is the record of what actually ran, so it decides which stage
    artifacts are genuinely missing.
    """
    commands = [str(c).lower() for c in (sidecar.get("commands") or [])]
    return {
        stage
        for stage, hints in _STAGE_COMMAND_HINTS.items()
        if any(h.lower() in command for command in commands for h in hints)
    }


def _report_resource_url(path: Path, wdir: Path, session_id: str) -> str:
    """A ``/resource`` URL for an artifact, addressed by session, not by disk path.

    The report is rendered by whichever host runs the MCP server, but it is
    *served* to a browser talking to the web app. An absolute filesystem path
    baked into ``src`` only resolves when that app shares the filesystem — true
    locally, false as soon as the MCP runs on a remote host, where every figure
    would 404. The session-relative form resolves on both, because the app
    proxies ``/resource`` to the host that holds the file.
    """
    try:
        rel = path.resolve().relative_to(wdir.resolve())
    except ValueError:
        return "/resource/" + str(path).lstrip("/")
    return "/resource/.smart-cyto/" + session_id + "/" + rel.as_posix()


def _report_safe_name(name: str) -> bool:
    """Whether a directive may name a file directly inside its scheme's dir."""
    if not name or ".." in name or "~" in name:
        return False
    if name.startswith(("/", "\\")) or "/" in name or "\\" in name:
        return False
    return not re.match(r"^[A-Za-z]:", name)


def _report_unsafe_target(target: str) -> bool:
    """Whether a scheme-less image target names a filesystem path.

    ``![alt](foo.png)`` is ordinary Markdown. ``../x``, ``/etc/passwd``,
    ``a\\b.png`` and ``~/x`` are refused artifact references: rendering them
    as prose would leak the path into the report.
    """
    return (
        target.startswith(("/", "\\", "~", "./", "../"))
        or ".." in target
        or "\\" in target
        or "~" in target
        or bool(re.match(r"^[A-Za-z]:", target))
    )


def _report_de_label(name: str) -> str:
    """Human label for a DE result filename (the filename only, never the CSV).

    The filename is ``de.<prefix>@<ident_1>_vs_<ident_2>.csv`` (or, in
    marker mode, ``de.<prefix>.csv``); the prefix names the celltype a
    per-celltype run looped over. The last ``_vs_`` separates the two
    identifiers and ``@`` separates the optional prefix from ``ident_1``.
    ``@`` cannot appear in a sanitised prefix or identifier, so an identifier
    that keeps a dot stays whole (``CD4.Tfh``).
    """
    if name == "de.csv":
        return "latest run"
    if name.startswith("de.") and name.endswith(".csv"):
        stem = name[len("de."):-len(".csv")]
        head, sep, ident_2 = stem.rpartition("_vs_")
        if sep:
            prefix, at, ident_1 = head.partition("@")
            if at:
                return f"{ident_1} vs {ident_2} ({prefix})"
            return f"{head} vs {ident_2}"
        return stem
    return Path(name).stem


_SUMMARY_ROW_CAP = 20


def _report_scalar(value) -> str:
    return "" if value is None else str(value)


def _report_summary(stage: str, payload: dict) -> str:
    """One stage's summary: its scalar values, then its nested entries."""
    out = [f"<h3>{html_lib.escape(stage)}</h3>"]
    scalars = [
        {"metric": k, "value": _report_scalar(v)}
        for k, v in payload.items()
        if not isinstance(v, (dict, list))
    ]
    if scalars:
        out.append(_report_table(["metric", "value"], scalars))
    for key, value in payload.items():
        if not isinstance(value, (dict, list)):
            continue
        rows = [
            {"key": k, "value": _report_scalar(v)}
            for k, v in (value.items() if isinstance(value, dict) else enumerate(value))
        ]
        out.append(f"<h4>{html_lib.escape(key)}</h4>")
        out.append(_report_table(["key", "value"], rows[:_SUMMARY_ROW_CAP]))
        if len(rows) > _SUMMARY_ROW_CAP:
            out.append(f"<p>… {len(rows) - _SUMMARY_ROW_CAP} more</p>")
    return "\n".join(out)


@mcp.tool()
async def build_report(
    narrative: str = "",
    title: str = "",
    session_id: str = "",
) -> dict:
    """Assemble a self-contained HTML report from the session's artifacts.

    Assembly only: it reads what the session already produced (the
    ``seurat_object.json`` sidecar and its ``commands`` timeline,
    ``samples.tsv``, ``cell_types.json``, ``cluster_markers.csv``,
    ``differential-output/de*.csv``, ``enrichment-output/*.csv``, the figures
    in ``seurat_analysis-output/`` and its ``qc_report.html``) and writes
    ``seurat_analysis-output/report.html``. It does NOT run analysis, load a
    Seurat object or touch the R daemon.

    Every section names the artifact its numbers came from. A missing or
    unreadable artifact is reported in ``missing`` — it never fails the
    whole report.

    Args:
        narrative: The insights text to include (plain text / light
            markdown). It is HTML-escaped, never injected raw. A line that is
            only an artifact directive embeds that session artifact at that
            point: ``![caption](figure:<file>.png)`` (or ``fig:``) for a
            figure, ``![caption](de:<file>.csv)`` for a DE table and
            ``![caption](enrichment:<file>.csv)`` (or ``enr:``) for an
            enrichment table. Each must be alone on its own line; a figure's
            caption becomes its caption. Cited artifacts are omitted from the
            trailing Figures / Differential expression / Enrichment sections
            (uncited ones still appear). A directive that names a missing
            artifact renders a visible note instead of failing the report.
        title: Report title. Defaults to ``Smart-Cyto analysis report``.
        session_id: Session ID provided in your task description.

    Returns:
        Dict with status and content keys. On success, content carries
        ``report_path``, ``report_url`` (a ``/resource/`` URL), ``sections``
        and ``missing``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    wdir = await workdir(session_id)
    out_dir = wdir / "seurat_analysis-output"
    sections: list[str] = []
    missing: list[str] = []
    problems: list[str] = []
    body: list[str] = []
    heading = html_lib.escape(title or "Smart-Cyto analysis report")

    # Inline artifacts the narrative pulls into its own flow. Resolving the
    # narrative first records which artifacts it consumed, so the trailing
    # Sections below can leave those out. The rendered narrative is appended
    # later, at its usual place in the page.
    artifact_dirs = {
        "figure": out_dir,
        "fig": out_dir,
        "de": wdir / "differential-output",
        "enrichment": wdir / "enrichment-output",
        "enr": wdir / "enrichment-output",
    }
    consumed_artifacts: set[Path] = set()

    def resolve_artifact(scheme: str, name: str) -> str | None:
        """HTML for one inline artifact directive, or ``None`` when unusable.

        An unresolved directive is reported once, in the narrative, by
        ``_report_markdown`` — never also through ``problems``, which is for
        genuinely unrelated failures (unreadable sidecars and CSVs).
        """
        directory = artifact_dirs.get(scheme)
        if directory is None or not _report_safe_name(name):
            return None
        try:
            path = (directory / name).resolve()
            path.relative_to(directory.resolve())
        except (OSError, ValueError):
            return None
        if not path.is_file():
            return None

        consumed_artifacts.add(path)
        if scheme in _FIGURE_SCHEMES:
            url = _report_resource_url(path, wdir, session_id)
            return (
                f'<figure><img src="{html_lib.escape(url)}" '
                f'alt="{html_lib.escape(name)}"></figure>'
            )
        try:
            all_rows = _report_rows(path)
        except Exception:
            return None
        if scheme == "de":
            rows = sorted(all_rows, key=_report_sort_key)[:10]
            headers = list(rows[0].keys()) if rows else []
            return _report_table(headers, rows) + "\n" + _report_source(path)
        rows = all_rows[:10]
        headers = list(rows[0].keys()) if rows else []
        return (
            _report_table(headers, rows)
            + "\n"
            + _report_source(path)
            + f"<p>{len(all_rows)} row(s); top 10 shown.</p>"
        )

    narrative_html = ""
    if narrative.strip():
        narrative_html = _report_markdown(narrative, resolver=resolve_artifact)

    # -- Object overview and the commands timeline (the provenance) ----------
    sidecar_path = active_sidecar_path(wdir)
    sidecar: dict = {}
    if sidecar_path.exists():
        try:
            sidecar = json.loads(sidecar_path.read_text())
        except Exception as e:
            problems.append(f"seurat_object.json unreadable: {e}")
    else:
        missing.append("seurat_object.json")

    if sidecar:
        sections.append("object")
        body.append("<h2>Object</h2>")
        body.append(_report_table(["metric", "value"], [
            {"metric": k.replace("_", " "), "value": v}
            for k, v in {
                "stage": sidecar.get("stage", ""),
                "saved at": sidecar.get("saved_at", ""),
                "cells": sidecar.get("n_cells", ""),
                "features": sidecar.get("n_features", ""),
                "reductions": ", ".join(map(str, sidecar.get("reductions") or [])),
                "clusters": "yes" if sidecar.get("has_clusters") else "no",
                "cell types": sidecar.get("n_celltypes", 0)
                if sidecar.get("has_celltype") else "",
            }.items()
        ]))
        body.append(_report_source(sidecar_path))

        commands = [str(c) for c in (sidecar.get("commands") or [])]
        body.append('<div class="timeline"><h2>Commands timeline</h2>')
        if commands:
            body.append(
                "<ol>" + "".join(f"<li>{html_lib.escape(c)}</li>" for c in commands) + "</ol>"
            )
        else:
            body.append("<p>No stages recorded in the sidecar.</p>")
        body.append(_report_source(sidecar_path) + "</div>")
        sections.append("commands")

    # -- Stage summaries (the numbers behind the timeline) ------------------
    attempted_stages = _attempted_stages(sidecar)
    summaries = {
        k: v for k, v in stage_summaries.read(session_id).items() if isinstance(v, dict)
    }
    if summaries:
        summaries_path = out_dir / stage_summaries.FILENAME
        body.append("<h2>Stage summaries</h2>")
        ordered = [s for s in stage_summaries.STAGES if s in summaries]
        ordered += sorted(s for s in summaries if s not in stage_summaries.STAGES)
        for stage in ordered:
            body.append(_report_summary(stage, summaries[stage]))
        for stage in (s for s in stage_summaries.STAGES if s not in summaries):
            # Only a stage the session actually ran can be "missing" a summary.
            if stage in attempted_stages:
                missing.append(f"stage_summaries:{stage}")
        body.append(_report_source(summaries_path))
        sections.append("stage_summaries")

    # -- Sample table -------------------------------------------------------
    samples_path = wdir / "samples.tsv"
    if samples_path.exists():
        try:
            rows = _report_rows(samples_path)
            headers = list(rows[0].keys()) if rows else []
            body.append("<h2>Sample table</h2>")
            body.append(_report_table(headers, rows[:50]))
            if len(rows) > 50:
                body.append(f"<p>… {len(rows) - 50} more rows</p>")
            body.append(
                _report_source(samples_path) + f"<p>{len(rows)} sample(s)</p>"
            )
            sections.append("samples")
        except Exception as e:
            problems.append(f"samples.tsv unreadable: {e}")
    else:
        missing.append("samples.tsv")

    # -- Cell types ---------------------------------------------------------
    celltypes_path = wdir / "cell_types.json"
    if celltypes_path.exists():
        try:
            audit = json.loads(celltypes_path.read_text())
            assignments = audit.get("assignments") or {}
            body.append("<h2>Cell types</h2>")
            body.append(
                "<p>tissue: "
                + html_lib.escape(str(audit.get("tissue") or "not recorded"))
                + " · group by: "
                + html_lib.escape(str(audit.get("group_by") or ""))
                + " · column: "
                + html_lib.escape(str(audit.get("column") or ""))
                + "</p>"
            )
            body.append(_report_table(
                ["cluster", "cell type"],
                [{"cluster": k, "cell type": v}
                 for k, v in sorted(assignments.items(), key=lambda kv: str(kv[0]))],
            ))
            body.append(_report_source(celltypes_path))
            sections.append("cell_types")
        except Exception as e:
            problems.append(f"cell_types.json unreadable: {e}")
    else:
        missing.append("cell_types.json")

    # -- Cluster markers: top 5 per group, never the full table -------------
    markers_path = wdir / "cluster_markers.csv"
    if markers_path.exists():
        try:
            rows = _report_rows(markers_path)
            grouped: dict[str, list[dict]] = {}
            for row in rows:
                grouped.setdefault(str(row.get("cluster", "")), []).append(row)
            top = []
            for cluster in sorted(grouped, key=lambda c: (len(c), c)):
                picked = sorted(grouped[cluster], key=_report_sort_key)[:5]
                for row in picked:
                    top.append({**row, "cluster": cluster})
            body.append("<h2>Cluster markers</h2>")
            body.append(
                f"<p>{len(rows)} marker row(s); top 5 per group by adjusted "
                f"p-value, then log2 fold change.</p>"
            )
            body.append(_report_table(
                ["cluster", "gene", "avg_log2FC", "p_val_adj"], top
            ))
            body.append(_report_source(markers_path))
            sections.append("cluster_markers")
        except Exception as e:
            problems.append(f"cluster_markers.csv unreadable: {e}")
    else:
        missing.append("cluster_markers.csv")

    # -- Differential expression and enrichment: top rows only --------------
    de_dir = wdir / "differential-output"
    de_candidates = sorted(
        (
            path
            for path in de_dir.glob("de*.csv")
            if not path.name.startswith(("backup_", "backup."))
            and path.name != "de.csv"
        ),
        key=lambda path: path.name,
    )
    # The shared "latest run" copy goes last so it does not lead the section.
    if (de_dir / "de.csv").exists():
        de_candidates.append(de_dir / "de.csv")
    # Artifacts the narrative already rendered inline are not repeated here.
    de_files = [
        path for path in de_candidates if path.resolve() not in consumed_artifacts
    ]
    if de_files:
        body.append("<h2>Differential expression</h2>")
        for path in de_files:
            try:
                rows = sorted(_report_rows(path), key=_report_sort_key)[:10]
                headers = list(rows[0].keys()) if rows else []
                if len(de_files) > 1:
                    body.append(
                        f"<h3>{html_lib.escape(_report_de_label(path.name))} "
                        f"({html_lib.escape(path.name)})</h3>"
                    )
                body.append(_report_table(headers, rows))
                body.append(_report_source(path))
            except Exception as e:
                problems.append(f"differential-output/{path.name} unreadable: {e}")
        sections.append("differential")
    elif not de_candidates:
        # The tool creates this directory when it runs, so its absence means
        # differential expression was never attempted — not that it is missing.
        if de_dir.exists():
            missing.append("differential-output/de.csv")

    enrichment_dir = wdir / "enrichment-output"
    enrichment_candidates = sorted(enrichment_dir.glob("*.csv"))
    enrichment_files = [
        path
        for path in enrichment_candidates
        if path.resolve() not in consumed_artifacts
    ]
    if enrichment_files:
        body.append("<h2>Enrichment</h2>")
        for path in enrichment_files:
            try:
                all_rows = _report_rows(path)
                rows = all_rows[:10]
                headers = list(rows[0].keys()) if rows else []
                body.append(f"<h3>{html_lib.escape(path.name)}</h3>")
                body.append(_report_table(headers, rows))
                body.append(
                    _report_source(path)
                    + f"<p>{len(all_rows)} row(s); top 10 shown.</p>"
                )
            except Exception as e:
                problems.append(f"{path.name} unreadable: {e}")
        sections.append("enrichment")
    elif not enrichment_candidates:
        # Same rule as DE: a directory that was never created means the
        # analysis was not requested.
        if enrichment_dir.exists():
            missing.append("enrichment-output/*.csv")

    # -- Figures and the QC report ------------------------------------------
    all_figures, figure_fallback = _report_figures(out_dir, wdir)
    figures = [
        path for path in all_figures if path.resolve() not in consumed_artifacts
    ]
    if figures:
        body.append("<h2>Figures</h2>")
        if figure_fallback:
            body.append(
                '<p class="note">Figure selection fell back to every PNG in '
                "the output directory; it may include intermediate renders.</p>"
            )
        for path in figures:
            url = _report_resource_url(path, wdir, session_id)
            body.append(
                f'<figure><img src="{html_lib.escape(url)}" '
                f'alt="{html_lib.escape(path.name)}">'
                f"<figcaption>{html_lib.escape(path.name)}</figcaption></figure>"
            )
        selected = ", ".join(path.name for path in figures)
        body.append(_report_source(out_dir / f"{{{selected}}}"))
        sections.append("figures")
    elif not all_figures:
        missing.append("seurat_analysis-output/*.png")

    qc_path = out_dir / "qc_report.html"
    if qc_path.exists():
        url = _report_resource_url(qc_path, wdir, session_id)
        body.append(
            '<h2>QC report</h2><p><a href="'
            + html_lib.escape(url)
            + '">Open the QC report</a></p>'
        )
        body.append(_report_source(qc_path))
        sections.append("qc_report")
    else:
        missing.append("seurat_analysis-output/qc_report.html")

    # -- External evidence and research-grounded proposals ------------------
    literature_present = False
    search_path = wdir / "literature" / "literature_search.json"
    if search_path.exists():
        try:
            search = json.loads(search_path.read_text())
            body.append("<h2>External literature</h2>")
            body.append(
                '<p class="evidence-scope">External evidence — '
                "not derived from this dataset.</p>"
            )
            queries = [str(query) for query in (search.get("queries") or [])]
            if queries:
                body.append(
                    "<p>Search queries:</p><ul>"
                    + "".join(f"<li>{html_lib.escape(query)}</li>" for query in queries)
                    + "</ul>"
                )
            for number, record in enumerate(search.get("records") or [], 1):
                title = html_lib.escape(str(record.get("title") or "Untitled"))
                url = str(record.get("source_url") or "")
                if url.lower().startswith(("http://", "https://")):
                    title = f'<a href="{html_lib.escape(url)}">{title}</a>'
                citation = " ".join(
                    part
                    for part in (
                        str(record.get("authors") or ""),
                        f"({record['year']})" if record.get("year") else "",
                    )
                    if part
                )
                journal = str(record.get("journal") or "")
                if journal:
                    citation = f"{citation}, {journal}" if citation else journal
                body.append(
                    f"<p>[{number}] {title}"
                    + (f" — {html_lib.escape(citation)}" if citation else "")
                    + "</p>"
                )
                abstract = str(record.get("abstract_snippet") or "")[:600]
                if abstract:
                    body.append(f"<p>{html_lib.escape(abstract)}</p>")
            errors = search.get("errors") or []
            if errors:
                body.append("<h3>Search errors</h3><ul>")
                body.extend(
                    f"<li>{html_lib.escape(str(e.get('query') or ''))}: "
                    f"{html_lib.escape(str(e.get('error') or ''))}</li>"
                    for e in errors
                )
                body.append("</ul>")
            body.append(_report_source(search_path))
            sections.append("literature")
            literature_present = True
        except Exception as e:
            problems.append(f"literature/literature_search.json unreadable: {e}")

    synthesis_path = wdir / "literature" / "literature_synthesis.json"
    if synthesis_path.exists():
        try:
            synthesis = json.loads(synthesis_path.read_text())
            body.append("<h2>Research-grounded next analyses</h2>")
            body.append("<p>These analyses have not been run.</p>")
            proposals = [
                proposal
                for proposal in (synthesis.get("analysis_proposals") or [])
                if isinstance(proposal, dict)
            ]
            for number, proposal in enumerate(proposals, 1):
                body.append(
                    f"<h3>{number}. "
                    f"{html_lib.escape(str(proposal.get('question') or ''))}</h3>"
                )
                body.append(
                    f"<p>{html_lib.escape(str(proposal.get('rationale') or ''))}</p>"
                )
                body.append(
                    "<p>Agent: <code>"
                    + html_lib.escape(str(proposal.get("agent") or ""))
                    + "</code></p>"
                )
                body.append('<p class="badge">Requires user confirmation</p>')
            body.append(_report_source(synthesis_path))
            sections.append("literature_synthesis")
            literature_present = True
        except Exception as e:
            problems.append(f"literature/literature_synthesis.json unreadable: {e}")

    # -- The agent's narrative ----------------------------------------------
    if literature_present:
        body.append(
            '<p class="evidence-scope">Dataset-derived results — '
            "from this session's artifacts.</p>"
        )
    if narrative.strip():
        body.append("<h2>Biological insights</h2>")
        body.append(narrative_html)
        sections.append("narrative")

    if missing:
        body.append('<p class="note">Missing artifacts: '
                    + html_lib.escape(", ".join(missing)) + "</p>")
    if problems:
        body.append('<p class="note">Unreadable artifacts: '
                    + html_lib.escape("; ".join(problems)) + "</p>")

    html_text = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{heading}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 72rem;
         padding: 0 1.5rem; color: #1c1917; line-height: 1.5; }}
  h1 {{ font-size: 1.6rem; margin-bottom: .25rem; }}
  h2 {{ font-size: 1.2rem; margin-top: 2rem; border-bottom: 1px solid #e7e5e4;
       padding-bottom: .25rem; }}
  h3 {{ font-size: 1rem; margin-top: 1.25rem; }}
  table {{ border-collapse: collapse; font-size: .85rem; margin-bottom: 1rem; }}
  th, td {{ border: 1px solid #d6d3d1; padding: .35rem .6rem; text-align: left; }}
  th {{ background: #f5f5f4; }}
  .src {{ color: #57534e; font-size: .8rem; }}
  .timeline {{ background: #fafaf9; border: 1px solid #e7e5e4;
              border-radius: .5rem; padding: .25rem 1rem 1rem; margin: 1.5rem 0; }}
  .note {{ color: #b45309; }}
  img {{ max-width: 100%; border: 1px solid #e7e5e4; border-radius: .5rem; }}
  figure {{ margin: 0 0 1rem; }}
  figcaption {{ color: #57534e; font-size: .8rem; }}
</style>
</head>
<body>
<h1>{heading}</h1>
<p class="src">Session: {html_lib.escape(session_id)}</p>
{chr(10).join(body)}
</body>
</html>
"""

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        report_path = out_dir / "report.html"
        await asyncio.to_thread(report_path.write_text, html_text)
    except Exception as e:
        return {
            "status": "error",
            "content": f"Could not write the report: {type(e).__name__}: {e}",
        }

    report_url = _report_resource_url(report_path, wdir, session_id)
    note_parts = []
    if missing:
        note_parts.append("missing: " + ", ".join(missing))
    if problems:
        note_parts.append("; ".join(problems))
    return {
        "status": "success",
        "content": {
            "report_path": str(report_path),
            "report_url": report_url,
            "report_link": f"[View the full report]({report_url})",
            "sections": sections,
            "missing": missing,
        },
        "note": "; ".join(note_parts),
    }


# -- Cell-type composition summary -------------------------------------------

_COMPOSITION_DIR = "composition-output"


@mcp.tool()
@recorded_tool("summarise_composition")
async def summarise_composition(
    session_id: str = "",
    celltype_col: str = "celltype",
    group_col: str = "",
    sample_col: str = "",
    filter_col: str = "",
    filter_values: str = "",
    write_csv: bool = False,
) -> dict:
    """Summarise cell-type composition counts and percentages from ``meta.data``.

    Read-only inspection of the session's Seurat object (never mutates
    ``.GlobalEnv$seurat_obj`` or ``seurat_object.qs2``). Filtering uses exact
    string matching on ``filter_col`` (no arbitrary R evaluation). When both
    ``group_col`` and ``sample_col`` are supplied and at least two groups have
    at least two uniquely-mapped samples, also returns descriptive per-group
    mean/SD/median of per-sample cell-type fractions (no p-values).

    Args:
        session_id: Session ID provided in your task description.
        celltype_col: Metadata column holding cell-type or cluster labels
            (default ``"celltype"``).
        group_col: Optional metadata column defining experimental groups.
        sample_col: Optional metadata column defining samples/donors.
        filter_col: Optional metadata column to filter cells on before counting.
        filter_values: Optional JSON array of exact string values to keep in
            ``filter_col`` (required when ``filter_col`` is non-empty).
        write_csv: When ``True``, write atomic CSV tables under
            ``composition-output/`` and return session-relative paths.

    Returns:
        Dict with ``status``, ``object_modified`` (``False``), and ``content``
        containing ``n_cells_unfiltered``, ``n_cells_total``, ``overall``,
        ``group_totals``, ``by_group``, ``by_sample``,
        ``group_fraction_summary``, ``group_fraction_note``, and
        ``output_paths``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    if not isinstance(celltype_col, str) or not celltype_col.strip():
        return {"status": "error", "content": "`celltype_col` must be a non-empty string."}
    if not all(isinstance(v, str) for v in (group_col, sample_col, filter_col, filter_values)):
        return {
            "status": "error",
            "content": "`group_col`, `sample_col`, `filter_col`, and `filter_values` must be strings.",
        }
    if not isinstance(write_csv, bool):
        return {"status": "error", "content": "`write_csv` must be a boolean."}

    fc = filter_col.strip()
    fv_raw = filter_values.strip()
    fv_json = ""
    if fc and not fv_raw:
        return {
            "status": "error",
            "content": "`filter_values` (a non-empty JSON array of strings) is required when `filter_col` is given.",
        }
    if fv_raw and not fc:
        return {
            "status": "error",
            "content": "`filter_col` is required when `filter_values` is given.",
        }
    if fv_raw:
        try:
            parsed_fv = json.loads(fv_raw)
        except json.JSONDecodeError as e:
            return {"status": "error", "content": f"`filter_values` must be valid JSON. {e}"}
        if (
            not isinstance(parsed_fv, list)
            or not parsed_fv
            or not all(isinstance(item, str) for item in parsed_fv)
        ):
            return {
                "status": "error",
                "content": "`filter_values` must be a non-empty JSON array of strings.",
            }
        fv_json = json.dumps(parsed_fv)

    wdir = await workdir(session_id)
    wdir_root = wdir.resolve()
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return {
            "status": "error",
            "content": (
                f"No seurat_object.qs2 found for session '{session_id}'. "
                "Load and prepare the object via preprocessing_agent first."
            ),
        }

    out_dir_str = ""
    if write_csv:
        out_dir = (wdir_root / _COMPOSITION_DIR).resolve()
        if out_dir == wdir_root or not out_dir.is_relative_to(wdir_root):
            return {
                "status": "error",
                "content": f"Output directory '{_COMPOSITION_DIR}' resolves outside the session directory.",
            }
        out_dir_str = str(out_dir)

    seurat_dir = Path(__file__).parent / "seurat"
    setup = (
        f"source({json.dumps(str(seurat_dir / 'summary.R'))})\n"
        f"source({json.dumps(str(seurat_dir / 'seurat_persist.R'))})\n"
        f"smartcyto_register_qs2({json.dumps(str(qs2_file))})\n"
        f"smartcyto_reload_seurat({json.dumps(str(qs2_file))})\n"
    )

    try:
        result = await call_rfunction(
            rfunction="smartcyto_summarise_composition",
            args={
                "object": "r:seurat_obj",
                "celltype_col": celltype_col.strip(),
                "group_col": group_col.strip(),
                "sample_col": sample_col.strip(),
                "filter_col": fc,
                "filter_values_json": fv_json,
                "write_csv": write_csv,
                "out_dir": out_dir_str,
                "out_rel_dir": _COMPOSITION_DIR,
            },
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=300,
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": "summarise_composition timed out (5 minute limit).",
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error in summarise_composition: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    if isinstance(result, dict):
        if result.get("group_totals") == []:
            result["group_totals"] = {}
        for key in ("filter_values", "output_paths"):
            val = result.get(key)
            if isinstance(val, str):
                result[key] = [val]
            elif val is None:
                result[key] = []

    return {
        "status": "success",
        "content": result,
        "object_modified": False,
    }


# -- Explicit session-contained artifact writer (P2) -------------------------

MAX_ARTIFACT_BYTES = 10 * 1024 * 1024
_ARTIFACT_SUBDIR_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_ALLOWED_ARTIFACT_EXTS = frozenset({".csv", ".tsv", ".json", ".txt", ".md"})
_RESERVED_ARTIFACT_NAMES = frozenset({
    ".smart-cyto",
    "seurat_object.qs2",
    "seurat_object_subset.qs2",
    "seurat_object.json",
    "seurat_object_subset.json",
})


def _write_artifact_error(msg: str) -> dict:
    return {"status": "error", "content": msg, "object_modified": False}


def _write_bytes_atomic(
    target: Path, payload: bytes, *, overwrite: bool = False
) -> None:
    """Atomically write ``payload`` into ``target`` via a sibling temp file.

    ``overwrite=True`` commits with ``os.replace``. With ``overwrite=False``
    the final step is ``os.link``, which fails atomically with
    ``FileExistsError`` if the target appeared while the temp file was being
    written — there is no check-then-replace race. The temp name is removed
    in all outcomes; the delivered file gets mode ``0o644`` before commit.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.chmod(tmp_path, 0o644)
        if overwrite:
            os.replace(tmp_path, target)
        else:
            os.link(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)


@mcp.tool()
@recorded_tool("write_artifact")
async def write_artifact(
    session_id: str = "",
    rel_path: str = "",
    content: str = "",
    subdir: str = "artifacts",
    overwrite: bool = False,
) -> dict:
    """Atomically write a safe text/data artifact inside the session directory.

    Replaces ad-hoc file writers inside ``run_r_code``. Only relative paths
    under a single safe subdirectory token (default ``"artifacts"``) and safe
    text/data extensions (``.csv``, ``.tsv``, ``.json``, ``.txt``, ``.md``)
    are allowed. HTML reports belong to ``build_report`` and ``.qs2`` objects
    belong to the typed stage tools.

    Args:
        session_id: Session ID provided in your task description.
        rel_path: Relative POSIX path under ``subdir`` ending in ``.csv``,
            ``.tsv``, ``.json``, ``.txt``, or ``.md``.
        content: UTF-8 text payload (at most 10 MiB encoded).
        subdir: Single safe relative subdirectory token (default
            ``"artifacts"``), matching ``^[A-Za-z0-9][A-Za-z0-9_-]*$``.
        overwrite: When ``True``, allow replacing an existing regular file.
            Defaults to ``False``.

    Returns:
        Dict with ``status``, ``path`` (POSIX session-relative), ``bytes``,
        ``sha256``, ``overwritten``, and ``object_modified`` (``False``).
    """
    if not isinstance(session_id, str) or not session_id.strip():
        return _write_artifact_error(
            "`session_id` is required. It was provided in your task description."
        )
    try:
        validated_session_id = utils.validate_session_id(session_id.strip())
    except ValueError:
        return _write_artifact_error(
            "`session_id` must be a single safe path segment (no '/', '\\', "
            "'..', drive prefixes, or control characters)."
        )
    if not isinstance(rel_path, str):
        return _write_artifact_error("`rel_path` must be a string.")
    if not isinstance(content, str):
        return _write_artifact_error("`content` must be a string.")
    if not isinstance(subdir, str):
        return _write_artifact_error("`subdir` must be a string.")
    if not isinstance(overwrite, bool):
        return _write_artifact_error("`overwrite` must be a boolean.")

    if not _ARTIFACT_SUBDIR_RE.fullmatch(subdir) or subdir.lower() in _RESERVED_ARTIFACT_NAMES:
        return _write_artifact_error(
            "`subdir` must be a single safe relative directory name matching "
            "^[A-Za-z0-9][A-Za-z0-9_-]*$ and not a reserved system name."
        )

    if "\x00" in rel_path or "\n" in rel_path or "\r" in rel_path:
        return _write_artifact_error("`rel_path` cannot contain NUL or newline characters.")
    if "\\" in rel_path:
        return _write_artifact_error("`rel_path` cannot contain backslashes.")
    raw = rel_path.strip()
    if not raw or raw.endswith("/"):
        return _write_artifact_error("`rel_path` must be a non-empty relative file path.")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return _write_artifact_error("`rel_path` must be relative, not an absolute or drive path.")
    if "~" in raw:
        return _write_artifact_error("`rel_path` cannot contain '~'.")

    pure_rel = PurePosixPath(raw)
    if pure_rel.is_absolute() or not pure_rel.parts or ".." in pure_rel.parts:
        return _write_artifact_error(
            "`rel_path` must stay inside `subdir` (no absolute paths or '..')."
        )
    if pure_rel.name in ("", ".", ".."):
        return _write_artifact_error("`rel_path` must name a file.")
    if any(part.lower() in _RESERVED_ARTIFACT_NAMES for part in pure_rel.parts):
        return _write_artifact_error("`rel_path` cannot target a reserved system file or directory.")
    if pure_rel.suffix.lower() not in _ALLOWED_ARTIFACT_EXTS:
        allowed = ", ".join(sorted(_ALLOWED_ARTIFACT_EXTS))
        return _write_artifact_error(
            f"Unsupported extension '{pure_rel.suffix}' for `write_artifact`. "
            f"Allowed extensions: {allowed}."
        )

    try:
        payload = content.encode("utf-8")
    except UnicodeEncodeError:
        return _write_artifact_error(
            "`content` must be valid UTF-8 text (unpaired surrogate found)."
        )
    if len(payload) > MAX_ARTIFACT_BYTES:
        return _write_artifact_error(
            f"Payload is {len(payload)} bytes (UTF-8); maximum is {MAX_ARTIFACT_BYTES} bytes."
        )

    wdir_root = (await workdir(validated_session_id)).resolve()
    base_unres = wdir_root / subdir
    if base_unres.is_symlink():
        return _write_artifact_error(f"`subdir` '{subdir}' cannot be a symlink.")
    if base_unres.exists() and not base_unres.is_dir():
        return _write_artifact_error(f"`subdir` '{subdir}' exists and is not a directory.")
    base = base_unres.resolve()
    if base == wdir_root or not base.is_relative_to(wdir_root):
        return _write_artifact_error(
            f"`subdir` '{subdir}' resolves outside the session directory."
        )

    cur = base
    for part in pure_rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return _write_artifact_error(
                f"Refusing symlink path component '{part}' in `rel_path`."
            )

    target_unres = base / pure_rel
    target = target_unres.resolve()
    if target == base or not target.is_relative_to(base):
        return _write_artifact_error("`rel_path` resolves outside the target subdirectory.")
    if target.is_dir():
        return _write_artifact_error(f"Target '{pure_rel.as_posix()}' is a directory.")

    existed = target.exists()
    if existed and not target.is_file():
        return _write_artifact_error(f"Target '{pure_rel.as_posix()}' is not a regular file.")
    rel_session_path = (PurePosixPath(subdir) / pure_rel).as_posix()
    if existed and not overwrite:
        return _write_artifact_error(
            f"Artifact '{rel_session_path}' already exists; pass overwrite=True to replace it."
        )

    try:
        await asyncio.to_thread(
            _write_bytes_atomic, target, payload, overwrite=overwrite
        )
    except FileExistsError:
        return _write_artifact_error(
            f"Artifact '{rel_session_path}' already exists; pass overwrite=True to replace it."
        )
    except Exception as e:
        return _write_artifact_error(
            f"Failed to write artifact '{rel_session_path}': {type(e).__name__}: {e}"
        )

    return {
        "status": "success",
        "path": target.relative_to(wdir_root).as_posix(),
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "overwritten": existed,
        "object_modified": False,
    }


if __name__ == "__main__":
    http.run(mcp)
