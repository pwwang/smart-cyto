"""After ``start_async_task`` the parent turn ends; the reconcile pass resumes it.

The live GSE350921 run re-entered the model after launching an async subagent
and then polled ``check_async_task`` in a loop. deepagents' ``start_async_task``
returns a ``Command`` with no ``goto``, and `create_agent`'s tools→model edge
ignores ``Command.goto`` — it routes to END only when every executed tool has
``return_direct=True``. The patch in ``src/patches/deepagents_async`` sets that
flag on the launch tool. The server-side reconcile pass
(``session_server.py``) — not a per-model-call poll — then closes the finished
task and resumes the parent.
"""

from __future__ import annotations

import src.patches  # noqa: F401 — applies the deepagents patches under test

import deepagents.middleware.async_subagents as target
from langchain.tools import ToolRuntime


def _spec() -> dict:
    return {
        "name": "preprocessing_agent",
        "description": "dummy",
        "graph_id": "preprocessing_agent",
    }


class _FakeRuns:
    def create(self, **kwargs):
        return {"run_id": "run-1"}

    async def acreate(self, **kwargs):
        return {"run_id": "run-1"}


class _FakeThreads:
    def create(self):
        return {"thread_id": "thread-1"}

    async def acreate(self):
        return {"thread_id": "thread-1"}


class _FakeClient:
    threads = _FakeThreads()
    runs = _FakeRuns()


def test_start_async_task_command_routes_to_end(monkeypatch):
    """Tool layer: the launch tool is marked ``return_direct`` (routes to END)."""
    monkeypatch.setattr(
        target._ClientCache, "get_sync", lambda self, name: _FakeClient()
    )
    tools = target._build_async_subagent_tools([_spec()])
    start = next(t for t in tools if t.name == "start_async_task")
    check = next(t for t in tools if t.name == "check_async_task")

    runtime = ToolRuntime(
        state={}, context={}, config={}, stream_writer=None,
        tool_call_id="c1", store=None,
    )
    command = start.func(
        description="load the data",
        subagent_type="preprocessing_agent",
        runtime=runtime,
    )

    assert start.return_direct is True
    assert check.return_direct is False
    assert "async_tasks" in command.update


def test_graph_ends_after_start_async_task(monkeypatch):
    """Graph layer: `start_async_task` is followed by END, not another model call."""
    from deepagents import create_deep_agent
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from src.mock_model import MockModel

    calls = {"n": 0}

    class _Model(MockModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                msg = AIMessage(
                    content="",
                    tool_calls=[{
                        "name": "start_async_task",
                        "args": {
                            "description": "load the data",
                            "subagent_type": "preprocessing_agent",
                        },
                        "id": "call_1",
                    }],
                )
            else:
                msg = AIMessage(content="second model call")
            return ChatResult(generations=[ChatGeneration(message=msg)])

    monkeypatch.setattr(
        target._ClientCache, "get_sync", lambda self, name: _FakeClient()
    )
    monkeypatch.setattr(
        target._ClientCache, "get_async", lambda self, name: _FakeClient()
    )

    model = _Model(responses={}, default_response="second model call")
    graph = create_deep_agent(
        model=model,
        tools=[],
        subagents=[_spec()],
    )

    result = graph.invoke({"messages": [HumanMessage(content="start")]})

    assert calls["n"] == 1, (
        "the parent re-entered the model after start_async_task "
        f"({calls['n']} model calls)"
    )
    tasks = result.get("async_tasks") or {}
    assert len(tasks) == 1
    task = next(iter(tasks.values()))
    assert task["status"] == "running"
    assert task["thread_id"] == "thread-1"
