"""
MCP server for the preprocessing stage tools (stages 2-5).

One tool per stage (DESIGN.md, "Atomicity is the point"), so any stage can be
re-run on its own:
- ``get_load_seurat_args`` — load_seurat parameter documentation
- ``load_seurat`` — load the sample table into one Seurat object (no QC)
- ``get_qc_args`` / ``run_qc`` — cell and gene QC
- ``get_contam_args`` / ``run_contam_correction`` (optional) — contaminant
  RNA correction
- ``get_doublet_args`` / ``run_doublet_detection`` (optional) — doublet
  detection
- ``run_qc_report`` — per-sample QC summary + violin plots + HTML report

Every stage tool takes ``params`` (a JSON object of keyword arguments checked
against the stage function's own doc) and returns the resulting ``commands``.
The tools live on their own server so the main agent cannot call the heavy
stages directly — it delegates them to the preprocessing_agent async subagent,
keeping the chat responsive while the R work runs in the background.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from src.mcp_server import http

from src.mcp_server import stage_summaries
from src.mcp_server.param_guard import check_or_reject
from src.improvements.instrument import recorded_tool
from src.mcp_server.utils import (
    active_qs2_path, samples_table_path, call_rfunction, workdir, is_remote_rna,
)

mcp = FastMCP(
    "SmartCyto Tools for preprocessing",
    mount_path="/seurat_qc",
)

# Every stage tool runs on the shared seurat_analysis daemon (the one the
# main agent's calls use), so `seurat_obj` survives between stages.
TAG = "seurat_analysis"
SEURAT_DIR = Path(__file__).parent / "seurat"
PERSIST_R = SEURAT_DIR / "seurat_persist.R"
STAGE_R = SEURAT_DIR / "stage_tools.R"

# Per-tool names for load_seurat's `params`: read from LoadSeuratSamples.md,
# but `samples` is the tool's own knob (below), so it is not a stage param.
_SAMPLES_KNOB = "samples"


def _read_docs(*names: str) -> str:
    docs = []
    for name in names:
        docfile = SEURAT_DIR / f"{name}.md"
        if not docfile.exists():
            return f"Documentation for {name} not found."
        docs.append(docfile.read_text())
    return "\n\n".join(docs)


def _parse_params(params: str) -> tuple[dict | None, dict | None]:
    """``(args, error_response)`` — the shared ``params`` JSON contract."""
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return None, {
            "status": "error",
            "content": f"`params` must be valid JSON. {e}\nReceived: {params[:200]}",
        }
    if not isinstance(r_args, dict):
        return None, {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }
    return r_args, None


def _stage_setup(qs2_file: Path) -> str:
    """R setup shared by the stage tools (the `_annotation_setup` pattern).

    Sources the stage helpers and the persistence helpers, registers the
    session's qs2 file for autosave, and reloads the persisted object when
    another agent has overwritten it (mtime-guarded).
    """
    return (
        f"source('{STAGE_R}')\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )


def _no_seurat_object(session_id: str, tool: str) -> dict:
    return {
        "status": "error",
        "content": (
            f"No seurat_object.qs2 found for session '{session_id}'. "
            f"{tool} runs on the persisted Seurat object — call load_seurat "
            "first."
        ),
    }


def _error(tool: str, e: Exception) -> dict:
    """The tool's error response for a failed daemon call."""
    if isinstance(e, TimeoutError):
        return {
            "status": "error",
            "content": (
                f"{tool} timed out (20 minute limit). "
                "The dataset may be too large or there may be an issue with the data."
            ),
        }
    if isinstance(e, RuntimeError):
        return {
            "status": "error",
            "content": f"R error running {tool}: {e}",
        }
    return {
        "status": "error",
        "content": f"Unexpected error: {type(e).__name__}: {e}",
    }


async def _call_stage(
    session_id: str,
    rfunction: str,
    args: dict,
    setup: str,
    *,
    timeout: float = 1200,
) -> tuple[Any, dict | None]:
    """Run one stage on the seurat_analysis daemon; ``(result, error_response)``."""
    try:
        result = await call_rfunction(
            rfunction=rfunction,
            args=args,
            tag=TAG,
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=timeout,
        )
    except Exception as e:
        return None, _error(rfunction, e)
    return result, None


