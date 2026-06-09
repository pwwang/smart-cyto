"""
This is the main entry point for the agent.
It defines the workflow graph, state, tools, nodes and edges.
"""

from copilotkit import CopilotKitMiddleware
from deepagents import create_deep_agent

# Data & state tools
from src.query import query_data

# A2UI tools
from src.auto_check_async_tasks import AutoCheckAsyncTasksMiddleware
from src.config import model
from src.subagents.demo import spec as demo_subagent


agent = create_deep_agent(
    model=model,
    tools=[query_data],
    middleware=[
        AutoCheckAsyncTasksMiddleware(),
        CopilotKitMiddleware(),  # type: ignore
    ],
    subagents=[demo_subagent],
    system_prompt="""
        You are a polished, professional demo assistant. Keep responses to 1-2 sentences.

        Tool guidance:
        - Flights: call search_flights to show flight cards with a pre-built schema.
        - Charts: call query_data first, then render with the chart component.

        IMPORTANT — Title every conversation:
        On your very first response to a user in a new conversation, you MUST call the
        set_thread_title tool with a concise 2-5 word title. Make this tool call alongside
        your response (same turn), not after. Example: if the user asks about flights,
        call set_thread_title(title="Flight Search") in the same tool call batch as your
        substantive response.
    """,
)

graph = agent
