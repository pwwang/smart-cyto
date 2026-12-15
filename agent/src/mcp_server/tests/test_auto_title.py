"""Tests for AutoTitleMiddleware's first-exchange detection."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.auto_title_middleware import AutoTitleMiddleware


def test_first_exchange_normal_single_turn():
    messages = [
        HumanMessage(content="Run GSE295129"),
        AIMessage(content="Here is the analysis."),
    ]
    assert AutoTitleMiddleware._first_exchange(messages) == (
        "Run GSE295129",
        "Here is the analysis.",
    )


def test_first_exchange_ignores_synthetic_auto_human_message():
    messages = [
        HumanMessage(content="Run GSE295129"),
        AIMessage(content="", tool_calls=[{"name": "start_async_task", "args": {}, "id": "1"}]),
        ToolMessage(content="started", tool_call_id="1"),
        HumanMessage(content="[auto] Subagent task abc finished with status 'success'."),
        AIMessage(content="Summary of the subagent result."),
    ]
    assert AutoTitleMiddleware._first_exchange(messages) == (
        "Run GSE295129",
        "Summary of the subagent result.",
    )


def test_first_exchange_returns_none_after_second_real_user_turn():
    messages = [
        HumanMessage(content="first"),
        AIMessage(content="r1"),
        HumanMessage(content="follow up"),
        AIMessage(content="r2"),
    ]
    assert AutoTitleMiddleware._first_exchange(messages) is None


def test_first_exchange_extracts_text_blocks_and_ignores_tool_use_blocks():
    tool_only = [
        HumanMessage(content="Run GSE295129"),
        AIMessage(content=[{"type": "tool_use", "id": "1", "name": "t", "input": {}}]),
    ]
    assert AutoTitleMiddleware._first_exchange(tool_only) is None

    text_block = [
        HumanMessage(content="Run GSE295129"),
        AIMessage(content=[{"type": "text", "text": "Done"}]),
    ]
    assert AutoTitleMiddleware._first_exchange(text_block) == (
        "Run GSE295129",
        "Done",
    )
