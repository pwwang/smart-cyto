"""
Async subagent for markers, differential expression and enrichment
(stages 9-12).

Tools from the seurat_prep server:
- ``get_cluster_markers`` — each cluster's top positive markers
- ``get_de_args`` / ``run_de`` — marker mode (per group of a column) or
  contrast mode (two groups), written as a table (with exact FDR05 and
  FDR05+LFC05 threshold counts)
- ``summarise_de`` / ``compare_de_sets`` — pure-Python CSV tools to summarise
  a DE table at custom thresholds or compare two DE contrast tables (overlap,
  direction concordance, Jaccard, zero-hit flags) without ``seurat_object.qs2``
- ``list_enrichment_gene_sets`` / ``get_enrichment_args`` /
  ``run_enrichment`` — over-representation over a gene list, e.g. one
  group's DE result (the stage-12 loop)
- ``pseudobulk_counts`` / ``pseudobulk_de`` / ``pseudobulk_support`` —
  donor-level pseudobulk aggregation, edgeR-QLF DE, and DEG-support comparison

One agent for the family because markers, DE and enrichment are one analysis
loop. None of these modifies the Seurat object on disk; the Seurat analysis
tools append to ``commands``, while ``pseudobulk_*`` only write artifacts
under ``pseudobulk-output/`` and ``summarise_de`` / ``compare_de_sets`` read
CSVs directly (optionally writing comparison CSVs under ``differential-output/``)
without modifying ``seurat_object.qs2`` or appending to ``commands``.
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
    .parent.parent.joinpath("prompts", "differential_sys.md")
)

_DIFFERENTIAL_TOOLS = (
    "get_cluster_markers",
    "get_de_args",
    "run_de",
    "summarise_de",
    "compare_de_sets",
    "list_enrichment_gene_sets",
    "get_enrichment_args",
    "run_enrichment",
    "pseudobulk_counts",
    "pseudobulk_de",
    "pseudobulk_support",
)

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-seurat_prep")
        if t.name.split("__")[-1] in _DIFFERENTIAL_TOOLS
    ],
    middleware=[TodoListMiddleware(), SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="differential_agent",
    description=(
        "Marker genes, differential expression, DE CSV summary and set "
        "comparison (summarise_de, compare_de_sets), donor-level pseudobulk "
        "aggregation/edgeR-QLF/support checks, and pathway enrichment on the "
        "session's Seurat object: per-group markers, two-group contrasts, and "
        "over-representation of a gene list (e.g. one group's DE result) "
        "against gene sets. Writes the tables to the session's artifacts; "
        "does not modify the object."
    ),
    graph_id="differential_agent",
)
