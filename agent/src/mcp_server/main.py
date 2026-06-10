from __future__ import annotations

"""MCP tools for the main agent"""

"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.
"""

from typing import TYPE_CHECKING
from pathlib import Path
from datetime import datetime, timezone

from mcp.server.fastmcp import FastMCP
from src.mcp_server.formats import detect_format

if TYPE_CHECKING:
    import pandas as pd

PREVIEW_ROWS = 10
mcp = FastMCP("SmartCyto Tools for the main agent", mount_path="/main")


@mcp.tool()
def get_current_time() -> str:
    """Return the current UTC time in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


@mcp.tool()
def calculate(expression: str) -> str:
    """Evaluate a simple mathematical expression.

    Supports +, -, *, /, **, and parentheses. Returns the result as a string.

    Args:
        expression: A mathematical expression string, e.g. "(3 + 5) * 2"
    """
    allowed = set("0123456789+-*/(). e")
    sanitized = expression.strip()
    if not sanitized:
        return "Error: empty expression"
    if any(c not in allowed for c in sanitized):
        return (
            "Error: expression contains disallowed characters. "
            "Only digits, +, -, *, /, **, (), spaces, and '.' are allowed."
        )
    try:
        result = eval(sanitized, {"__builtins__": {}})
        return str(result)
    except Exception as e:
        return f"Error evaluating expression: {e}"


def _discover_in_dir(directory: str) -> list[dict]:
    """Scan a directory (and its immediate subdirectories) for scRNA-seq data.

    Returns a list of {sample, format, path} dicts.
    """
    found = []
    seen_paths = set()

    def _check(path: str):
        result = detect_format(path)
        if result is None:
            return
        reader, fmt_name = result
        sample = reader.extract_sample_name(path)
        found.append(
            {"Sample": sample, "RNAData": path, "Format": fmt_name}
        )
        seen_paths.add(path)

    root = Path(directory)
    if not root.is_dir():
        return found

    # Check the directory itself
    _check(str(root))

    # Check immediate subdirectories and loose files
    try:
        for child in sorted(root.iterdir()):
            if str(child) in seen_paths:
                continue
            _check(str(child))
    except PermissionError:
        pass

    return found


def _build_preview(df: pd.DataFrame) -> list[dict]:
    """Return first N rows as list of dicts for display."""
    return df.head(PREVIEW_ROWS).to_dict(orient="records")


def _write_samples_table(df: pd.DataFrame, session_id: str) -> Path:
    """Write the sample table to the session directory."""
    path = samples_table_path(session_id)
    df.to_csv(path, sep="\t", index=False)
    return path


@mcp.tool()
def discover_dataset(directory: str, session_id: str) -> dict:
    """Scan a directory for scRNA-seq datasets and build a sample table.

    Walks the given directory and its immediate subdirectories to detect
    supported scRNA-seq data formats. Writes a sample metadata TSV to the
    session working directory.

    Args:
        directory: Path to the directory to scan.
        session_id: Session identifier for isolating data.

    Returns:
        Dict with preview rows, full sample list, table path, and format counts.
    """
    import pandas as pd
    try:
        found = _discover_in_dir(directory)
    except Exception as e:
        return {"error": f"Error scanning directory: {e}"}

    if not found:
        return {
            "preview": [],
            "samples": [],
            "sample_table_path": None,
            "format_counts": {},
            "message": f"No supported scRNA-seq data found in {directory}",
        }

    df = pd.DataFrame(found)
    table_path = str(_write_samples_table(df, session_id))

    format_counts = df["Format"].value_counts().to_dict()

    return {
        "preview": _build_preview(df),
        "samples": df["Sample"].tolist(),
        "sample_table_path": table_path,
        "format_counts": format_counts,
        "message": f"Found {len(found)} dataset(s) in {directory}",
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
