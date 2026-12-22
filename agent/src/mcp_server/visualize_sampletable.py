"""
Async subagent for visualizing sample table data using the plotthis R package.

Provides two tools:
- ``list_plot_functions`` — search the plotthis catalog
- ``call_plot_function`` — execute a plotthis function via the R daemon
"""
from __future__ import annotations

import json
from typing import Literal
from functools import lru_cache
from pathlib import Path
from mcp.server.fastmcp import FastMCP
from src.mcp_server import http

from src.mcp_server.utils import (
    _is_loadable_path, call_rfunction, is_remote_rna, samples_table_path,
)

FUNCTIONS_PATH = Path(__file__).parent / "plotthis" / "functions.json"


@lru_cache()
def _get_plotthis_functions() -> dict:
    """Get plotthis functions from FUNCTIONS_PATH"""
    with FUNCTIONS_PATH.open() as f:
        return json.load(f)


mcp = FastMCP(
    "SmartCyto Tools for sample-table plots",
    mount_path="/visualize_sampletable",
)


@mcp.tool()
async def read_sampletable(session_id: str = "", limit: int = 200) -> dict:
    """Read the session's sample table and return column metadata + rows.

    Call this FIRST before choosing plot parameters — it tells you exactly
    which columns exist, their data types, unique values and exact value
    counts for categorical columns, so you can pick valid column names for
    ``x``, ``y``, ``group_by``, ``fill_by``, etc. It also returns the rows
    themselves and a summary of ``RNAData`` path readiness, so you can report
    counts and verify paths without re-running discovery or shell commands.

    Args:
        session_id: Session ID provided in your task description.
        limit: Maximum number of rows to return (default 200).

    Returns:
        Dict with ``columns`` (list of {name, type, unique_values?,
        value_counts?, missing_count?} objects), ``preview`` (first 5 rows),
        ``row_count``, ``rows`` (up to ``limit`` rows), ``truncated`` (True
        when ``row_count`` exceeds ``limit``), and — when the table has an
        ``RNAData`` column — ``paths_summary`` with ``total``, ``local_existing``,
        ``loadable``, ``remote_urls`` and ``missing_local`` counts.
    """
    import pandas as pd

    if not session_id:
        return {"error": "`session_id` is required but was not provided."}

    table_path = await samples_table_path(session_id)
    if not table_path.exists():
        return {
            "error": (
                f"No sample table found for session '{session_id}'. "
                f"Run the sampletable_agent (discover_dataset) first."
            )
        }

    try:
        # Preserve numeric-looking and leading-zero Sample labels verbatim.
        df = pd.read_csv(table_path, sep="\t", dtype={"Sample": str})
    except Exception as e:
        return {"error": f"Error reading sample table: {e}"}

    def _safe(value):
        """JSON-safe scalar: NaN/NA -> None, numpy scalars -> Python scalars."""
        if value is None:
            return None
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        if hasattr(value, "item"):
            try:
                return value.item()
            except (ValueError, AttributeError):
                return value
        return value

    def _records(frame) -> list[dict]:
        return [
            {k: _safe(v) for k, v in row.items()}
            for row in frame.to_dict(orient="records")
        ]

    columns = []
    for col in df.columns:
        series = df[col]
        dtype = series.dtype
        if (
            pd.api.types.is_object_dtype(dtype)
            or pd.api.types.is_string_dtype(dtype)
            or isinstance(dtype, pd.CategoricalDtype)
        ):
            col_type = "categorical"
            col_info = {
                "name": col,
                "type": col_type,
                "unique_values": series.dropna().unique().tolist()[:20],
            }
            nunique = series.nunique(dropna=True)
            if col != "RNAData" and nunique <= 50:
                present = series.dropna()
                present = present[present.astype(str).str.strip() != ""]
                counts = present.value_counts()
                col_info["value_counts"] = {
                    str(k): int(v)
                    for k, v in sorted(
                        counts.items(),
                        key=lambda kv: (-int(kv[1]), str(kv[0])),
                    )
                }
                missing = int(series.isna().sum()) + int(
                    (series.notna() & (series.astype(str).str.strip() == "")).sum()
                )
                if missing:
                    col_info["missing_count"] = missing
        elif "int" in str(dtype) or "float" in str(dtype):
            col_type = "numeric"
            col_info = {"name": col, "type": col_type}
        else:
            col_type = str(dtype)
            col_info = {"name": col, "type": col_type}
        columns.append(col_info)

    limit = max(0, int(limit))
    result: dict = {
        "columns": columns,
        "preview": _records(df.head(5)),
        "row_count": len(df),
        "rows": _records(df.head(limit)),
        "truncated": len(df) > limit,
    }

    if "RNAData" in df.columns:
        remote_urls = local_existing = missing_local = 0
        for value in df["RNAData"].tolist():
            if is_remote_rna(value):
                remote_urls += 1
                continue
            if value is None or (isinstance(value, float) and value != value):
                continue
            text = str(value).strip()
            if not text or text.lower() == "nan":
                continue
            if Path(text).exists():
                local_existing += 1
            else:
                missing_local += 1
        result["paths_summary"] = {
            "total": len(df),
            "local_existing": local_existing,
            "loadable": sum(
                1 for v in df["RNAData"].tolist() if _is_loadable_path(v)
            ),
            "remote_urls": remote_urls,
            "missing_local": missing_local,
        }

    return result


