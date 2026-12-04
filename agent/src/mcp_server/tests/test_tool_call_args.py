"""Tool-call ``args`` normalisation: helper, message builder, and state reads.

Offline: no network, no real LLM. The checkpointer test uses the real
``AsyncSqliteSaver`` (no hand-written checkpoint rows).
"""

from __future__ import annotations

import json
import threading

import pytest

from src.tool_call_args import normalize_tool_call_args

POISONED = [
    '{"path": "/a"}{"path": "/b"}',
    "{}",
    '{"session_id": ""}{"func": "run_seurat_prep"}',
]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"path": "/a"}{"path": "/b"}', {"path": "/a"}),
        ("{}", {}),
        ('{"session_id": ""}{"func": "run_seurat_prep"}', {"session_id": ""}),
        ("not json", {}),
        ({"already": "a dict"}, {"already": "a dict"}),
    ],
)
def test_normalize_tool_call_args_keeps_the_first_object(raw, expected):
    assert normalize_tool_call_args(raw, tool="ls") == expected


def test_normalize_tool_call_args_never_returns_a_string():
    for raw in [*POISONED, "not json", "", None, 42]:
        assert isinstance(normalize_tool_call_args(raw, tool="ls"), dict)


def test_message_builder_never_emits_string_args():
    """The AG-UI adapter must build AIMessages whose ``args`` are dicts."""
    from src.patches.agui_tool_args import apply_patch

    apply_patch()

    from ag_ui.core import AssistantMessage, FunctionCall, ToolCall
    from ag_ui_langgraph.utils import agui_messages_to_langchain

    def agui(arguments: str):
        return AssistantMessage(
            id="a1",
            role="assistant",
            content="",
            tool_calls=[
                ToolCall(
                    id="c1",
                    type="function",
                    function=FunctionCall(name="ls", arguments=arguments),
                )
            ],
        )

    inputs = [*POISONED, "not json", json.dumps({"already": "a dict"})]
    messages = agui_messages_to_langchain([agui(raw) for raw in inputs])

    assert len(messages) == len(inputs)
    for message, raw in zip(messages, inputs):
        (call,) = message.tool_calls
        assert isinstance(call["args"], dict), (raw, call["args"])


@pytest.mark.asyncio
async def test_poisoned_checkpoint_state_read_is_sanitised(tmp_path, monkeypatch):
    """Reading a stored concatenated ``args`` yields a dict instead of raising."""
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.graph.message import add_messages

    from src import sqlite_checkpointer as cp

    path = tmp_path / "cp.db"
    monkeypatch.setattr(cp, "_db_path", lambda: str(path))
    monkeypatch.setattr(cp, "_conn_local", threading.local())

    def poisoned_message():
        return {
            "id": "m1",
            "type": "ai",
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "name": "ls",
                    "args": '{"path": "/a"}{"path": "/b"}',
                    "type": "tool_call",
                }
            ],
        }

    config = {"configurable": {"thread_id": "t-poisoned", "checkpoint_ns": ""}}
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": [poisoned_message()]}

    wrapped = cp.create_checkpointer()
    async with wrapped as saver:
        saved = await saver.aput(
            config, checkpoint, {"source": "input", "step": -1}, {}
        )
        await saver.aput_writes(saved, [("messages", [poisoned_message()])], "task-1")

        loaded = await saver.aget_tuple(saved)

    assert loaded is not None
    stored = loaded.checkpoint["channel_values"]["messages"][0]
    assert stored["tool_calls"][0]["args"] == {"path": "/a"}
    written = loaded.pending_writes[0][2][0]
    assert written["tool_calls"][0]["args"] == {"path": "/a"}

    # The reducer that raised on the raw string now accepts the message.
    merged = add_messages([], [written])
    assert merged[0].tool_calls[0]["args"] == {"path": "/a"}
