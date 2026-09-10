"""
MCP server for the seurat_prep_agent async subagent.

Provides two tools:
- ``get_seurat_prep_args`` — run_seurat_prep parameter documentation
- ``run_seurat_prep`` — unsupervised clustering (NormalizeData → … →
  FindClusters) on the session's Seurat object

The tools live on their own server so the main agent physically cannot call
them directly — it must delegate clustering to the seurat_prep_agent async
subagent. The prep runs on the shared ``seurat_analysis`` R daemon and
overwrites the session's ``seurat_object.qs2`` when done, so every agent's
R session reloads the clustered object on its next call.
"""
from __future__ import annotations

import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from src.mcp_server.utils import call_rfunction, workdir

mcp = FastMCP(
    "SmartCyto Tools for the seurat_prep_agent",
    mount_path="/seurat_prep",
)


@mcp.tool()
def get_seurat_prep_args() -> str:
    """Get the documentation for the Seurat prep (unsupervised clustering) arguments.

    Always call this BEFORE ``run_seurat_prep`` to discover what clustering
    parameters are available.

    Returns:
        Full documentation of all arguments accepted by
        ``smartcyto_seurat_prep()``.
    """
    docfile = Path(__file__).parent / "seurat" / "SeuratPrep.md"
    if not docfile.exists():
        return "Documentation for SeuratPrep not found."
    return docfile.read_text()


@mcp.tool()
async def run_seurat_prep(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Run unsupervised clustering on the session's Seurat object.

    Runs the standard clustering workflow (NormalizeData →
    FindVariableFeatures → ScaleData → RunPCA → FindNeighbors →
    FindClusters, one pass per resolution) on the session's Seurat object,
    then overwrites ``seurat_object.qs2`` with the clustered object so every
    agent's R session reloads it automatically.

    **IMPORTANT:** Call ``get_seurat_prep_args`` FIRST to see the full list
    of available parameters. Requires a persisted Seurat object — delegate
    the ``seurat_qc_agent`` (load_seurat) first if ``seurat_object.qs2``
    does not exist yet.

    Args:
        session_id: Session ID provided in your task description.
            Required to locate the session's working directory.
        params: JSON string of keyword arguments forwarded to
            ``smartcyto_seurat_prep()``. Use ``get_seurat_prep_args``
            to discover valid argument names and their meanings.
            Common example: ``{"resolutions": [0.5, 1]}``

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

    # The prep needs a persisted Seurat object to build on
    wdir = await workdir(session_id)
    qs2_file = wdir / "seurat_object.qs2"
    if not qs2_file.exists():
        return {
            "status": "error",
            "content": (
                f"No seurat_object.qs2 found for session '{session_id}'. "
                "Run the seurat_qc_agent (load_seurat) first — prep builds "
                "on the QC'd, persisted Seurat object. If load_seurat "
                "already ran successfully, its qs2 save failed (check the "
                "loading task's note and `persisted` field) — re-run "
                "load_seurat to retry the save."
            ),
        }

    prep_r = Path(__file__).parent / "seurat" / "prep.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"

    # The persisted Seurat object is the primary input; qs2_file tells the
    # function where to write the clustered object.
    r_args["object"] = "r:seurat_obj"
    r_args["qs2_file"] = str(qs2_file)

    # Reload the persisted object before clustering (mtime-guarded), then
    # run the prep. Same seurat_analysis daemon as load_seurat / analysis.
    setup = (
        f"source('{prep_r}')\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    tag = "seurat_analysis"

    try:
        result = await call_rfunction(
            rfunction="smartcyto_seurat_prep",
            args=r_args,
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=1800,  # 30 min — full clustering pipeline on large data
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                "Seurat prep timed out (30 minute limit). "
                "The dataset may be too large or there may be an issue with the data."
            ),
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error running Seurat prep: {e}",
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


if __name__ == "__main__":
    mcp.run(transport="stdio")
