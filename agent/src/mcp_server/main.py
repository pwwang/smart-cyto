from __future__ import annotations

"""MCP tools for the main agent"""

"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.
"""
from datetime import datetime, timezone

from mcp.server.fastmcp import FastMCP
from src.mcp_server.utils import (
    samples_table_path, write_samples_table, build_samples_table_preview
)

mcp = FastMCP("SmartCyto Tools for the main agent", mount_path="/main")


@mcp.tool()
def get_current_time() -> str:
    """Return the current UTC time in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


@mcp.tool()
async def edit_sampletable(
    clinical_file: str | None = None,
    group_assignments: dict[str, str] | None = None,
    session_id: str = "",
) -> dict:
    """Add clinical/meta information/columns to a session's sample table.

    Two modes:
    - File mode: provide a path to a TSV/CSV with a 'Sample' column to merge.
    - Group mode: provide a dict mapping sample names to group labels.

    At least one of clinical_file or group_assignments must be provided.

    Args:
        clinical_file: Path to a TSV/CSV file with clinical data.
        group_assignments: Dict of {sample_name: group_label}.

    Returns:
        Dict with updated preview, column names, and group counts.
    """
    import pandas as pd

    if not session_id:
        return {"error": "session_id is required but was not provided."}

    if clinical_file is None and group_assignments is None:
        return {
            "error": "Either clinical_file or group_assignments must be provided."
        }

    table_path = await samples_table_path(session_id)
    if not table_path.exists():
        return {
            "error": f"No sample table found for session '{session_id}'. "
            f"Run `discover_dataset_agent` to discover the dataset first."
        }

    try:
        df = pd.read_csv(table_path, sep="\t")
    except Exception as e:
        return {"error": f"Error reading sample table: {e}"}

    if clinical_file:
        try:
            if clinical_file.endswith(".csv"):
                clinical = pd.read_csv(clinical_file)
            else:
                clinical = pd.read_csv(clinical_file, sep="\t")

            if "Sample" not in clinical.columns:
                return {
                    "error": "Clinical file must have a 'Sample' column."
                }

            df = df.merge(clinical, on="Sample", how="left")
        except Exception as e:
            return {"error": f"Error reading clinical file: {e}"}

    if group_assignments:
        df["Group"] = df["Sample"].map(group_assignments)
        # Count unmatched samples
        unmatched = [
            s
            for s in group_assignments
            if s not in set(df["Sample"])
        ]
        if unmatched:
            return {
                "error": f"Some samples in group_assignments not found "
                f"in sample table: {unmatched}"
            }

    await write_samples_table(df, session_id)

    group_counts = None
    if "Group" in df.columns:
        group_counts = df["Group"].value_counts().to_dict()

    return {
        "preview": build_samples_table_preview(df),
        "columns": df.columns.tolist(),
        "group_counts": group_counts,
        "message": "Clinical info added successfully.",
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