@mcp.tool()
def get_load_seurat_args() -> str:
    """Get the documentation for ``LoadSeuratSamples()`` arguments.

    Covers loading only (``biopipen.utils::LoadSeuratSamples()``) — QC is a
    separate stage, see ``get_qc_args``. Always call this BEFORE
    ``load_seurat`` to discover the loading parameters.

    Returns:
        Full documentation of all arguments accepted by
        ``biopipen.utils::LoadSeuratSamples()``.
    """
    return _read_docs("LoadSeuratSamples")


@mcp.tool()
def get_qc_args() -> str:
    """Get the documentation for the ``run_qc`` arguments.

    Covers ``biopipen.utils::PerformSeuratQC(object, cell_qc, gene_qc)``:
    the cell and gene QC criteria. ``run_qc_report``'s grouping is a direct
    argument of that tool.

    Returns:
        Full documentation of the ``cell_qc`` and ``gene_qc`` criteria.
    """
    return _read_docs("PerformSeuratQC")


@mcp.tool()
def get_contam_args() -> str:
    """Get the documentation for the ``run_contam_correction`` arguments.

    Returns:
        Full documentation of ``biopipen.utils::RunContamCorrection()``'s
        arguments (method, decontXArgs, scCDCArgs, keep_contam_assay).
    """
    return _read_docs("RunContamCorrection")


@mcp.tool()
def get_doublet_args() -> str:
    """Get the documentation for the ``run_doublet_detection`` arguments.

    Returns:
        Full documentation of ``biopipen.utils::RunSeuratDoubletDetection()``'s
        arguments (tool, DoubletFinderArgs, scDblFinderArgs, filter).
    """
    return _read_docs("RunSeuratDoubletDetection")


