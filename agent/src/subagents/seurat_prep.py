"""
Async subagent for unsupervised clustering (Seurat object prep).

Provides two tools:
- ``get_seurat_prep_args`` — run_seurat_prep parameter documentation
- ``run_seurat_prep`` — NormalizeData → … → FindClusters → RunUMAP, then
  overwrite the common seurat_object.qs2 with the clustered object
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

graph = create_deep_agent(
    model=model,
    tools=[*get_mcp_tools("smart-cyto-seurat_prep")],
    middleware=[TodoListMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="seurat_prep_agent",
    description=(
        "Run unsupervised clustering on the session's Seurat object "
        "(NormalizeData -> FindVariableFeatures -> ScaleData -> RunPCA -> "
        "FindNeighbors -> FindClusters) and overwrite seurat_object.qs2 with "
        "the clustered object."
    ),
    graph_id="seurat_prep_agent",
)
