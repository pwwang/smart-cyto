"""
Async subagent for unsupervised clustering.

Provides two tools, both from the seurat_prep MCP server:
- ``get_seurat_prep_args`` — run_seurat_prep / run_seurat_clustering parameter
  documentation
- ``run_seurat_clustering`` — FindNeighbors → FindClusters (one pass per
  resolution) → RunUMAP, then overwrite the common seurat_object.qs2 with the
  clustered object

Separate from ``preprocessing_agent`` because clustering is iterative: a new
resolution re-runs only this step on the already-PCAd object, and clustering
is what cell-type annotation is re-run against.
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
    .parent.parent.joinpath("prompts", "clustering_sys.md")
)

# Only the clustering half of the seurat_prep server — never prep or annotation.
_CLUSTERING_TOOLS = ("get_seurat_prep_args", "run_seurat_clustering")

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-seurat_prep")
        if t.name.split("__")[-1] in _CLUSTERING_TOOLS
    ],
    middleware=[TodoListMiddleware(), SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="clustering_agent",
    description=(
        "Cluster the session's prepared Seurat object (FindNeighbors -> "
        "FindClusters, one pass per resolution -> RunUMAP) and overwrite "
        "seurat_object.qs2 with the clustered object. Re-runnable at new "
        "resolutions without redoing the preparation."
    ),
    graph_id="clustering_agent",
)
