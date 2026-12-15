"""Composer mode enforcement.

The composer's selector writes `mode` into agent state ('agent' | 'plan' | 'ask').
This middleware turns that into behaviour: Plan injects the plan-mode protocol,
Ask additionally empties the request's tool list so no tool can run even if the
model tries. Unknown or missing values behave as 'agent'.

The instruction text lives in src/prompts/mode_plan.md / mode_ask.md and is read
once at import — one source per mode, referenced by the prompt rather than
duplicated in it.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.messages import SystemMessage

_PROMPTS = Path(__file__).parent / "prompts"
PLAN_INSTRUCTION = (_PROMPTS / "mode_plan.md").read_text(encoding="utf-8").strip()
ASK_INSTRUCTION = (_PROMPTS / "mode_ask.md").read_text(encoding="utf-8").strip()


class ModeState(AgentState):
    """`mode` is the only key this middleware adds to the graph state."""

    mode: str


# Plan mode's tool. Agent mode must not offer it: a model that calls it there
# ends its turn waiting for an approval the UI never sends (observed: mode
# "agent", propose_plan called, async_tasks empty, run idle).
PLAN_ONLY_TOOLS = frozenset({"propose_plan"})


def _sanitized_messages(messages):
    """Replace empty list/tuple content with "" (gateways reject empty arrays)."""
    return [
        msg.model_copy(update={"content": ""})
        if isinstance(getattr(msg, "content", None), (list, tuple)) and not msg.content
        else msg
        for msg in messages
    ]


def _override(request, **kwargs):
    """Override the request, sanitising empty-list message content if present."""
    messages = getattr(request, "messages", None)
    if messages is not None:
        kwargs["messages"] = _sanitized_messages(messages)
    return request.override(**kwargs)


def _without_plan_tools(request):
    """The request with the Plan-only tools removed (no-op when absent)."""
    tools = [t for t in (request.tools or []) if getattr(t, "name", "") not in PLAN_ONLY_TOOLS]
    return _override(request, tools=tools)


def _appended(request, text: str) -> SystemMessage:
    """Append `text` to the request's system message (the TodoListMiddleware shape)."""
    if request.system_message is not None:
        content = [*request.system_message.content_blocks, {"type": "text", "text": f"\n\n{text}"}]
    else:
        content = [{"type": "text", "text": text}]
    return SystemMessage(content=cast("list[str | dict[str, str]]", content))


class ModeMiddleware(AgentMiddleware):
    state_schema = ModeState

    def wrap_model_call(self, request, handler):
        mode = (request.state or {}).get("mode") or "agent"
        if mode == "ask":
            return handler(
                _override(
                    request,
                    tools=[],
                    tool_choice="none",
                    system_message=_appended(request, ASK_INSTRUCTION),
                )
            )
        if mode == "plan":
            return handler(_override(request, system_message=_appended(request, PLAN_INSTRUCTION)))
        return handler(_without_plan_tools(request))

    async def awrap_model_call(self, request, handler):
        mode = (request.state or {}).get("mode") or "agent"
        if mode == "ask":
            return await handler(
                _override(
                    request,
                    tools=[],
                    tool_choice="none",
                    system_message=_appended(request, ASK_INSTRUCTION),
                )
            )
        if mode == "plan":
            return await handler(_override(request, system_message=_appended(request, PLAN_INSTRUCTION)))
        return await handler(_without_plan_tools(request))


class SanitizeMessageContentMiddleware(AgentMiddleware):
    """Replace empty-list message content with "" before the model call."""

    def wrap_model_call(self, request, handler):
        return handler(_override(request))

    async def awrap_model_call(self, request, handler):
        return await handler(_override(request))
