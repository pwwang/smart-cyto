"""The mode middleware: instruction injection and tool stripping.

No LangGraph run, no R — a stub request records what the middleware hands on.

Two traps this file exists to keep closed:

- `FakeRequest.override()` copies, as the real `ModelRequest.override()` does. A
  stub that mutated itself and returned `self` would let these tests pass while
  observing nothing: the middleware's whole job is to hand the handler a
  *different* request than the one it was given, so the assertions below read the
  handler's view (`seen`), not the request the test started with.
- Read the message with `.text`, not `str(message.content)`. The middleware
  appends the instruction as a content *block*, so `.content` is a list whose
  `str()` escapes the newlines — a multi-line instruction could then never be
  found, which looks like a broken middleware rather than a broken assertion.
"""

from __future__ import annotations

import copy

from langchain_core.messages import SystemMessage
from src.mode_middleware import ASK_INSTRUCTION, PLAN_INSTRUCTION, ModeMiddleware


class FakeRequest:
    def __init__(self, mode: str | None, system_message=None, tools=None):
        self.state = {} if mode is None else {"mode": mode}
        self.system_message = system_message or SystemMessage(content="BASE")
        self.tools = ["a_tool"] if tools is None else tools
        self.tool_choice = None
        self.overrides: dict = {}

    def override(self, **kwargs):
        clone = copy.copy(self)
        clone.state = dict(self.state)
        clone.overrides = dict(self.overrides, **kwargs)
        for key, value in kwargs.items():
            setattr(clone, key, value)
        return clone


def run(mode: str | None):
    request = FakeRequest(mode)
    seen = {}

    def handler(req):
        seen["tools"] = req.tools
        seen["tool_choice"] = req.tool_choice
        seen["system"] = req.system_message.text if req.system_message else None
        return "ok"

    middleware = ModeMiddleware()
    middleware.wrap_model_call(request, handler)
    return seen, request


def test_default_is_untouched():
    seen, request = run(None)
    assert request.overrides == {}, "the middleware must not mutate the request it was given"
    assert seen["tools"] == ["a_tool"]
    assert PLAN_INSTRUCTION not in seen["system"]
    assert ASK_INSTRUCTION not in seen["system"]


def test_plan_appends_the_plan_instruction_only():
    seen, _ = run("plan")
    assert seen["tools"] == ["a_tool"], "Plan mode keeps every tool"
    assert PLAN_INSTRUCTION in seen["system"]
    assert ASK_INSTRUCTION not in seen["system"]


def test_ask_strips_tools_and_appends_the_ask_instruction():
    seen, _ = run("ask")
    assert seen["tools"] == []
    assert seen["tool_choice"] == "none"
    assert ASK_INSTRUCTION in seen["system"]
    assert PLAN_INSTRUCTION not in seen["system"]


def test_unknown_mode_is_treated_as_agent():
    seen, request = run("banana")
    assert request.overrides == {}
    assert seen["tools"] == ["a_tool"]
    assert PLAN_INSTRUCTION not in seen["system"]
    assert ASK_INSTRUCTION not in seen["system"]
