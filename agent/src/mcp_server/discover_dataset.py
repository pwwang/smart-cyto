"""MCP tools for the sampletable_agent's discovery step"""

from __future__ import annotations
import re
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from src.mcp_server import geo, http, identity
from src.improvements.instrument import recorded_tool
from src.config import MCP_WORKDIR
from src.mcp_server.formats import detect_format
from src.mcp_server.utils import (
    MERGE_SUFFIX, heal_suffixed_columns, merge_samples, sample_key,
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
identity.install(mcp)


def _is_foreign_user_path(path: Path, session_id: str = "") -> bool:
    """Return True if ``path`` resolves into another user's isolated tree.

    In STDIO mode the caller's identity is ``local`` while the session belongs
    to a real user; ``effective_user`` resolves that owner so scanning the
    session's own directory is allowed. Without a ``session_id`` (bare helper
    calls) the caller's identity is used.
    """
    try:
        resolved = path.resolve()
    except OSError:
        return True
    mcp_root = Path(MCP_WORKDIR).resolve()
    users_dir = mcp_root / "users"
    uid = (
        identity.effective_user(session_id)
        if session_id
        else identity.current_user()
    )
    if resolved == users_dir or resolved.is_relative_to(users_dir):
        if uid == "local":
            return True
        own_root = (users_dir / uid).resolve()
        return not resolved.is_relative_to(own_root)
    if uid != "local" and resolved.is_relative_to(mcp_root / ".smart-cyto"):
        return True
    return False


def _resolve_path(path: str | Path) -> tuple[str, list[str]]:
    """Resolve a caller-supplied path to the first candidate that exists.

    ``~`` is expanded and an absolute path is used as-is. A relative path is
    tried against ``MCP_WORKDIR/prepared-data`` (shared read-only data) when it
    exists, then ``MCP_WORKDIR``, then the repo root.

    Returns ``(path_to_scan, paths_tried)`` — ``paths_tried`` is non-empty
    only when no candidate existed, so the caller can name every path it
    looked in instead of echoing back a path that was never resolved.
    """
    candidate = Path(path).expanduser()
    if candidate.is_absolute():
        return str(candidate), []

    prepared_dir = Path(MCP_WORKDIR) / "prepared-data"
    if prepared_dir.is_dir():
        prepared_candidate = prepared_dir / candidate
        if prepared_candidate.exists():
            return str(prepared_candidate), []

    tried = [str(Path(MCP_WORKDIR) / candidate), str(REPO_ROOT / candidate)]
    for p in tried:
        if Path(p).exists():
            return p, []

    # Nothing exists: scan the first candidate (deterministic) and report both.
    return tried[0], tried


def _discover_in_dir(path: str, session_id: str = "") -> list[dict]:
    """Scan a path (and its immediate subdirectories) for scRNA-seq data.

    Returns a list of {sample, format, path} dicts.
    """
    found = []
    seen_paths = set()

    def _check(path: str):
        if _is_foreign_user_path(Path(path), session_id):
            return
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

                if str(child) in seen_paths or _is_foreign_user_path(
                    child, session_id
                ):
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


async def _merge_into_table(found: list[dict], session_id: str):
    """Merge ``found`` onto the existing sample table by ``Sample`` (read-only).

    Returns ``(df, preserved_columns, added_samples, dropped_samples)``. Raises
    on a failed read of the existing table — callers turn that into the same
    error response as before. The table itself is written by the caller.
    """
    import pandas as pd

    df = pd.DataFrame(found).drop_duplicates(subset="Sample")

    preserved_columns, added_samples, dropped_samples = [], [], []
    table = await samples_table_path(session_id)
    if table.exists():
        existing = pd.read_csv(table, sep="\t", dtype={"Sample": str})
        if "Sample" in existing.columns:
            # A table written by an older version may already carry
            # suffixed columns; collapse them before merging so the defect
            # cannot feed on itself.
            existing = heal_suffixed_columns(existing)
            before = {
                k for v in existing["Sample"].tolist()
                if (k := sample_key(v)) is not None
            }
            after = {
                k for v in df["Sample"].tolist()
                if (k := sample_key(v)) is not None
            }
            # A discovery scan defines the table's sample set: samples missing
            # from this scan are dropped, so `dropped_samples` matches what
            # `samples.tsv` actually holds and a re-discovery purges rows left
            # by a prior, unrelated scan. (Prepare keeps its union semantics.)
            df = merge_samples(df, existing, keep_missing=False)
            preserved_columns = [
                c for c in existing.columns if c not in ("RNAData", "Format")
            ]
            added_samples = sorted(after - before)
            dropped_samples = sorted(before - after)

    assert not any(MERGE_SUFFIX.match(str(c)) for c in df.columns), (
        f"sample table must not contain merge-suffix columns: {list(df.columns)}"
    )
    return df, preserved_columns, added_samples, dropped_samples


async def _discover_geo(accession: str, session_id: str) -> dict:
    """Discover a GEO series' samples and write them into ``samples.tsv``.

    Discovery only — nothing is downloaded. ``RNAData`` is the GEO source URL of
    each sample's matrix file, which ``prepare_dataset`` later fetches.
    """
    try:
        meta = geo.series_metadata(accession)
        suppl = geo.list_suppl_files(accession)
    except Exception as e:
        return {"error": f"Failed to query GEO series {accession}: {e}"}

    # Per-sample characteristics (GEO's ``group: Control``) live on each GSM,
    # not in the series summary. A failed lookup must not fail discovery, and
    # an absent ``group`` characteristic must leave the column out entirely.
    try:
        sample_meta = geo.series_sample_metadata(accession)
    except Exception:
        sample_meta = []
    by_gsm: dict[str, str] = {}
    by_title: dict[str, str] = {}
    for rec in sample_meta:
        group = next(
            (
                v
                for k, v in (rec.get("characteristics") or {}).items()
                if k.lower() == "group"
            ),
            None,
        )
        if group is None:
            continue
        if rec.get("gsm"):
            by_gsm[rec["gsm"]] = group
        if rec.get("title"):
            by_title[rec["title"]] = group
    has_group = bool(by_gsm or by_title)

    found = []
    for s in geo.group_samples([f["name"] for f in suppl], accession):
        h5 = [n for n in s["files"] if geo._is_h5(n)]
        matrix = [n for n in s["files"] if geo._mtx_role(n) == "matrix"]
        if h5:
            rna, fmt = geo.suppl_url(accession, h5[0]), "GEO 10x h5"
        elif matrix:
            rna, fmt = geo.suppl_url(accession, matrix[0]), "GEO mtx"
        else:
            continue
        row = {"Sample": s["sample"], "RNAData": rna, "Format": fmt}
        if has_group:
            gsm = next(
                (
                    m.group(1)
                    for n in s["files"]
                    if (m := re.match(r"(GSM\d+)", n.rsplit("/", 1)[-1]))
                ),
                None,
            )
            row["Group"] = by_gsm.get(gsm) or by_title.get(s["sample"], "")
        found.append(row)

    # No top-level matrices: GEO published the series as ONE archive
    # (``GSE350921_RAW.tar``) holding per-GSM files. Discovery must still name
    # the samples, so read the archive's member list — the tar is a directory
    # listing, not the data, so this stays a discovery step. The sample names
    # and the archive URL go into the table; ``prepare_dataset`` fetches and
    # extracts.
    archive_note = ""
    if not found:
        tars = [f for f in suppl if geo._is_archive(f["name"])]
        for t in tars:
            url = geo.suppl_url(accession, t["name"])
            try:
                members = geo.remote_tar_members(url)
            except Exception as e:
                return {
                    "error": (
                        f"GEO series {accession} publishes only "
                        f"{t['name']} and its member list could not be read: {e}"
                    )
                }
            grouped = geo.group_archive_samples(members, accession)
            if not grouped:
                continue
            for s in grouped:
                is_h5 = any(geo._is_h5(n) for n in s["files"])
                row = {
                    "Sample": s["sample"],
                    "RNAData": url,
                    "Format": "GEO archive (10x h5)" if is_h5 else "GEO archive (mtx)",
                }
                if has_group:
                    row["Group"] = by_gsm.get(s.get("gsm")) or by_title.get(
                        s["sample"], ""
                    )
                found.append(row)
            archive_note = (
                f"; matrices are inside {t['name']} "
                f"({len(grouped)} sample(s)) — run prepare_dataset to fetch it"
            )
            break

    if not found:
        return {
            "workdir": accession,
            "preview": [],
            "samples": [],
            "sample_table_path": None,
            "format_counts": {},
            "preserved_columns": [],
            "added_samples": [],
            "dropped_samples": [],
            "accession": accession,
            "title": meta.get("title", ""),
            "message": f"No loadable matrix files found for GEO series {accession}",
        }

    try:
        df, preserved_columns, added_samples, dropped_samples = (
            await _merge_into_table(found, session_id)
        )
    except Exception as e:
        return {"error": f"Error reading existing sample table: {e}"}

    table_path = str(await write_samples_table(df, session_id))
    format_counts = df["Format"].value_counts().to_dict()

    message = (
        f"Discovered GEO series {accession} ({meta.get('title', '')}): "
        f"{len(found)} sample(s)"
    )
    if preserved_columns:
        message += (
            f"; preserved columns: {', '.join(preserved_columns)}"
            f"; added samples: {len(added_samples)}"
            f"; dropped samples: {len(dropped_samples)}"
        )

    return {
        "workdir": accession,
        "preview": build_samples_table_preview(df),
        "samples": df["Sample"].tolist(),
        "sample_table_path": table_path,
        "format_counts": format_counts,
        "preserved_columns": preserved_columns,
        "added_samples": added_samples,
        "dropped_samples": dropped_samples,
        "accession": accession,
        "title": meta.get("title", ""),
        "message": message,
    }


@mcp.tool()
@recorded_tool("discover_dataset")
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
            directory is scanned. A GEO series accession (e.g. ``GSE356151``)
            discovers that series' samples instead of scanning a path.

    Returns:
        Dict with the path, preview rows, full sample list, table path,
        and format counts. When a table already exists for the session the
        scan is merged onto it by ``Sample`` — metadata columns added since
        the last scan are preserved, samples absent from this scan are
        dropped (the scan defines the table's sample set), and
        ``preserved_columns``, ``added_samples`` and ``dropped_samples``
        report exactly what changed.
    """
    if not session_id:
        return {"error": "session_id is required but was not provided."}

    # In case LLM parses the wrong path. A JSON ``null`` arrives here as
    # ``None`` (which scans the default data dir, by design — see below); the
    # strings are the LLM spelling that sentinel out instead of omitting the
    # argument. Before this check, ``"null"`` skipped the default-dir branch
    # and resolved (and missed) ``<MCP_WORKDIR>/null``.
    if path in (".", "None", "null"):
        path = None

    if not path:
        prepared = Path(MCP_WORKDIR) / "prepared-data"
        path = str(prepared) if prepared.is_dir() else MCP_WORKDIR

    # A GEO accession is a discovery source, not a filesystem path.
    accession = geo.parse_accession(path)
    if accession is not None:
        return await _discover_geo(accession, session_id)

    # The MCP server subprocess runs with a different CWD (agent/ for STDIO
    # transport), so a caller's relative path must resolve against the data
    # directory — not against wherever the subprocess happens to live. The
    # repo root is the second candidate: "./workdir/<sample>" is a path the
    # LLM writes, and the repo root is what it is relative to.
    path, tried = _resolve_path(path)

    if _is_foreign_user_path(Path(path), session_id):
        return {"error": "Access denied: cannot scan another user's directory."}

    try:
        found = _discover_in_dir(path, session_id)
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

    # A re-scan must not discard metadata attached since the last one
    # (Group, clinical columns via edit_sampletable) — merge onto the
    # existing table by Sample: the scan's own columns (RNAData/Format)
    # win, everything else is preserved, new samples are appended.
    try:
        df, preserved_columns, added_samples, dropped_samples = (
            await _merge_into_table(found, session_id)
        )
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
