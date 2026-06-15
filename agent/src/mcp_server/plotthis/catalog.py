"""
Catalog of plotthis R package visualization functions — runtime logic.

Reads all static metadata from ``annotations.toml`` (hand-maintained
function descriptions, tags, parameter glossary, plus auto-generated
parameter lists).  Provides search and LLM-friendly formatting.

**Architecture**

- ``annotations.toml`` — single source of truth: function entries (name,
  category, description, tags, params), parameter glossary, and
  classification sets.
- ``scripts/refresh_plotthis_catalog.py`` — refreshes the ``params``
  fields from the installed R package while preserving annotations.
- This module — reads the TOML at import time and exposes
  ``search_catalog`` / ``lookup_result_to_markdown`` / ``get_function_spec``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import toml

# ---------------------------------------------------------------------------
# Load from TOML
# ---------------------------------------------------------------------------

_ANNOTATIONS_PATH = Path(__file__).with_name("annotations.toml")

try:
    _data = toml.loads(_ANNOTATIONS_PATH.read_text())
except (FileNotFoundError, toml.TomlDecodeError):
    _data = {}

PARAM_GLOSSARY: dict[str, str] = _data.get("param_glossary", {})
DATA_MAPPING_PARAMS: frozenset[str] = frozenset(_data.get("data_mapping_params", []))
COMMON_DISPLAY_PARAMS: frozenset[str] = frozenset(_data.get("common_display_params", []))

# Build flat catalog: name → {name, category, description, tags, params}
_CATALOG_BY_NAME: dict[str, dict[str, Any]] = {}
for _f in _data.get("functions", []):
    _CATALOG_BY_NAME[_f["name"]] = _f


def get_function_spec(name: str) -> dict[str, Any] | None:
    """Look up a function by exact name (case-sensitive)."""
    return _CATALOG_BY_NAME.get(name)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _describe_param(name: str) -> str:
    """Get a parameter description from the glossary, or a heuristic one."""
    if name in PARAM_GLOSSARY:
        return PARAM_GLOSSARY[name]
    if name.endswith("_color"):
        return f"Color for {name.replace('_color', '').replace('_', ' ')}"
    if name.endswith("_alpha"):
        return f"Transparency for {name.replace('_alpha', '').replace('_', ' ')}"
    if name.endswith("_size"):
        return f"Size for {name.replace('_size', '').replace('_', ' ')}"
    if name.endswith("_width"):
        return f"Width for {name.replace('_width', '').replace('_', ' ')}"
    if name.endswith("_name"):
        return f"Display name/label for {name.replace('_name', '').replace('_', ' ')}"
    if name.endswith("_sep"):
        return f"Separator character for {name.replace('_sep', '').replace('_', ' ')}"
    return ""


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def search_catalog(query: str, top_n: int = 5) -> list[dict[str, Any]]:
    """Search the plotthis catalog by natural-language query.

    Matches against function name (with CamelCase splitting), tags,
    description, and category.  Returns top-N results ranked by relevance.
    """
    query_lower = query.lower()
    query_words = set(re.findall(r"[a-z0-9_]+", query_lower))

    scored: list[tuple[float, dict[str, Any]]] = []

    for func in _CATALOG_BY_NAME.values():
        score = 0.0
        name_lower = func["name"].lower()
        name_parts = set(re.findall(r"[a-z0-9_]+", name_lower))
        name_camel = set(
            w.lower()
            for w in re.findall(r"[A-Z]?[a-z0-9]+", func["name"])
            if len(w) >= 2
        )

        for word in query_words:
            if word in name_camel:
                score += 12
            elif word in name_parts:
                score += 8
            elif any(word in nw or nw in word for nw in name_parts if len(word) >= 3):
                score += 3

        for tag in func.get("tags", []):
            tag_lower = tag.lower()
            if any(word == tag_lower for word in query_words):
                score += 8
            elif any(tag_lower in word for word in query_words if len(word) >= 3):
                score += 4
            elif tag_lower in query_lower:
                score += 3
            elif any(word in tag_lower for word in query_words if len(word) >= 3):
                score += 2

        desc_lower = func["description"].lower()
        for word in query_words:
            if len(word) >= 4 and word in desc_lower:
                score += 0.5

        cat_lower = func.get("category", "").lower()
        for word in query_words:
            if len(word) >= 4 and word in cat_lower:
                score += 1.0

        if score > 0:
            scored.append((score, func))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [{**func, "_score": score} for score, func in scored[:top_n]]


# ---------------------------------------------------------------------------
# Formatting for LLM consumption
# ---------------------------------------------------------------------------


def lookup_result_to_markdown(results: list[dict[str, Any]]) -> str:
    """Format search results as markdown with parameter descriptions."""
    if not results:
        return (
            "No matching plotthis functions found. "
            "Try a different description (e.g., 'bar chart', 'scatter plot', "
            "'violin plot for group comparison', 'heatmap for expression data')."
        )

    lines = ["## Matching Plot Functions\n"]
    for i, func in enumerate(results):
        lines.append(f"### {i + 1}. {func['name']}")
        lines.append(f"**Description**: {func['description']}")
        lines.append(f"**Category**: {func.get('category', 'Unknown')}")
        lines.append(f"**Tags**: {', '.join(func.get('tags', []))}")
        lines.append("")

        params = func.get("params", [])

        mapping = [p for p in params if p in DATA_MAPPING_PARAMS]
        if mapping:
            lines.append("**Data mapping parameters:**")
            for p in mapping:
                desc = _describe_param(p)
                lines.append(f"- `{p}` — {desc}" if desc else f"- `{p}`")
            lines.append("")

        other = [
            p for p in params
            if p not in DATA_MAPPING_PARAMS and p not in COMMON_DISPLAY_PARAMS
        ]
        if other:
            lines.append("**Function-specific parameters:**")
            for p in other[:20]:
                desc = _describe_param(p)
                lines.append(f"- `{p}` — {desc}" if desc else f"- `{p}`")
            if len(other) > 20:
                lines.append(f"  *... and {len(other) - 20} more*")
            lines.append("")

        common = [p for p in params if p in COMMON_DISPLAY_PARAMS]
        if common:
            lines.append(
                "**Common parameters** (available on most functions): "
                f"`{', '.join(sorted(common)[:15])}`"
            )
            if len(common) > 15:
                lines.append(f"  *... and {len(common) - 15} more*")
            lines.append("")

        lines.append("---")
        lines.append("")

    lines.append(
        "**To execute**: call `call_plot_function(function_name='...', "
        "params='{\"x\": \"column_name\", ...}', session_id='...')`.\n"
        "Build the `params` JSON from the parameter names listed above. "
        "Common display params (title, palette, theme, legend.position, etc.) "
        "are always available."
    )
    return "\n".join(lines)
