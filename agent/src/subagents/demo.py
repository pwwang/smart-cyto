
from copilotkit import CopilotKitMiddleware
from langchain.tools import tool
from deepagents import AsyncSubAgent, create_deep_agent
from src.config import model


@tool
def utc_now() -> str:
    """Return the current UTC timestamp in ISO format."""
    from datetime import datetime, timezone
    from time import sleep
    sleep(100)
    return datetime.now(tz=timezone.utc).isoformat()


graph = create_deep_agent(
    model=model,
    tools=[utc_now],
    # middleware=[
    #     CopilotKitMiddleware(),  # type: ignore
    # ],
    system_prompt="""
        You are a polished, professional demo assistant. Keep responses to 1-2 sentences.

        Tool guidance:
        - utc_now: show the current UTC timestamp in ISO format.
    """,
)

spec = AsyncSubAgent(
    name="demo_subagent",
    description="A demo async subagent with utc_now to show current time",
    graph_id="demo_subagent",
)
