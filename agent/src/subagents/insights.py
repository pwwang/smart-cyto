"""
Async subagent for research-grounded interpretation and the final report.

Tools from the main server:
- ``get_seurat_object_status`` — the ``commands`` timeline, the
  authoritative record of which stages ran
- ``build_report`` — assembles the session's artifacts into an HTML report;
  its response lists the sections it found and what is missing
- ``get_insight_context`` — bounded dataset facts (raw labels as stored)
- ``search_literature`` — Europe PMC evidence, persisted per session
- ``write_literature_synthesis`` — validates and persists the sources,
  findings and proposed follow-up analyses

Its own agent because interpretation feeds a document (DESIGN.md stages
13-14): the narrative is written from what is actually on disk, external
evidence is kept separate from dataset-derived results, and it proposes
follow-up analyses for the user to approve — it does not dispatch other
agents, and nothing here runs analysis.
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
    .parent.parent.joinpath("prompts", "insights_sys.md")
)

_INSIGHTS_TOOLS = (
    "get_seurat_object_status",
    "build_report",
    "get_insight_context",
    "search_literature",
    "write_literature_synthesis",
)

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-main")
        if t.name.split("__")[-1] in _INSIGHTS_TOOLS
    ],
    middleware=[TodoListMiddleware(), SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="insights_agent",
    description=(
        "Interpret the analysis and write the final report: reads the "
        "object's `commands` timeline and the session's artifacts, decides "
        "whether the context supports literature queries, searches Europe "
        "PMC, and keeps external evidence separate from dataset-derived "
        "results. Proposes at most three follow-up analyses for the user to "
        "approve — it does not dispatch other agents or run analysis — and "
        "assembles `report.html` with build_report."
    ),
    graph_id="insights_agent",
)
