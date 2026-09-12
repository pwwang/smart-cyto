from __future__ import annotations

"""MCP tools for the main agent"""

"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.
"""
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
from functools import lru_cache

from mcp.server.fastmcp import FastMCP
from src.mcp_server.param_guard import check_or_reject
from src.mcp_server.utils import (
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


@mcp.tool()
def get_current_time() -> str:
    """Return the current UTC time in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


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
            f"Run `discover_dataset_agent` to discover the dataset first."
        }

    try:
        df = pd.read_csv(table_path, sep="\t")
    except Exception as e:
        return {"error": f"Error reading sample table: {e}"}

    if clinical_file:
        try:
            if clinical_file.endswith(".csv"):
                clinical = pd.read_csv(clinical_file)
            else:
                clinical = pd.read_csv(clinical_file, sep="\t")

            if "Sample" not in clinical.columns:
                return {
                    "error": "Clinical file must have a 'Sample' column."
                }

            df = df.merge(clinical, on="Sample", how="left")
        except Exception as e:
            return {"error": f"Error reading clinical file: {e}"}

    if group_assignments:
        df["Group"] = df["Sample"].map(group_assignments)
        # Count unmatched samples
        unmatched = [
            s
            for s in group_assignments
            if s not in set(df["Sample"])
        ]
        if unmatched:
            return {
                "error": f"Some samples in group_assignments not found "
                f"in sample table: {unmatched}"
            }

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

    The Seurat object produced by ``load_seurat`` (via the ``seurat_qc_agent``),
    overwritten by ``run_seurat_prep`` / ``run_seurat_clustering`` (via the
    ``seurat_prep_agent`` / ``clustering_agent``) and re-saved by every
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
    - ``not_found`` — no persisted object yet; delegate loading + QC to the
      ``seurat_qc_agent`` first.

    Args:
        session_id: Session ID provided in your task description.

    Returns:
        Dict with status and content keys. On ``found``, also ``stage``,
        ``saved_at``, ``has_clusters``, ``reductions``, ``has_celltype`` and
        ``n_celltypes``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    wdir = await workdir(session_id)
    qs2_file = wdir / "seurat_object.qs2"
    if not qs2_file.exists():
        return {
            "status": "not_found",
            "content": (
                "No seurat_object.qs2 for this session yet. Delegate Seurat "
                "loading + QC to the seurat_qc_agent (start_async_task with "
                "subagent_type=\"seurat_qc_agent\") before analysis."
            ),
        }
    stat = qs2_file.stat()

    # The sidecar written by smartcyto_save_seurat records what the object
    # contains; without it (older session, or an unreadable file) the stage
    # is simply unknown — the found/not_found behaviour is unchanged.
    sidecar = qs2_file.with_suffix(".json")
    stage, saved_at, has_clusters, reductions = "unknown", "", None, []
    has_celltype, n_celltypes = None, 0
    try:
        meta = json.loads(sidecar.read_text())
        stage = meta.get("stage", "unknown")
        saved_at = meta.get("saved_at", "")
        has_clusters = meta.get("has_clusters")
        reductions = meta.get("reductions", [])
        has_celltype = meta.get("has_celltype")
        n_celltypes = meta.get("n_celltypes", 0)
    except Exception:
        pass

    # No sidecar ⇒ keep today's message exactly; the stage is simply unknown.
    stage_msg = ""
    if stage != "unknown":
        stage_msg = f" Stage: {stage} (clusters: {'yes' if has_clusters else 'no'}"
        if reductions:
            stage_msg += f", reductions: {', '.join(reductions)}"
        stage_msg += ")."
    celltype_msg = ""
    if has_celltype:
        celltype_msg = (
            f" Cell types: annotated ({n_celltypes} in the `celltype` column) —"
            " the annotation is an LLM-derived proposal, not ground truth."
        )

    return {
        "status": "found",
        "content": (
            f"seurat_object.qs2 exists ({stat.st_size / 1e6:.1f} MB, updated "
            f"{datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()})."
            f"{stage_msg}{celltype_msg} "
            "The Seurat object is prepared — analysis can start directly."
        ),
        "stage": stage,
        "saved_at": saved_at,
        "has_clusters": has_clusters,
        "reductions": reductions,
        "has_celltype": has_celltype,
        "n_celltypes": n_celltypes,
    }


@mcp.tool()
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
    # seurat_object.qs2 (e.g. seurat_prep_agent clustering). The guard is a
    # no-op when the file is missing or not newer than the in-memory object.
    # Feature-taking functions silently ignore features absent from the
    # object; remember what was requested so a successful call can say so.
    requested_features = _feature_names(r_args)

    wdir = await workdir(session_id)
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    qs2_file = wdir / "seurat_object.qs2"
    setup = (
        f"library(Seurat)\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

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
        return {
            "status": "error",
            "content": f"R error in '{function_name}': {e}",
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


def _check_r_code(code: str) -> str | None:
    """Return the name of the first denied pattern matched, or None."""
    for name, pattern in _R_CODE_DENYLIST.items():
        if re.search(pattern, code):
            return name
    return None


def _r_code_enabled() -> bool:
    """SC_ALLOW_R_CODE — default enabled; "false" (any case) disables."""
    return os.environ.get("SC_ALLOW_R_CODE", "true").strip().lower() != "false"


@mcp.tool()
async def run_r_code(code: str = "", session_id: str = "") -> dict:
    """Run a short, read-only R snippet against the session's Seurat object.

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
        return {
            "status": "error",
            "executed": False,
            "guard": denied,
            "content": (
                f"run_r_code guard: the snippet uses '{denied}', which is not "
                f"allowed and was not executed. This is a guard, not a sandbox "
                f"— use a catalog function instead."
            ),
        }

    # Same setup as call_seurat_function (reload guard + qs2 registration),
    # plus the run_code helper itself.
    wdir = await workdir(session_id)
    seurat_dir = Path(__file__).parent / "seurat"
    qs2_file = wdir / "seurat_object.qs2"
    setup = (
        f"library(Seurat)\n"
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
    qs2_file = wdir / "seurat_object.qs2"
    setup = (
        f"library(scplotter)\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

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


if __name__ == "__main__":
    mcp.run(transport="stdio")
