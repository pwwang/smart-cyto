"""
Async subagent for Seurat object loading, QC, and QC report generation.

Provides three tools:
- ``get_load_seurat_args`` — load_seurat parameter documentation
- ``load_seurat`` — load a Seurat object from the session's sample table
- ``run_qc_report`` — per-sample QC summary + violin plots + HTML report
"""
from __future__ import annotations

from pathlib import Path

from deepagents import AsyncSubAgent, create_deep_agent
from src.mcp_server import get_tools as get_mcp_tools

from src.config import model

# -- Build the graph ----------------------------------------------------------

_sys_prompt_path = (
    Path(__file__)
    .parent.parent.joinpath("prompts", "seurat_qc_sys.md")
)

graph = create_deep_agent(
    model=model,
    tools=[*get_mcp_tools("smart-cyto-seurat_qc")],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="seurat_qc_agent",
    description=(
        "Load a Seurat object from the session's sample table "
        "(with configurable QC parameters), then generate a per-sample QC "
        "report: summary table of QC metrics plus violin plots and a "
        "popup-able HTML report."
    ),
    graph_id="seurat_qc_agent",
)
