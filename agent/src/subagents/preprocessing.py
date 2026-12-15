"""
Async subagent for Seurat preprocessing — stages 2-6 up to PCA.

Tools from the seurat_qc server (load, QC, the optional stages, the report)
and from the seurat_prep server (the preparation):
- ``get_load_seurat_args`` / ``load_seurat`` — the sample table into one object
- ``get_qc_args`` / ``run_qc`` — cell and gene QC (marks ``.QC``)
- ``run_qc_report`` — the report over the QC'd object, before ``.QC`` is dropped
- ``get_contam_args`` / ``run_contam_correction`` — optional contamination
- ``get_doublet_args`` / ``run_doublet_detection`` — optional doublets
- ``get_seurat_prep_args`` / ``run_seurat_prep`` — NormalizeData ->
  FindVariableFeatures -> ScaleData -> RunPCA (filters the QC failures)

One agent for the group because the stages are asked for together and share
one server; each is still its own tool, so a QC redo does not reload and a
doublet redo does not redo QC. Clustering, annotation and the analysis family
are other agents.
"""
from __future__ import annotations

import src.patches  # noqa: F401 — strips deepagents' filesystem tools (analysis goes through MCP)

from pathlib import Path

from deepagents import AsyncSubAgent, create_deep_agent
from langchain.agents.middleware import TodoListMiddleware
from src.mcp_server import get_tools as get_mcp_tools

from src.config import model
from src.mode_middleware import SanitizeMessageContentMiddleware

# -- Build the graph ----------------------------------------------------------

_sys_prompt_path = (
    Path(__file__)
    .parent.parent.joinpath("prompts", "preprocessing_sys.md")
)

_TOOLS = {
    "smart-cyto-seurat_qc": (
        "get_load_seurat_args",
        "load_seurat",
        "get_qc_args",
        "run_qc",
        "run_qc_report",
        "get_contam_args",
        "run_contam_correction",
        "get_doublet_args",
        "run_doublet_detection",
    ),
    "smart-cyto-seurat_prep": (
        "get_seurat_prep_args",
        "run_seurat_prep",
    ),
}

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for server, names in _TOOLS.items()
        for t in get_mcp_tools(server)
        if t.name.split("__")[-1] in names
    ],
    middleware=[TodoListMiddleware(), SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="preprocessing_agent",
    description=(
        "Preprocess the session's data up to PCA: load the sample table into "
        "one Seurat object, QC it and write the QC report, optionally correct "
        "contamination and detect doublets, then normalize/scale/PCA it "
        "(which drops the cells QC marked as failing). Stops at PCA — "
        "clustering is the clustering_agent's job. Every stage is re-runnable "
        "on its own."
    ),
    graph_id="preprocessing_agent",
)
