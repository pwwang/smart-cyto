"""
Async subagent for object metadata work — "whenever" the object is edited.

Tools from the main server, in two layers:
- ``mutate_meta`` — the structured path over
  ``biopipen.utils::MutateSeuratMeta`` (set, recode, derive, drop a column;
  ``<column>:ident`` sets the identity), with a shape guard that refuses a
  mutation changing the number of cells
- ``run_r_code`` — the guarded R escape hatch, only for what ``mutate_meta``
  cannot express (file writers are blocked)
- ``write_artifact`` — explicit atomic writer for safe text/data files
  (``.csv``, ``.tsv``, ``.json``, ``.txt``, ``.md``) inside the session

Its own agent because metadata work is open-ended; every run is a
modification, autosaved to ``seurat_object.qs2``.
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
    .parent.parent.joinpath("prompts", "mutate_sys.md")
)

_MUTATE_TOOLS = ("mutate_meta", "run_r_code", "write_artifact")

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-main")
        if t.name.split("__")[-1] in _MUTATE_TOOLS
    ],
    middleware=[TodoListMiddleware(), SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="mutate_agent",
    description=(
        "Change the session's Seurat object metadata: add, recode, derive or "
        "drop metadata columns (e.g. a clinical group), with a guarded R "
        "snippet for what the structured tool cannot express. The metadata "
        "only — the set of cells must not change. The modified object is "
        "autosaved to seurat_object.qs2."
    ),
    graph_id="mutate_agent",
)