@mcp.tool()
@recorded_tool("load_seurat")
async def load_seurat(
    session_id: str = "",
    params: str = "{}",
    samples: str = "[]",
) -> dict:
    """Load the session's samples into one Seurat object. No QC.

    Calls ``biopipen.utils::LoadSeuratSamples()`` via the R daemon, one
    sample at a time, then merges them into one object saved to
    ``seurat_object.qs2``. QC is the separate ``run_qc`` stage, so it can be
    re-run (or skipped) without reloading. ``LoadSeuratSamples`` records no
    command; the stage history starts at ``PerformSeuratQC``.

    **IMPORTANT:** Call ``get_load_seurat_args`` FIRST to see the full list
    of loading parameters. Then construct ``params`` using only the argument
    names documented there.

    Args:
        session_id: Session ID provided in your task description.
            Required to locate the sample table.
        params: JSON string of keyword arguments forwarded to
            ``LoadSeuratSamples()``. Use ``get_load_seurat_args``
            to discover valid argument names and their meanings.
            Common example: ``{"min_cells": 3, "min_features": 200}``
        samples: JSON array of sample names to load (``[]`` = the whole
            sample table). Use it to load a subset — to load the rest, list
            them here.

    Returns:
        Dict with status and content keys, plus ``persisted`` and a ``note``.
        ``content`` carries ``loaded`` (false when no sample produced data),
        ``samples``, ``n_samples``, ``n_cells`` and ``n_features``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    r_args, error = _parse_params(params)
    if error:
        return error
    try:
        named_samples = json.loads(samples)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": f"`samples` must be a JSON array. {e}\nReceived: {samples[:200]}",
        }
    if not isinstance(named_samples, list) or not all(
        isinstance(s, str) and s.strip() for s in named_samples
    ):
        return {
            "status": "error",
            "content": '`samples` must be a JSON array of sample names, e.g. ["C1", "C2"].',
        }

    rejection, guard_warnings = check_or_reject("seurat", "LoadSeuratSamples", r_args)
    if rejection:
        return rejection
    if _SAMPLES_KNOB in r_args:
        return {
            "status": "error",
            "guard": "unknown_argument",
            "content": (
                "Pass sample names through the tool's `samples` argument, "
                "not `params`."
            ),
        }

    # Locate the sample table
    table_path = await samples_table_path(session_id)
    if not table_path.exists():
        return {
            "status": "error",
            "content": (
                f"No sample table found for session '{session_id}'. "
                f"Expected at: {table_path}\n"
                f"Run the sampletable_agent (discover_dataset) first."
            ),
        }

    # A URL in RNAData means the data was never prepared to disk — the R side
    # would fail with a bare `dir.exists(path)` error, so name the fix here.
    import pandas as pd

    try:
        table = pd.read_csv(table_path, sep="\t", dtype={"Sample": str})
    except Exception as e:
        return {"status": "error", "content": f"Error reading sample table: {e}"}
    if "RNAData" in table.columns:
        url_samples = [
            str(s)
            for s, v in zip(table["Sample"], table["RNAData"])
            if is_remote_rna(v)
        ]
        if url_samples:
            return {
                "status": "error",
                "content": (
                    f"{len(url_samples)} sample(s) still point at a remote GEO "
                    f"URL, not a prepared path on disk: "
                    f"{', '.join(url_samples)}. Run prepare_dataset first (via "
                    "the sampletable_agent) to fetch and unpack the data, then "
                    "call load_seurat again."
                ),
            }

    wdir = await workdir(session_id)
    qs2_file = wdir / "seurat_object.qs2"

    # `samples=[]` means the whole table. Enumerate its Sample labels here as
    # text (the table was read with Sample as str) instead of sending JSON
    # null: R's LoadSeuratSamples would then default to meta$Sample, which
    # read.csv parses as integer for numeric-looking labels ("71") and
    # passes to CreateSeuratObject(project = ...), rejecting a non-character
    # name.
    if named_samples:
        load_samples = named_samples
    elif "Sample" in table.columns:
        load_samples = [
            str(s) for s in table["Sample"].tolist()
            if pd.notna(s) and str(s).strip()
        ]
    else:
        load_samples = []

    # Reading the table is the load's business (biopipen does it anyway);
    # from here on the stage helpers own the object and its qs2 file. Read
    # Sample as text so labels like "71" or "02" keep their string form.
    setup = (
        f"library(biopipen.utils)\n"
        f"samples <- read.csv('{table_path}', sep='\\t', check.names=FALSE, "
        f"colClasses = c(Sample = 'character'))\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
    )

    # The sample table data frame is the primary input
    r_args["meta"] = "r:samples"
    r_args["qs2_file"] = str(qs2_file)
    r_args["samples"] = load_samples

    result, error = await _call_stage(
        session_id, "smartcyto_load_seurat", r_args, setup, timeout=1200,
    )
    if error:
        return error

    if not result.get("loaded"):
        return {
            "status": "success",
            "content": result,
            "persisted": False,
            "note": (
                "No sample produced data — nothing was loaded or saved. "
                "Check the sample table's RNAData paths."
            ),
        }

    persisted = qs2_file.exists()
    if persisted:
        # Remove any stale subset artifacts so a fresh load is never shadowed.
        for stale in (
            wdir / "seurat_object_subset.qs2",
            wdir / "seurat_object_subset.json",
        ):
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass
        note = (
            f"The loaded Seurat object ({result['n_samples']} sample(s), "
            f"{result['n_cells']} cells) was saved to seurat_object.qs2 "
            f"({qs2_file.stat().st_size / 1e6:.1f} MB)."
        )
    else:
        note = (
            "WARNING: the Seurat object was NOT persisted — the qs2 save "
            "failed. The object lives in the R session's memory only: it is "
            "lost when that R session exits, and the later stages will fail "
            "with 'No seurat_object.qs2 found'. Re-run load_seurat to retry."
        )

    response = {
        "status": "success",
        "content": result,
        "note": note,
        "persisted": persisted,
    }
    if guard_warnings:
        response["warnings"] = guard_warnings
    return response


@mcp.tool()
@recorded_tool("run_qc")
async def run_qc(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Run cell and gene QC on the loaded Seurat object.

    Calls ``biopipen.utils::PerformSeuratQC()``: adds the QC metrics
    (``percent.mt``, ``percent.ribo``, …) and marks passing cells in
    ``.QC`` — it does not drop cells, so it is re-runnable with different
    criteria. Records ``PerformSeuratQC`` in ``commands`` and autosaves.

    **IMPORTANT:** Call ``get_qc_args`` FIRST for the criteria's shape.
    Requires a persisted Seurat object (``load_seurat``).

    Args:
        session_id: Session ID provided in your task description.
        params: JSON string of keyword arguments forwarded to
            ``PerformSeuratQC()``: ``cell_qc`` (an R expression string, e.g.
            ``"nFeature_RNA > 200 & nCount_RNA > 500 & percent.mt < 20"``)
            and ``gene_qc`` (e.g. ``{"min_cells": 3}``). Default: no criteria.

    Returns:
        Dict with status and content keys. ``content`` carries ``n_cells``,
        ``n_cells_failing``, ``n_features``, ``n_features_failing``,
        ``by_sample`` and the resulting ``commands``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    r_args, error = _parse_params(params)
    if error:
        return error
    rejection, guard_warnings = check_or_reject("seurat", "PerformSeuratQC", r_args)
    if rejection:
        return rejection

    qs2_file = active_qs2_path(await workdir(session_id))
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "run_qc")
    r_args["object"] = "r:seurat_obj"
    r_args["qs2_file"] = str(qs2_file)

    result, error = await _call_stage(
        session_id, "smartcyto_run_qc", r_args, _stage_setup(qs2_file),
    )
    if error:
        return error
    await stage_summaries.record(session_id, "qc", result)
    response = {"status": "success", "content": result}
    if guard_warnings:
        response["warnings"] = guard_warnings
    return response


@mcp.tool()
@recorded_tool("run_contam_correction")
async def run_contam_correction(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Correct contaminant RNA in the QC'd Seurat object (optional stage).

    Calls ``biopipen.utils::RunContamCorrection()``: corrects the ``RNA``
    counts with decontX or scCDC. Records ``RunContamCorrection`` in
    ``commands`` and autosaves. Only run it when the user asks for it.

    **IMPORTANT:** Call ``get_contam_args`` FIRST.
    Requires a persisted Seurat object (``load_seurat``).

    Args:
        session_id: Session ID provided in your task description.
        params: JSON string of keyword arguments forwarded to
            ``RunContamCorrection()``: ``method`` (``"decontx"`` or
            ``"sccdc"``), ``decontXArgs``, ``scCDCArgs``,
            ``keep_contam_assay``. Default: ``{"method": "decontx"}``.

    Returns:
        Dict with status and content keys. ``content`` carries ``method``,
        ``n_cells``, ``n_features``, ``contamination_column`` and
        ``commands``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    r_args, error = _parse_params(params)
    if error:
        return error
    rejection, guard_warnings = check_or_reject(
        "seurat", "RunContamCorrection", r_args
    )
    if rejection:
        return rejection

    qs2_file = active_qs2_path(await workdir(session_id))
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "run_contam_correction")
    r_args["object"] = "r:seurat_obj"
    r_args["qs2_file"] = str(qs2_file)

    result, error = await _call_stage(
        session_id, "smartcyto_run_contam", r_args, _stage_setup(qs2_file),
    )
    if error:
        return error
    await stage_summaries.record(session_id, "contamination", result)
    response = {"status": "success", "content": result}
    if guard_warnings:
        response["warnings"] = guard_warnings
    return response


@mcp.tool()
@recorded_tool("run_doublet_detection")
async def run_doublet_detection(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Detect and drop doublets in the QC'd Seurat object (optional stage).

    Calls ``biopipen.utils::RunSeuratDoubletDetection()`` with DoubletFinder
    or scDblFinder. Records ``RunSeuratDoubletDetection`` in ``commands`` and
    autosaves. Only run it when the user asks for it.

    **IMPORTANT:** Call ``get_doublet_args`` FIRST.
    Requires a persisted Seurat object (``load_seurat``).

    Args:
        session_id: Session ID provided in your task description.
        params: JSON string of keyword arguments forwarded to
            ``RunSeuratDoubletDetection()``: ``tool`` (``"DoubletFinder"``
            or ``"scDblFinder"``), ``DoubletFinderArgs``, ``scDblFinderArgs``,
            ``filter``. Default: DoubletFinder, doublets filtered out.

    Returns:
        Dict with status and content keys. ``content`` carries ``tool``,
        ``n_cells_before``, ``n_cells``, ``n_doublets``, ``n_removed``,
        ``filtered`` and ``commands``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    r_args, error = _parse_params(params)
    if error:
        return error
    rejection, guard_warnings = check_or_reject(
        "seurat", "RunSeuratDoubletDetection", r_args
    )
    if rejection:
        return rejection

    qs2_file = active_qs2_path(await workdir(session_id))
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "run_doublet_detection")
    r_args["object"] = "r:seurat_obj"
    r_args["qs2_file"] = str(qs2_file)

    result, error = await _call_stage(
        session_id, "smartcyto_run_doublets", r_args, _stage_setup(qs2_file),
    )
    if error:
        return error
    await stage_summaries.record(session_id, "doublets", result)
    response = {"status": "success", "content": result}
    if guard_warnings:
        response["warnings"] = guard_warnings
    return response


# -- QC reporting ------------------------------------------------------------


def _render_qc_report_html(summary: dict, plot_urls: list[str], group_by: str | None = None, note: str = "") -> str:
    """Build a self-contained HTML QC report (summary table + violin plots).

    The images reference ``/resource/`` URLs, which the frontend proxies to
    the agent server — the report works from any origin that proxies them.
    """
    import html as _html

    thresholds = summary.get("thresholds", {})
    rows = summary.get("summary", [])

    head = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>QC Report</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem; color: #1c1917; }}
  h1 {{ font-size: 1.5rem; margin-bottom: .25rem; }}
  .meta {{ color: #57534e; margin-bottom: 1.5rem; }}
  table {{ border-collapse: collapse; font-size: .875rem; margin-bottom: 2rem; }}
  th, td {{ border: 1px solid #d6d3d1; padding: .4rem .7rem; text-align: right; }}
  th {{ background: #f5f5f4; }}
  td:first-child, th:first-child {{ text-align: left; }}
  img {{ max-width: 100%; border: 1px solid #e7e5e4; border-radius: .5rem; margin-bottom: 1rem; }}
  .note {{ color: #b45309; }}
</style>
</head>
<body>
<h1>QC Report</h1>
<p class="meta">"""
    if group_by:
        head += f"Grouped by: {_html.escape(group_by)}"
    if thresholds:
        head += (
            " · Thresholds: min_features "
            f"{_html.escape(str(thresholds.get('min_features', '')))}"
            ", min_counts "
            f"{_html.escape(str(thresholds.get('min_counts', '')))}"
            ", max_percent_mt "
            f"{_html.escape(str(thresholds.get('max_percent_mt', '')))}"
        )
    head += "</p>\n<table><thead><tr>"
    cols = ("group", "n_cells", "n_passing", "pass_rate",
            "median_nCount_RNA", "median_nFeature_RNA", "median_percent.mt")
    for c in cols:
        head += f"<th>{_html.escape(c)}</th>"
    head += "</tr></thead><tbody>\n"
    body = ""
    for r in rows:
        body += "<tr>"
        for c in cols:
            v = r.get(c, "")
            body += f"<td>{_html.escape(str(v))}</td>"
        body += "</tr>\n"
    body += "</tbody></table>\n"
    if plot_urls:
        body += "<h2>Violin plots</h2>\n"
        for u in plot_urls:
            body += f'<img src="{_html.escape(u)}" alt="QC violin plot">\n'
    if note:
        body += f'<p class="note">{_html.escape(note)}</p>\n'
    return head + body + "</body>\n</html>\n"


