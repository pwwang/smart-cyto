"""Contract tests for the Phase B evidence lanes and insights_agent boundary."""

from __future__ import annotations

import ast
from pathlib import Path

from src.subagents import insights

AGENT_ROOT = Path(__file__).resolve().parents[3]
PROMPTS = AGENT_ROOT / "src" / "prompts"

INSIGHTS_ONLY = {
    "build_report",
    "get_insight_context",
    "search_literature",
    "write_literature_synthesis",
}


def test_insights_tools_are_exactly_the_five():
    assert set(insights._INSIGHTS_TOOLS) == INSIGHTS_ONLY | {
        "get_seurat_object_status"
    }
    assert len(insights._INSIGHTS_TOOLS) == 5


def test_insights_prompt_contract():
    text = (PROMPTS / "insights_sys.md").read_text()
    for needle in (
        "NEEDS_LITERATURE_CONTEXT",
        "ANALYSIS_PROPOSALS_JSON",
        "Dataset-derived results",
        "External evidence",
    ):
        assert needle in text


def test_main_prompt_relays_contract():
    text = (PROMPTS / "main_sys.md").read_text()
    for needle in (
        "NEEDS_LITERATURE_CONTEXT",
        "ANALYSIS_PROPOSALS_JSON",
        "ask_user_question",
    ):
        assert needle in text


def test_main_prompt_never_silently_substitutes_a_parameter():
    text = (PROMPTS / "main_sys.md").read_text()
    assert "Never silently substitute a different value" in text


def _main_tool_exclusions() -> set[str]:
    """The string names filtered out of the main agent's MCP tool list."""
    tree = ast.parse((AGENT_ROOT / "main.py").read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name != "create_deep_agent":
            continue
        for keyword in node.keywords:
            if keyword.arg != "tools":
                continue
            for child in ast.walk(keyword.value):
                if isinstance(child, ast.ListComp):
                    return {
                        constant.value
                        for generator in child.generators
                        for condition in generator.ifs
                        for constant in ast.walk(condition)
                        if isinstance(constant, ast.Constant)
                        and isinstance(constant.value, str)
                    }
    raise AssertionError("create_deep_agent(tools=...) filter not found in main.py")


def test_main_tool_filter_excludes_insights_tools():
    assert INSIGHTS_ONLY <= _main_tool_exclusions()
