"""
Async subagent for Seurat object preparation.

Provides two tools:
- ``get_seurat_prep_args`` — run_seurat_prep / run_seurat_clustering parameter
  documentation
- ``run_seurat_prep`` — NormalizeData → FindVariableFeatures → ScaleData →
  RunPCA, then overwrite the common seurat_object.qs2 with the prepared object

The preparation stops at PCA; clustering is its own subagent
(clustering.py) because it is re-runnable at new resolutions.
"""
from __future__ import annotations

from pathlib import Path

from deepagents import AsyncSubAgent, create_deep_agent
from langchain.agents.middleware import TodoListMiddleware
from src.mcp_server import get_tools as get_mcp_tools

from src.config import model

# -- Build the graph ----------------------------------------------------------

_sys_prompt_path = (
    Path(__file__)
    .parent.parent.joinpath("prompts", "seurat_prep_sys.md")
)

# Only the preparation half — clustering and annotation are their own subagents
# (see clustering.py and celltype_annotation.py).
_PREP_TOOLS = ("get_seurat_prep_args", "run_seurat_prep")

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-seurat_prep")
        if t.name.split("__")[-1] in _PREP_TOOLS
    ],
    middleware=[TodoListMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="seurat_prep_agent",
    description=(
        "Prepare the session's Seurat object for clustering (NormalizeData -> "
        "FindVariableFeatures -> ScaleData -> RunPCA) and overwrite "
        "seurat_object.qs2 with the prepared object. Stops at PCA — "
        "clustering is the clustering_agent's job."
    ),
    graph_id="seurat_prep_agent",
)