@mcp.tool()
def list_plot_functions() -> str:
    """List plotting functions and their descriptions from the plotthis package
    so that the agent can choose the best one for the request.

    Returns:
        A list of plotting functions with their names followed by the descriptions
    """
    out = []
    for key, val in _get_plotthis_functions().items():
        out.append(f"- {key}: {val}")
    return "\n".join(out)


@mcp.tool()
def validate_selected_plot_function(func: str) -> bool:
    """Validate whether the given function is a valid plotthis plotting function.

    Args:
        func: The name of the selected function

    Returns:
        True if valid otherwise False
    """
    return func in _get_plotthis_functions()


@mcp.tool()
def get_plot_function_args(func: str) -> str:
    """List the parameters and their descriptions of the given plotthis function

    Args:
        func: the name of the selected function

    Returns:
        A list of arguments with their names followed by the descriptions
    """
    func_file = Path(__file__).parent / "plotthis" / f"{func}.md"
    if not func_file.exists():
        return (
            f"No documentation found for '{func}'. "
            f"Call `list_plot_functions` to see available functions."
        )
    return (
        f"{func_file.read_text()}\nFootnotes:\n\n"
        "     Arguments that are not plain JSON values — R ranges/expressions \n\n"
        "     such as `1:30`, or references to in-memory objects — must be \n\n"
        "     passed as strings with the `r:` prefix, e.g. \"dims\": \"r:1:30\". \n\n"
        "     A bare \"1:30\" is passed verbatim as a string and fails inside R. \n\n"
        "     You can also pass an argument `devpars` to define the \n\n"
        "     device parameters for saving the plot. \n\n"
        "     It is a dict (R list) with 3 keys: res, width and \n\n"
        "     height, for the resolution, width and height, respectively. \n\n"
        "     The resolution defaults to 70. The default width and height will \n\n"
        "     be obtained from attr(p, 'width') and attr(p, 'height'). If not \n\n"
        "     available, 10 and 7 will be used, respectively.\n"
    )


@mcp.resource("plots://{path}")
async def get_plot(path: str) -> bytes:
    return Path(path).read_bytes()


@mcp.tool()
async def call_plot_function(
    function_name: str = "",
    params: str = "{}",
    session_id: str = "",
) -> dict[Literal["status"] | Literal["content"], str]:
    """Execute a plotthis R visualization function on the sample table.

    Args:
        function_name: Exact name of the plotthis function
            (e.g. "BarPlot", "ScatterPlot", "ViolinPlot").
            Must match what ``list_plot_functions`` returns.
        params: JSON string of ALL keyword arguments for the function.
            The ``data`` argument is handled automatically.
            Example: ``{"x": "Group", "y": "nCount_RNA", "palette": "Paired"}``
        session_id: Session ID provided in your task description.
            Required to locate the sample table.

    Returns:
        A dict with two keys: status and content.
        `status` could be either "error" or "success".
        If `status` is "error", the `content` is the error message.
        If `status` is "success", the `content` is a ``/resource/`` URL
        to the plot image (served by the agent server).
    """
    if not function_name:
        return {
            "status": "error",
            "content": "Call `list_plot_functions` first to find the right function.",
        }

    if not session_id:
        return {
            "status": "error",
            "content": (
                "`session_id` is required. It was provided in your task description."
            ),
        }

    # Parse params JSON
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": (
                f"Error: `params` must be valid JSON. {e}\n"
                f"Received: {params[:200]}"
            ),
        }

    if not isinstance(r_args, dict):
        return {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }

    # Locate the sample table
    table_path = await samples_table_path(session_id)
    if not table_path.exists():
        return {
            "status": "error",
            "content": (
                f"Error: No sample table found for session '{session_id}'. "
                f"Expected at: {table_path}\n"
                f"Run the sampletable_agent (discover_dataset) first."
            ),
        }

    # Build R setup: load plotthis and the sample table
    setup = (
        f"library(plotthis)\n"
        f"data <- read.csv('{table_path}', sep='\\t', check.names=FALSE)\n"
    )

    # Inject the data argument (always "r:data" to reference the in-memory data frame)
    r_args["data"] = "r:data"

    # Build a short tag for the SQLite DB
    tag = "viz_sampletable"

    try:
        result = await call_rfunction(
            rfunction=function_name,
            args=r_args,
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                f"Error: R function '{function_name}' timed out (5 minute limit). "
                f"Try a simpler plot or check that plotthis is installed."
            ),
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"Error executing '{function_name}': {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": (
                f"Unexpected error executing '{function_name}': {type(e).__name__}: {e}"
            ),
        }

    # Plot results come back as plot:// paths — convert to /resource/ URLs.
    # Non-plot results (e.g. serializable tables) pass through unchanged.
    if isinstance(result, str) and result.startswith("plot://"):
        return {
            "status": "success",
            "content": "/resource/" + result.removeprefix("plot://").lstrip("/"),
        }

    return {
        "status": "success",
        "content": result,
    }


if __name__ == "__main__":
    http.run(mcp)
