"""
The sample-table agent (stage 1), exported for both dispatch types.

Discovery is synchronous — nothing can be planned before the sample table
exists — so ``agent`` (a ``CompiledSubAgent`` for ``task``) carries the
discovery tools plus ``edit_sampletable``, which adds the clinical columns the
table needs before loading. Plotting runs against the table directly, is not
on the critical path, and can run beside Seurat loading, so ``spec`` (an
``AsyncSubAgent`` for ``start_async_task``) carries the sample-table plotting
tools. Both are named ``sampletable_agent`` and share one prompt.
"""
from __future__ import annotations

import src.patches  # noqa: F401 — strips deepagents' filesystem tools (analysis goes through MCP)

from pathlib import Path

from deepagents import AsyncSubAgent, CompiledSubAgent, create_deep_agent
from langchain.agents.middleware import TodoListMiddleware
from src.mcp_server import get_tools as get_mcp_tools

from src.config import model
from src.mode_middleware import SanitizeMessageContentMiddleware

# -- Build the graphs ---------------------------------------------------------

_sys_prompt_path = (
    Path(__file__)
    .parent.parent.joinpath("prompts", "sampletable_sys.md")
)

_DISCOVERY_TOOLS = {
    "smart-cyto-discover_dataset": ("discover_dataset",),
    "smart-cyto-prepare_dataset": ("prepare_dataset",),
    "smart-cyto-visualize_sampletable": ("read_sampletable",),
    "smart-cyto-main": ("edit_sampletable",),
}

_PLOT_TOOLS = (
    "read_sampletable",
    "list_plot_functions",
    "validate_selected_plot_function",
    "get_plot_function_args",
    "call_plot_function",
)

graph = create_deep_agent(
    model=model,
    tools=[
        t
        for server, names in _DISCOVERY_TOOLS.items()
        for t in get_mcp_tools(server)
        if t.name.split("__")[-1] in names
    ],
    middleware=[SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

plot_graph = create_deep_agent(
    model=model,
    tools=[
        t
        for t in get_mcp_tools("smart-cyto-visualize_sampletable")
        if t.name.split("__")[-1] in _PLOT_TOOLS
    ],
    middleware=[TodoListMiddleware(), SanitizeMessageContentMiddleware()],
    system_prompt=_sys_prompt_path.read_text(),
)

agent = CompiledSubAgent(
    name="sampletable_agent",
    description=(
        "Discover scRNA-seq datasets under a path and build (or update) the "
        "session's sample table, and add clinical/metadata columns to it "
        "(a clinical file, or sample -> group assignments)."
    ),
    runnable=graph,
)

spec = AsyncSubAgent(
    name="sampletable_agent",
    description=(
        "Visualize the sample table metadata with R plotthis "
        "(bar, scatter, violin, heatmap, ...): sample counts per group, QC "
        "metric distributions. Works on the sample table directly, not the "
        "Seurat object."
    ),
    graph_id="sampletable_agent",
)
