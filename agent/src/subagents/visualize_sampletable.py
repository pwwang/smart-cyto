"""
Async subagent for visualizing sample table data using the plotthis R package.

Provides two tools:
- ``lookup_plot_function`` — search the plotthis catalog
- ``call_plot_function`` — execute a plotthis function via the R daemon
"""

from __future__ import annotations

import json
from pathlib import Path

from deepagents import AsyncSubAgent
from langchain.agents import create_agent
from langchain.tools import tool

from src.config import model
from src.mcp_server.plotthis.catalog import search_catalog, lookup_result_to_markdown, get_function_spec
from src.mcp_server.utils import call_rfunction, samples_table_path


@tool
def lookup_plot_function(query: str) -> str:
    """Find the best plotthis R visualization function for your data.

    Describe what you want to visualize — the plot type (bar, scatter, violin,
    heatmap, etc.), the variables from the sample table, and how data should be
    grouped or split.

    **Always call this FIRST** before ``call_plot_function``.

    Args:
        query: Natural-language description of the desired plot. Examples:
            - "bar plot of cell counts per group"
            - "scatter plot comparing nCount_RNA vs nFeature_RNA colored by Group"
            - "violin plot showing gene counts distribution with statistical tests"
            - "heatmap of top marker genes"
            - "UMAP dimension plot colored by cluster"

    Returns:
        Markdown list of matching functions with descriptions and parameter
        documentation. Use this to build the ``params`` JSON for
        ``call_plot_function``.
    """
    results = search_catalog(query)
    return lookup_result_to_markdown(results)


@tool
async def call_plot_function(
    function_name: str = "",
    params: str = "{}",
    session_id: str = "",
) -> str:
    """Execute a plotthis R visualization function on the sample table.

    **Call ``lookup_plot_function`` FIRST** to find the right function name and
    discover its parameters, then call this tool with the chosen function.

    Args:
        function_name: Exact name of the plotthis function
            (e.g. "BarPlot", "ScatterPlot", "ViolinPlot").
            Must match what ``lookup_plot_function`` returns.
        params: JSON string of ALL keyword arguments for the function.
            The ``data`` argument is handled automatically.
            Example: ``{"x": "Group", "y": "nCount_RNA", "palette": "Dark2"}``
        session_id: Session ID provided in your task description.
            Required to locate the sample table.

    Returns:
        Markdown text. On success, includes an embedded plot image
        (``![title](data:image/png;base64,...)``). On failure, the error.
    """
    if not function_name:
        return (
            "Error: `function_name` is required. "
            "Call `lookup_plot_function` first to find the right function."
        )
    if not session_id:
        return "Error: `session_id` is required. It was provided in your task description."

    # Validate function name against catalog
    spec = get_function_spec(function_name)
    if spec is None:
        return (
            f"Error: Unknown function '{function_name}'. "
            f"Call `lookup_plot_function` to find valid functions."
        )

    # Parse params JSON
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return (
            f"Error: `params` must be valid JSON. {e}\n"
            f"Received: {params[:200]}"
        )
    if not isinstance(r_args, dict):
        return "Error: `params` must be a JSON object (dictionary)."

    # Locate the sample table
    table_path = await samples_table_path(session_id)
    if not table_path.exists():
        return (
            f"Error: No sample table found for session '{session_id}'. "
            f"Expected at: {table_path}\n"
            f"Run the discover_dataset_agent before visualizing."
        )

    # Build R setup: load plotthis and the sample table
    setup = (
        f"library(plotthis)\n"
        f"data <- read.csv('{table_path}', sep='\\t', check.names=FALSE)\n"
    )

    # Inject the data argument (always "r:data" to reference the in-memory data frame)
    r_args["data"] = "r:data"

    # Build a short tag for the SQLite DB
    import hashlib
    tag = f"viz_{hashlib.md5(session_id.encode()).hexdigest()[:12]}"

    try:
        result = await call_rfunction(
            rfunction=function_name,
            args=r_args,
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
        )
    except TimeoutError:
        return (
            f"Error: R function '{function_name}' timed out (5 minute limit). "
            f"Try a simpler plot or check that plotthis is installed."
        )
    except RuntimeError as e:
        return f"Error executing '{function_name}': {e}"
    except Exception as e:
        return f"Unexpected error executing '{function_name}': {type(e).__name__}: {e}"

    # Format the result
    if isinstance(result, str) and result.startswith("data:image"):
        caption = r_args.get("title") or f"{function_name} visualization"
        return f"![{caption}]({result})"
    elif result is not None:
        return f"**{function_name}** result:\n```json\n{json.dumps(result, indent=2)}\n```"
    else:
        return f"**{function_name}** completed successfully."


# -- Build the graph ----------------------------------------------------------

_sys_prompt_path = (
    Path(__file__)
    .parent.parent.joinpath("prompts", "visualize_sampletable_sys.md")
)

graph = create_agent(
    model=model,
    tools=[lookup_plot_function, call_plot_function],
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
