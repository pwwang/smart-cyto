"""Contract tests for the dedicated suggest_agent provider graph (no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.subagents import suggest

AGENT_ROOT = Path(__file__).resolve().parents[3]


def test_suggest_tool_contract():
    assert len(suggest.TOOLS) == 1
    tool_obj = suggest.TOOLS[0]
    assert tool_obj.name == "copilotkitSuggest"

    schema = tool_obj.args_schema.model_json_schema()
    suggestions_prop = schema["properties"]["suggestions"]
    assert suggestions_prop["type"] == "array"
    assert suggestions_prop["minItems"] == 2
    assert suggestions_prop["maxItems"] == 3

    item_ref = suggestions_prop["items"]["$ref"].split("/")[-1]
    item_schema = schema["$defs"][item_ref]
    assert set(item_schema["required"]) == {"title", "message"}
    assert item_schema["properties"]["title"]["type"] == "string"
    assert item_schema["properties"]["message"]["type"] == "string"

    # Bounds enforced by Pydantic model
    with pytest.raises(ValidationError):
        suggest.CopilotKitSuggestArgs(
            suggestions=[{"title": "Only one", "message": "Do one thing"}]
        )
    with pytest.raises(ValidationError):
        suggest.CopilotKitSuggestArgs(
            suggestions=[
                {"title": f"Item {i}", "message": f"Run step {i}"} for i in range(4)
            ]
        )
    parsed = suggest.CopilotKitSuggestArgs(
        suggestions=[
            {"title": "Run clustering", "message": "Cluster the QC-filtered object"},
            {"title": "Plot UMAP", "message": "Plot UMAP colored by sample"},
        ]
    )
    assert len(parsed.suggestions) == 2


def test_system_prompt_names_tool_and_constraints():
    assert "copilotkitSuggest" in suggest.SYSTEM_PROMPT
    assert "2 to 3" in suggest.SYSTEM_PROMPT or "2-3" in suggest.SYSTEM_PROMPT


def test_graph_registered_and_accepts_messages_and_context():
    assert suggest.graph is not None
    input_props = suggest.graph.get_input_jsonschema()["properties"]
    assert "messages" in input_props
    assert "context" in input_props

    langgraph_cfg = json.loads((AGENT_ROOT / "langgraph.json").read_text())
    assert langgraph_cfg["graphs"]["suggest_agent"] == "./src/subagents/suggest.py:graph"
