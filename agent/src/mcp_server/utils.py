"""Shared utilities: gzip handling, session directory management."""

import os
from pathlib import Path
from src.config import MCP_WORKDIR


def workdir(session_id: str) -> Path:
    """Return and ensure the session working directory exists."""
    d = Path(MCP_WORKDIR) / ".smart-cyto" / session_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def samples_table_path(session_id: str) -> Path:
    """Return the path to the samples.tsv for a given session."""
    return workdir(session_id) / "samples.tsv"