@mcp.tool()
async def run_qc_report(
    session_id: str = "",
    group_by: str | None = None,
) -> dict:
    """Generate an automated QC report for the loaded Seurat object.

    Call this AFTER ``load_seurat`` (and ``run_qc``, which adds the QC
    metrics it summarises). Computes per-group QC summary
    statistics (cell counts, pass rate against standard QC thresholds,
    median/mean of nCount_RNA / nFeature_RNA / percent.mt) and renders
    violin plots of each metric per group.

    Args:
        session_id: Session ID provided in your task description.
        group_by: Metadata column that defines the QC groups
            (default: None, falling back to ``"Sample"``). This one
            resolved value drives the summary table, the violin plots AND
            the HTML header, so the report is always internally consistent.
            Falls back to a single "All" group at the R level if the column
            does not exist.

    Returns:
        Dict with status and content keys.
        On success, content is a dict with:
        - ``summary``: per-group table of QC metrics
        - ``report_url``: ``/resource/`` URL of a self-contained HTML report
          with the summary table and the violin plots. Present the summary
          in chat and link the report as
          ``[View detailed QC report](<report_url>)`` — the plot images are
          inside the report page, NOT returned inline.
        - ``note``: any non-fatal issues (e.g. a plot that failed to render)
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    qc_report_r = Path(__file__).parent / "qc_report.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    # Resolve the grouping once and use it everywhere below — table, plots
    # and HTML header must never disagree about how the data is grouped.
    group = group_by or "Sample"
    # Reload the persisted object when it is newer than the in-memory one
    # (e.g. run_seurat_prep overwrote it) — QC then reflects the latest
    # object. Also recovers when the daemon restarted and nothing is in
    # memory: the guard loads from qs2 instead of erroring.
    setup = (
        f"source('{qc_report_r}')\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    tag = "seurat_analysis"

    # Call 1: QC summary table. force_setup re-sources the helper while the
    # daemon's .GlobalEnv (with seurat_obj from load_seurat) survives.
    # The in-memory Seurat object is passed via the r: protocol.
    try:
        result = await call_rfunction(
            rfunction="smartcyto_qc_report",
            args={"object": "r:seurat_obj", "group_by": group},
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=600,
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": "QC report timed out (10 minute limit).",
        }
    except RuntimeError as e:
        msg = str(e)
        if "not found" in msg.lower() and "seurat_obj" in msg:
            return {
                "status": "error",
                "content": (
                    "No Seurat object is loaded. "
                    "Call `load_seurat` first, then re-run `run_qc_report`."
                ),
            }
        return {
            "status": "error",
            "content": f"R error generating QC report: {msg}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    # Call 2 (best-effort): one violin plot per QC metric, per group.
    # A plot failure never fails the whole tool — the table is the report.
    plot_urls = []
    notes = []
    for metric in ("nCount_RNA", "nFeature_RNA", "percent.mt"):
        try:
            plot = await call_rfunction(
                rfunction="scplotter::FeatureStatPlot",
                args={
                    "object": "r:seurat_obj",
                    "ident": "Sample",
                    "features": [metric],
                    "group_by": group,
                    "plot_type": "violin",
                    "devpars": {"res": 90, "width": 12, "height": 8},
                },
                tag=tag,
                setup="library(scplotter)",
                force_setup=False,
                session_id=session_id,
                _timeout=600,
            )
            if isinstance(plot, str) and plot.startswith("plot://"):
                plot_urls.append(
                    "/resource/" + plot.removeprefix("plot://").lstrip("/")
                )
            else:
                notes.append(f"no plot returned for {metric}")
        except Exception as e:
            notes.append(f"plot failed for {metric}: {e}")

    # Write a self-contained HTML report next to the plots so it's served
    # through the same /resource/ pipeline (working-directory restricted).
    report_url = ""
    try:
        wdir = await workdir(session_id)
        report_path = wdir / "seurat_analysis-output" / "qc_report.html"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        html = _render_qc_report_html(
            result, plot_urls, group, note="; ".join(notes) if notes else ""
        )
        await asyncio.to_thread(report_path.write_text, html)
        report_url = "/resource/" + str(report_path).lstrip("/")
    except Exception as e:
        notes.append(f"report file failed: {e}")

    return {
        "status": "success",
        "content": {
            "summary": result,
            "report_url": report_url,
            "note": "; ".join(notes) if notes else "",
        },
    }


if __name__ == "__main__":
    http.run(mcp)
