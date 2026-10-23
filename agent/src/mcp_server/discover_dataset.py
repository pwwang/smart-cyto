"""MCP tools for the sampletable_agent's discovery step"""

from __future__ import annotations
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from src.mcp_server import http
from src.config import MCP_WORKDIR
from src.mcp_server.formats import detect_format
from src.mcp_server.utils import (
    samples_table_path, write_samples_table, build_samples_table_preview,
)

PREVIEW_ROWS = 10

# The directory containing `workdir/` — what an LLM means when it writes a
# path like "./workdir/prepared-data". Derived from this file's location, so
# it never depends on the process CWD.
REPO_ROOT = Path(__file__).resolve().parents[3]

mcp = FastMCP(
    "SmartCyto Tools for dataset discovery",
    mount_path="/discover_dataset",
)


def _resolve_path(path: str | Path) -> tuple[str, list[str]]:
    """Resolve a caller-supplied path to the first candidate that exists.

    ``~`` is expanded and an absolute path is used as-is. A relative path is
    tried against the data directory (``SC_MCP_WORKING_DIRECTORY``) first and
    the repo root second, because the MCP server subprocess runs with a
    different CWD than the caller and the LLM writes either form. Both
    candidates come from configured/file locations, never from the CWD.

    Returns ``(path_to_scan, paths_tried)`` — ``paths_tried`` is non-empty
    only when no candidate existed, so the caller can name every path it
    looked in instead of echoing back a path that was never resolved.
    """
    candidate = Path(path).expanduser()
    if candidate.is_absolute():
        return str(candidate), []

    tried = [str(Path(MCP_WORKDIR) / candidate), str(REPO_ROOT / candidate)]
    for p in tried:
        if Path(p).exists():
            return p, []

    # Nothing exists: scan the first candidate (deterministic) and report both.
    return tried[0], tried


def _discover_in_dir(path: str) -> list[dict]:
    """Scan a path (and its immediate subdirectories) for scRNA-seq data.

    Returns a list of {sample, format, path} dicts.
    """
    found = []
    seen_paths = set()

    def _check(path: str):
        result = detect_format(path)
        if result is not None:
            reader, fmt_name = result
            sample = reader.extract_sample_name(path)  # type: ignore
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

    root = Path(path)
    if not root.is_dir():
        return found

    # Check the path itself
    _check(str(root))

    return found


@mcp.tool()
async def discover_dataset(path: str | None, session_id: str = "") -> dict:
    """Check or scan a path for scRNA-seq dataset and build a sample table.

    If path is a directory, walk the given directory and its subdirectories to detect
    supported scRNA-seq data formats. Writes a sample metadata TSV to the
    working directory. Otherwise check if path is a valid scRNA-seq dataset itself.

    Args:
        path: Path to check or scan. `~` is expanded and an absolute path is
            used as-is. A relative path is resolved against the data directory
            (`SC_MCP_WORKING_DIRECTORY`), then against the repository root (the
            directory containing `workdir/`); the first that exists is scanned,
            and when neither does the error names both. If None, the data
            directory is scanned.

    Returns:
        Dict with the path, preview rows, full sample list, table path,
        and format counts. When a table already exists for the session the
        scan is merged onto it by ``Sample`` — metadata columns added since
        the last scan are preserved, and ``preserved_columns``,
        ``added_samples`` and ``dropped_samples`` report exactly what
        changed.
    """
    import pandas as pd

    if not session_id:
        return {"error": "session_id is required but was not provided."}

    # In case LLM parses the wrong path
    if path in (".", "None"):
        path = None

    path = path or MCP_WORKDIR

    # The MCP server subprocess runs with a different CWD (agent/ for STDIO
    # transport), so a caller's relative path must resolve against the data
    # directory — not against wherever the subprocess happens to live. The
    # repo root is the second candidate: "./workdir/<sample>" is a path the
    # LLM writes, and the repo root is what it is relative to.
    path, tried = _resolve_path(path)

    try:
        found = _discover_in_dir(path)
    except Exception as e:
        return {"error": f"Error scanning path: {e}"}

    if not found:
        where = " or ".join(tried) if tried else path
        return {
            "workdir": path,
            "preview": [],
            "samples": [],
            "sample_table_path": None,
            "format_counts": {},
            "preserved_columns": [],
            "added_samples": [],
            "dropped_samples": [],
            "message": f"No supported scRNA-seq data found in {where}",
        }

    df = pd.DataFrame(found).drop_duplicates(subset="Sample")

    # A re-scan must not discard metadata attached since the last one
    # (Group, clinical columns via edit_sampletable) — merge onto the
    # existing table by Sample: the scan's own columns (RNAData/Format)
    # win, everything else is preserved, new samples are appended.
    preserved_columns, added_samples, dropped_samples = [], [], []
    table = await samples_table_path(session_id)
    if table.exists():
        try:
            existing = pd.read_csv(table, sep="\t")
            if "Sample" in existing.columns:
                before = set(existing["Sample"].astype(str))
                after = set(df["Sample"].astype(str))
                # combine_first yields the union of samples, with the new
                # scan taking precedence and existing columns preserved.
                df = (
                    df.set_index("Sample")
                    .combine_first(existing.set_index("Sample"))
                    .reset_index()
                )
                preserved_columns = [
                    c for c in existing.columns if c not in ("RNAData", "Format")
                ]
                added_samples = sorted(after - before)
                dropped_samples = sorted(before - after)
        except Exception as e:
            return {"error": f"Error reading existing sample table: {e}"}

    table_path = str(await write_samples_table(df, session_id))

    format_counts = df["Format"].value_counts().to_dict()

    message = f"Found {len(found)} dataset(s) in {path}"
    if preserved_columns:
        message += (
            f"; preserved columns: {', '.join(preserved_columns)}"
            f"; added samples: {len(added_samples)}"
            f"; dropped samples: {len(dropped_samples)}"
        )

    return {
        "workdir": path,
        "preview": build_samples_table_preview(df),
        "samples": df["Sample"].tolist(),
        "sample_table_path": table_path,
        "format_counts": format_counts,
        "preserved_columns": preserved_columns,
        "added_samples": added_samples,
        "dropped_samples": dropped_samples,
        "message": message,
    }


if __name__ == "__main__":
    http.run(mcp)
