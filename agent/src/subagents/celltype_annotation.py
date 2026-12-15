"""
Async subagent for cell-type annotation (the marker → label → write-back loop).

Provides two tools, both from the seurat_prep MCP server:
- ``get_cluster_markers`` — each cluster's top positive markers, plus a
  ready-to-answer prompt built in LLMCelltype's wording
- ``set_cell_types`` — write the LLM's cluster → cell-type mapping into the
  object's ``celltype`` column (autosaved to seurat_object.qs2)

Separate from ``preprocessing_agent`` because annotation is iterative —
re-clustering at a new resolution invalidates the labels and annotation is
re-run against the new clusters, without redoing normalize/scale/PCA.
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
    .parent.parent.joinpath("prompts", "celltype_annotation_sys.md")
)

# Only the annotation half of the seurat_prep server — never the clustering tools.
_ANNOTATION_TOOLS = ("get_cluster_markers", "set_cell_types")

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-seurat_prep")
        if t.name.split("__")[-1] in _ANNOTATION_TOOLS
    ],
    middleware=[TodoListMiddleware(), SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="celltype_annotation",
    description=(
        "Annotate the session's clustered Seurat object: read each cluster's "
        "marker genes, decide the cell-type labels with your own model, and "
        "write them into the object's celltype column. Meant to be re-runnable "
        "after a re-clustering (e.g. at a new resolution) without redoing prep."
    ),
    graph_id="celltype_annotation",
)
