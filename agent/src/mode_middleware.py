"""Mode middleware — Phase 0 probe (see Phase 3 for the full implementation).

Task 0.1 of `.hermes/plans/2026-09-10_211536-smart-cyto-mode-selector.md`: prove
that a middleware can actually take the tools away from the model before any UI
is built on that assumption. The mode is hardcoded here; Phase 3 reads it from
agent state.
"""

from __future__ import annotations

from typing import cast

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.messages import SystemMessage

# Task 0.2: the mode now comes from agent state, which is where the frontend
# will put it. Absent => agent mode, so nothing changes for callers that never
# set it.

ASK_INSTRUCTION = (
    "ASK MODE — do not call any tools. Answer from what you already know; say so "
    "if you cannot."
)


class ModeState(AgentState):
    mode: str


def _with_instruction(request, text: str) -> SystemMessage:
    """Append an instruction to the request's system message."""
    base = request.system_message
    if base is not None:
        # content_blocks is the 1.x accessor; fall back to the raw content if a
        # future langchain renames it, so the probe fails only for the reason it
        # is testing.
        blocks = getattr(base, "content_blocks", None)
        if blocks is None:
            blocks = [{"type": "text", "text": str(base.content)}]
        content = [*blocks, {"type": "text", "text": f"\n\n{text}"}]
    else:
        content = [{"type": "text", "text": text}]
    return SystemMessage(content=cast("list[str | dict[str, str]]", content))


def _mode_of(request) -> str:
    """The mode carried in agent state (absent => agent mode)."""
    state = getattr(request, "state", None)
    if isinstance(state, dict):
        return str(state.get("mode") or "agent")
    return "agent"


class ModeMiddleware(AgentMiddleware):
    state_schema = ModeState

    def _ask_request(self, request):
        """The request with every tool removed and the Ask instruction added."""
        return request.override(
            tools=[],
            tool_choice="none",
            system_message=_with_instruction(request, ASK_INSTRUCTION),
        )

    def wrap_model_call(self, request, handler):
        if _mode_of(request) == "ask":
            return handler(self._ask_request(request))
        return handler(request)

    async def awrap_model_call(self, request, handler):
        # The graph runs async, so this path is the one that matters: it must
        # await the (async) handler. Delegating to the sync method above hands
        # back an un-awaited coroutine and the model node never completes.
        if _mode_of(request) == "ask":
            return await handler(self._ask_request(request))
        return await handler(request)
