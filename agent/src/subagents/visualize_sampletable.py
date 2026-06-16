"""
Async subagent for visualizing sample table data using the plotthis R package.

Provides two tools:
- ``lookup_plot_function`` — search the plotthis catalog
- ``call_plot_function`` — execute a plotthis function via the R daemon
"""

from __future__ import annotations

from pathlib import Path

from deepagents import AsyncSubAgent, create_deep_agent
from src.mcp_server import get_tools as get_mcp_tools

from src.config import model

# -- Build the graph ----------------------------------------------------------

_sys_prompt_path = (
    Path(__file__)
    .parent.parent.joinpath("prompts", "visualize_sampletable_sys.md")
)

graph = create_deep_agent(
    model=model,
    tools=[*get_mcp_tools("smart-cyto-visualize_sampletable")],
    system_prompt=_sys_prompt_path.read_text(),
)

spec = AsyncSubAgent(
    name="visualize_sampletable_agent",
    description=(
        "Visualize the sample table data using R plotthis visualization package. "
        "Creates publication-quality plots (bar, scatter, violin, heatmap, "
        "dim-reduction, and more) from sample metadata."
    ),
    graph_id="visualize_sampletable_agent",
)
