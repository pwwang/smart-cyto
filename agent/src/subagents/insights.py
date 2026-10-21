"""
Async subagent for interpretation and the final report.

Tools from the main server, both read-only:
- ``get_seurat_object_status`` — the ``commands`` timeline, the
  authoritative record of which stages ran
- ``build_report`` — assembles the session's artifacts into an HTML report;
  its response lists the sections it found and what is missing

Its own agent because interpretation feeds a document (DESIGN.md stages
13-14): the narrative is written from what is actually on disk, and the
report takes whatever exists. Nothing here runs analysis.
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
    .parent.parent.joinpath("prompts", "insights_sys.md")
)

_INSIGHTS_TOOLS = ("build_report", "get_seurat_object_status")

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-main")
        if t.name.split("__")[-1] in _INSIGHTS_TOOLS
    ],
    middleware=[TodoListMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="insights_agent",
    description=(
        "Interpret the analysis and write the final report: reads the "
        "object's `commands` timeline and the session's artifacts, writes a "
        "short biological narrative from what is actually on disk, and "
        "assembles `report.html` with build_report. Read-only — it runs no "
        "analysis and says which stages are missing instead of describing "
        "them."
    ),
    graph_id="insights_agent",
)
