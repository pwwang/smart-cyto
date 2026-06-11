from __future__ import annotations

"""MCP tools for the discover_dataset_agent"""

"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.
"""

from typing import Optional
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from src.config import MCP_WORKDIR
from src.mcp_server.formats import detect_format
from src.mcp_server.utils import write_samples_table, build_samples_table_preview

PREVIEW_ROWS = 10
mcp = FastMCP(
    "SmartCyto Tools for the discover_dataset_agent",
    mount_path="/discover_dataset",
)


def _discover_in_dir(directory: str) -> list[dict]:
    """Scan a directory (and its immediate subdirectories) for scRNA-seq data.

    Returns a list of {sample, format, path} dicts.
    """
    found = []
    seen_paths = set()

    def _check(path: str):
        result = detect_format(path)
        if result is not None:
            reader, fmt_name = result
            sample = reader.extract_sample_name(path)
            found.append(
                {"Sample": sample, "RNAData": path, "Format": fmt_name}
            )
            seen_paths.add(path)
        else:
            for child in sorted(Path(path).iterdir()):
                if not Path(child).is_dir():
                    continue

                if str(child) in seen_paths:
                    continue

                try:
                    _check(str(child))
                except PermissionError:
                    continue

    root = Path(directory)
    if not root.is_dir():
        return found

    # Check the directory itself
    _check(str(root))

    return found


@mcp.tool()
def discover_dataset(session_id: str, directory: Optional[str] = None) -> dict:
    """Scan a directory for scRNA-seq datasets and build a sample table.

    Walks the given directory and its immediate subdirectories to detect
    supported scRNA-seq data formats. Writes a sample metadata TSV to the
    working directory.

    Args:
        session_id: Session identifier for isolating data.
        directory: Path to the directory to scan. If None, environment variable
            `SC_MCP_WORKING_DIRECTORY` will be used.

    Returns:
        Dict with preview rows, full sample list, table path, and format counts.
    """
    import pandas as pd

    directory = directory or MCP_WORKDIR
    try:
        found = _discover_in_dir(directory)
    except Exception as e:
        return {"error": f"Error scanning directory: {e}"}

    if not found:
        return {
            "workdir": directory,
            "preview": [],
            "samples": [],
            "sample_table_path": None,
            "format_counts": {},
            "message": f"No supported scRNA-seq data found in {directory}",
        }

    df = pd.DataFrame(found)
    table_path = str(write_samples_table(df, session_id))

    format_counts = df["Format"].value_counts().to_dict()

    return {
        "workdir": directory,
        "preview": build_samples_table_preview(df),
        "samples": df["Sample"].tolist(),
        "sample_table_path": table_path,
        "format_counts": format_counts,
        "message": f"Found {len(found)} dataset(s) in {directory}",
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
