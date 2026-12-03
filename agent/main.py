"""
This is the main entry point for the agent.
It defines the workflow graph, state, tools, nodes and edges.
"""

from pathlib import Path
from copilotkit import CopilotKitMiddleware
from deepagents import create_deep_agent
from langchain.agents.middleware import TodoListMiddleware

# Apply patches before creating the agent (must precede create_deep_agent).
import src.patches  # noqa: F401 — monkey-patches deepagents for session_id sharing

from src.auto_check_async_tasks import AutoCheckAsyncTasksMiddleware
from src.auto_title_middleware import AutoTitleMiddleware
from src.config import model

from src.subagents.sampletable import agent as st_subagent, spec as st_async_subagent
from src.subagents.preprocessing import spec as pp_subagent
from src.subagents.clustering import spec as cl_subagent
from src.subagents.celltype_annotation import spec as cta_subagent
from src.subagents.differential import spec as de_subagent
from src.subagents.mutate import spec as mu_subagent
from src.subagents.insights import spec as ins_subagent
from src.tools import check_mcp
from src.mcp_server import get_tools as get_mcp_tools
from src.mode_middleware import ModeMiddleware

agent = create_deep_agent(
    model=model,
    tools=[
        check_mcp,
        *[
            t
            for t in get_mcp_tools("smart-cyto-main")
            # insights_agent owns the report and the evidence lanes (stages
            # 13-14). The main agent must delegate, not assemble them itself —
            # the same leak that let it run DE with run_r_code instead of
            # delegating to differential_agent.
            if t.name.split("__")[-1]
            not in {
                "build_report",
                "get_insight_context",
                "search_literature",
                "write_literature_synthesis",
            }
        ],
    ],
    middleware=[
        # Enforces the composer's mode: strips every tool in ask, appends the mode's instruction in plan/ask. First in
        # the list so the override is the outermost model-call wrapper.
        ModeMiddleware(),
        # deepagents 0.7 no longer installs TodoListMiddleware by default
        # (no write_todos, no todos channel, no planning prose). This project's
        # recorded runs used write_todos, and plan mode needs the todos channel.
        # Single-purpose subagents deliberately go without it.
        TodoListMiddleware(),
        AutoCheckAsyncTasksMiddleware(),
        CopilotKitMiddleware(),  # type: ignore
        AutoTitleMiddleware(),
    ],
    subagents=[
        st_subagent,
        st_async_subagent,
        pp_subagent,
        cl_subagent,
        cta_subagent,
        de_subagent,
        mu_subagent,
        ins_subagent,
    ],
    system_prompt=(
        Path(__file__).parent.joinpath("src", "prompts", "main_sys.md").read_text()
    ),
).with_config({"recursion_limit": 200})

graph = agent
