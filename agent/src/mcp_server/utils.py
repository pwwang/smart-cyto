from __future__ import annotations
"""Shared utilities: gzip handling, session directory management."""

from typing import TYPE_CHECKING
from pathlib import Path
from src.config import MCP_WORKDIR
if TYPE_CHECKING:
    import pandas as pd

PREVIEW_ROWS = 10


def workdir(session_id: str) -> Path:
    """Return and ensure the session working directory exists."""
    d = Path(MCP_WORKDIR) / ".smart-cyto" / session_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def samples_table_path(session_id: str) -> Path:
    """Return the path to the samples.tsv for a given session."""
    return workdir(session_id) / "samples.tsv"


def write_samples_table(df: pd.DataFrame, session_id: str) -> Path:
    """Write the sample table to the session directory."""
    path = samples_table_path(session_id)
    df.to_csv(path, sep="\t", index=False)
    return path


def build_samples_table_preview(df: pd.DataFrame) -> list[dict]:
    """Return first N rows as list of dicts for display."""
    return df.head(PREVIEW_ROWS).to_dict(orient="records")
