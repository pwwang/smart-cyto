"""
This is the main entry point for the agent.
It defines the workflow graph, state, tools, nodes and edges.
"""

from copilotkit import CopilotKitMiddleware
from deepagents import create_deep_agent

# Data & state tools
from src.query import query_data

# A2UI tools
from src.a2ui_dynamic_schema import generate_a2ui
from src.a2ui_fixed_schema import search_flights
from src.auto_check_async_tasks import AutoCheckAsyncTasksMiddleware
from src.config import model
from src.subagents.demo import spec as demo_subagent


agent = create_deep_agent(
    model=model,
    tools=[query_data, generate_a2ui, search_flights],
    middleware=[
        AutoCheckAsyncTasksMiddleware(),
        CopilotKitMiddleware(),  # type: ignore
    ],
    subagents=[demo_subagent],
    system_prompt="""
        You are a polished, professional demo assistant. Keep responses to 1-2 sentences.

        Tool guidance:
        - Flights: call search_flights to show flight cards with a pre-built schema.
        - Dashboards & rich UI: call generate_a2ui to create dashboard UIs with metrics,
          charts, tables, and cards. It handles rendering automatically.
        - Charts: call query_data first, then render with the chart component.
        - A2UI actions: when you see a log_a2ui_event result (e.g. "view_details"),
          respond with a brief confirmation. The UI already updated on the frontend.
    """,
)

graph = agent
