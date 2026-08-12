from __future__ import annotations

"""MCP tools for the main agent"""

"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.
"""
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from functools import lru_cache

from mcp.server.fastmcp import FastMCP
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
def get_load_seurat_args() -> str:
    """Get the documentation for ``LoadSeuratAndPerformQC()`` arguments.

    Always call this BEFORE ``load_seurat`` to discover what QC and loading
    parameters are available.

    Returns:
        Full documentation of all arguments accepted by
        ``biopipen.utils::LoadSeuratAndPerformQC()``.
    """
    docfile = Path(__file__).parent / "seurat" / "LoadSeuratAndPerformQC.md"
    if not docfile.exists():
        return "Documentation for LoadSeuratAndPerformQC not found."
    return docfile.read_text()


@mcp.tool()
async def load_seurat(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Load a Seurat object from the session's sample table and perform QC.

    Calls ``biopipen.utils::LoadSeuratAndPerformQC()`` via the R daemon.
    The ``meta`` (sample table) argument is injected automatically — do
    NOT pass it in ``params``.

    **IMPORTANT:** Call ``get_load_seurat_args`` FIRST to see the full list
    of available QC and loading parameters. Then construct ``params`` using
    only the argument names documented there.

    Args:
        session_id: Session ID provided in your task description.
            Required to locate the sample table.
        params: JSON string of keyword arguments forwarded to
            ``LoadSeuratAndPerformQC()``. Use ``get_load_seurat_args``
            to discover valid argument names and their meanings.
            Common example: ``{"min_cells": 3, "min_features": 200}``

    Returns:
        Dict with status and content keys.
    """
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

    # Locate the sample table
    table_path = await samples_table_path(session_id)
    if not table_path.exists():
        return {
            "status": "error",
            "content": (
                f"No sample table found for session '{session_id}'. "
                f"Expected at: {table_path}\n"
                f"Run the discover_dataset_agent before loading Seurat data."
            ),
        }

    # Build R setup: load biopipen and read the sample table
    setup = (
        f"library(biopipen.utils)\n"
        f"samples <- read.csv('{table_path}', sep='\\t', check.names=FALSE)\n"
    )

    # The sample table data frame is the primary input
    r_args["meta"] = "r:samples"

    tag = "seurat_analysis"

    try:
        result = await call_rfunction(
            rfunction="biopipen.utils::LoadSeuratAndPerformQC",
            args=r_args,
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=1200,  # 20 min — Seurat loading + QC can be slow
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                "Seurat loading timed out (20 minute limit). "
                "The dataset may be too large or there may be an issue with the data."
            ),
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error loading Seurat object: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    return {
        "status": "success",
        "content": result,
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
    return func_file.read_text()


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

    # Auto-inject the Seurat object (unless the caller explicitly passes object or x)
    if "object" not in r_args and "x" not in r_args:
        r_args["object"] = "r:seurat_obj"

    tag = "seurat_analysis"

    try:
        result = await call_rfunction(
            rfunction=function_name,
            args=r_args,
            tag=tag,
            setup="library(Seurat)",
            force_setup=False,  # daemon should already be alive from load_seurat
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

    return {
        "status": "success",
        "content": result,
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

    # Auto-inject the Seurat object (unless the caller explicitly passes object or x)
    if "object" not in r_args and "x" not in r_args:
        r_args["object"] = "r:seurat_obj"

    # Namespace-qualify the function — the daemon resolves bare names in
    # .GlobalEnv, and scplotter functions only exist in the package namespace.
    if not function_name.startswith("scplotter:"):
        function_name = f"scplotter::{function_name}"

    tag = "seurat_analysis"

    try:
        result = await call_rfunction(
            rfunction=function_name,
            args=r_args,
            tag=tag,
            setup="library(scplotter)",
            force_setup=False,  # daemon should already be alive from load_seurat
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
        return {
            "status": "error",
            "content": f"R error in '{function_name}': {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    # Plot results come back as plot:// paths — convert to /resource/ URLs
    if isinstance(result, str) and result.startswith("plot://"):
        return {
            "status": "success",
            "content": "/resource/" + result.removeprefix("plot://").lstrip("/"),
        }

    return {
        "status": "success",
        "content": result,
    }


# -- QC reporting ------------------------------------------------------------


def _render_qc_report_html(summary: dict, plot_urls: list[str], group_by: str, note: str = "") -> str:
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
<p class="meta">Grouped by: {_html.escape(group_by)}"""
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
    group_by: str = "Sample",
) -> dict:
    """Generate an automated QC report for the loaded Seurat object.

    Call this AFTER ``load_seurat``. Computes per-group QC summary
    statistics (cell counts, pass rate against standard QC thresholds,
    median/mean of nCount_RNA / nFeature_RNA / percent.mt) and renders
    violin plots of each metric per group.

    Args:
        session_id: Session ID provided in your task description.
        group_by: Metadata column that defines the QC groups
            (default: "Sample"). Falls back to a single "All" group if
            the column does not exist.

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
    setup = f"source('{qc_report_r}')\n"

    tag = "seurat_analysis"

    # Call 1: QC summary table. force_setup re-sources the helper while the
    # daemon's .GlobalEnv (with seurat_obj from load_seurat) survives.
    # The in-memory Seurat object is passed via the r: protocol.
    try:
        result = await call_rfunction(
            rfunction="smartcyto_qc_report",
            args={"object": "r:seurat_obj", "group_by": group_by},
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
                rfunction="scplotter::CellStatPlot",
                args={
                    "object": "r:seurat_obj",
                    "ident": metric,
                    "group_by": group_by,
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
            result, plot_urls, group_by, note="; ".join(notes) if notes else ""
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
    mcp.run(transport="stdio")
