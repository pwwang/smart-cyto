"""Dedicated provider graph for CopilotKit dynamic follow-up suggestions.

Registered in ``agent/langgraph.json`` as ``suggest_agent``. Runs a single
model call bound to the ``copilotkitSuggest`` structured-output tool — no MCP
tools, no state-writing middleware, and no tool execution loop.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

from src.config import model


class SuggestionItem(BaseModel):
    title: str = Field(
        description="Short button label (at most 6 words) naming the concrete next step."
    )
    message: str = Field(
        description="Exact message to send to the agent when the user clicks this suggestion."
    )


class CopilotKitSuggestArgs(BaseModel):
    suggestions: list[SuggestionItem] = Field(
        min_length=2,
        max_length=3,
        description="2 to 3 concrete, session-specific next steps.",
    )


@tool("copilotkitSuggest", args_schema=CopilotKitSuggestArgs)
def copilotkit_suggest(suggestions: list[SuggestionItem]) -> str:
    """Return 2-3 concrete follow-up suggestions for the current analysis session."""
    return ""


TOOLS = [copilotkit_suggest]

SYSTEM_PROMPT = """\
You generate concrete follow-up suggestions for an scRNA-seq analysis session in Smart-Cyto.

Always respond by calling the `copilotkitSuggest` tool with 2 to 3 suggestions. Do not answer with plain text.

Rules for every suggestion:
- Derive suggestions strictly from the conversation, completed stage, artifacts present, and user question in this session.
- Propose concrete next analysis steps (for example, running the next pipeline stage, inspecting a produced plot/table, testing markers or differential expression on specific clusters/groups, or refining parameters).
- Never repeat an analysis step that has already finished unless the user asked to redo it.
- Never propose generic filler such as "Tell me more", "Explain this", or "What can you do?".
- Keep `title` concise (at most 6 words).
- Set `message` to the exact, self-contained prompt text to send when clicked.
"""


class SuggestState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    context: list[Any]
    async_tasks: dict[str, Any]


SuggestState.__annotations__["ag-ui"] = dict[str, Any]


def _format_system_prompt(state: SuggestState) -> str:
    parts = [SYSTEM_PROMPT.rstrip()]

    context_items: list[Any] = []
    for raw in (state.get("context"), (state.get("ag-ui") or {}).get("context")):
        if isinstance(raw, list):
            context_items.extend(raw)

    if context_items:
        lines = []
        for item in context_items:
            if isinstance(item, dict) and ("description" in item or "value" in item):
                desc = item.get("description", "")
                val = item.get("value", "")
                lines.append(f"- {desc}: {val}" if desc else f"- {val}")
            else:
                lines.append(f"- {item}")
        parts.append("Session context:\n" + "\n".join(lines))

    async_tasks = state.get("async_tasks")
    if isinstance(async_tasks, dict) and async_tasks:
        parts.append(
            "Session async tasks:\n" + json.dumps(async_tasks, default=str)
        )

    return "\n\n".join(parts)


_bound_model = model.bind_tools(TOOLS, tool_choice="copilotkitSuggest")


async def _suggest(state: SuggestState) -> dict[str, list[AnyMessage]]:
    history = [
        m for m in state.get("messages", []) if not isinstance(m, SystemMessage)
    ]
    prompt_messages: list[AnyMessage] = [
        SystemMessage(content=_format_system_prompt(state)),
        *history,
    ]
    response = await _bound_model.ainvoke(prompt_messages)
    return {"messages": [response]}


graph = (
    StateGraph(SuggestState)
    .add_node("suggest", _suggest)
    .add_edge(START, "suggest")
    .add_edge("suggest", END)
    .compile()
    .with_config({"recursion_limit": 5})
)
