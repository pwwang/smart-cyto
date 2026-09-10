"""
MCP server for the seurat_qc_agent async subagent.

Provides three tools:
- ``get_load_seurat_args`` — load_seurat parameter documentation
- ``load_seurat`` — load a Seurat object from the session's sample table
- ``run_qc_report`` — per-sample QC summary + violin plots + HTML report

The tools live on their own server so the main agent physically cannot call
them directly — it must delegate the whole load/QC/report flow to the
seurat_qc_agent async subagent, keeping the chat responsive while the heavy
R work runs in the background.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from src.mcp_server.utils import (
    samples_table_path, call_rfunction, workdir,
)

mcp = FastMCP(
    "SmartCyto Tools for the seurat_qc_agent",
    mount_path="/seurat_qc",
)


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

    # Persist the loaded Seurat object to the session's seurat_object.qs2 so
    # the main agent's R session and future agents can reload it from disk
    # instead of re-reading the raw count matrices. The daemon already keeps
    # the object in .GlobalEnv as `seurat_obj` (Seurat-class results are
    # stored there automatically).
    wdir = await workdir(session_id)
    qs2_file = wdir / "seurat_object.qs2"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    # Register the qs2 file too, so a later modifying call on this daemon
    # autosaves to the same file (see seurat_persist.R).
    persist_setup = (
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
    )
    note = ""
    persisted = False
    errors = []
    # Two attempts: a transient failure (e.g. a momentarily busy disk) should
    # not cost the session its canonical copy — without it the object lives
    # in this daemon's memory only.
    for attempt in (1, 2):
        try:
            await call_rfunction(
                rfunction="smartcyto_save_seurat",
                args={"qs2_file": str(qs2_file), "stage": "loaded"},
                tag=tag,
                setup=persist_setup,
                force_setup=True,
                session_id=session_id,
                _timeout=600,
            )
            if qs2_file.exists():
                persisted = True
                note = (
                    "The loaded Seurat object was saved to seurat_object.qs2 "
                    f"({qs2_file.stat().st_size / 1e6:.1f} MB)."
                )
                break
            errors.append(f"attempt {attempt}: qs2 file missing after the save")
        except Exception as e:
            errors.append(f"attempt {attempt}: {e}")

    if not persisted:
        note = (
            "WARNING: the Seurat object was NOT persisted — the qs2 save "
            "failed (" + "; ".join(errors) + "). The object lives in the R "
            "session's memory only: it is lost when that R session exits or "
            "restarts, and seurat_prep_agent will fail with "
            "'No seurat_object.qs2 found'. Re-run load_seurat to retry."
        )

    return {
        "status": "success",
        "content": result,
        "note": note,
        "persisted": persisted,
    }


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

    Call this AFTER ``load_seurat``. Computes per-group QC summary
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
    qs2_file = wdir / "seurat_object.qs2"
    # Resolve the grouping once and use it everywhere below — table, plots
    # and HTML header must never disagree about how the data is grouped.
    group = group_by or "Sample"
    # Reload the persisted object when it is newer than the in-memory one
    # (e.g. seurat_prep_agent overwrote it) — QC then reflects the latest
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
    mcp.run(transport="stdio")
