"""MCP tool that makes a discovered dataset loadable by ``load_seurat``.

Two responsibilities, one tool: pass already-loadable data through unchanged,
and prepare a GEO series' suppl files into per-sample loadable directories,
rewriting ``RNAData`` in the session's ``samples.tsv``.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from src.mcp_server import geo, http, identity
from src.improvements.instrument import recorded_tool
from src.mcp_server.utils import (
    sample_key, samples_table_path, upsert_samples, workdir,
)

mcp = FastMCP(
    "SmartCyto Tools for dataset preparation",
    mount_path="/prepare_dataset",
)
identity.install(mcp)


def _loadable_child(child: Path) -> Path | None:
    """The path inside a sample subdirectory that is directly loadable, if any."""
    if geo.is_directly_loadable(str(child)):
        return child
    h5 = child / "filtered_feature_bc_matrix.h5"
    if geo.is_directly_loadable(str(h5)):
        return h5
    return None


def _is_prepared_layout(path: str | Path) -> bool:
    """A directory whose immediate subdirectories are each directly loadable."""
    p = Path(path)
    if not p.is_dir():
        return False
    try:
        children = [c for c in p.iterdir() if c.is_dir()]
    except OSError:
        return False
    return bool(children) and all(_loadable_child(c) is not None for c in children)


def _sample_names(dataset: str) -> list[str]:
    p = Path(dataset)
    if _is_prepared_layout(dataset):
        return sorted(c.name for c in p.iterdir() if c.is_dir())
    return [p.name]


def _format_for(path: Path) -> str:
    if geo._is_h5(path.name):
        return "10x h5"
    if path.name.endswith(".loom"):
        return "loom"
    return "mtx"


def _loadable_rows(dataset: str, existing_samples: list[str] | None) -> list[dict]:
    """Rows pointing every sample at the loadable data ``dataset`` actually holds."""
    p = Path(dataset)
    if _is_prepared_layout(dataset):
        rows: list[dict] = []
        for c in sorted(p.iterdir()):
            if not c.is_dir():
                continue
            target = _loadable_child(c)
            if target is None:
                continue
            rows.append(
                {"Sample": c.name, "RNAData": str(target), "Format": _format_for(target)}
            )
        return rows
    # A single loadable file/dir covers every sample in the table.
    samples = existing_samples or _sample_names(dataset)
    return [
        {"Sample": s, "RNAData": str(p), "Format": _format_for(p)}
        for s in samples
    ]


async def _pass_through(dataset: str, session_id: str) -> dict:
    """Return the path unchanged, repointing ``samples.tsv`` at what is on disk.

    Discovery can rewrite ``RNAData`` back to a GEO archive URL, so a
    pass-through that only built a response left the table that
    ``load_seurat`` reads pointing at the archive. Writing the resolved
    per-sample paths here keeps the "no data is refetched" contract while
    making the table consistent.
    """
    import pandas as pd

    table = await samples_table_path(session_id)
    existing_samples = None
    if table.exists():
        existing = pd.read_csv(table, sep="\t", dtype={"Sample": str})
        if "Sample" in existing.columns:
            existing_samples = [
                k for v in existing["Sample"].tolist()
                if (k := sample_key(v)) is not None
            ]

    rows = _loadable_rows(dataset, existing_samples)
    await upsert_samples(rows, session_id)
    samples = [r["Sample"] for r in rows]
    return {
        "status": "success",
        "prepared": False,
        "dataset_path": dataset,
        "samples": samples,
        "actions": [{"sample": s, "action": "passed_through"} for s in samples],
        "downloaded_bytes": 0,
        "repointed": len(samples),
        "note": "Already directly loadable; samples.tsv repointed to the loadable paths.",
    }


def _expected_loadable(dest: Path, files: list[dict]) -> str | None:
    """The path ``prepare_sample_dir`` would produce, or None if it can't prepare."""
    names = [f["name"] for f in files]
    if any(geo._is_h5(n) for n in names):
        return str(dest / "filtered_feature_bc_matrix.h5")
    roles = {geo._mtx_role(n) for n in names}
    if {"matrix", "barcodes", "features"} <= roles:
        return str(dest)
    return None


def _accession_from(rna: list[str]) -> str | None:
    # The accession is the digit-only ``GSE...`` token (a path segment, or the
    # whole string) — not the ``GSE356nnn`` FTP directory, which also starts
    # with "GSE" but ends in letters.
    accs = {
        m.group(1).upper()
        for r in rna
        for m in [re.search(r"(?:^|/)(GSE\d+)(?:/|$)", r, re.IGNORECASE)]
        if m
    }
    return accs.pop() if len(accs) == 1 else None


def _canonicalise_mtx(sample_dir: Path, sample: str) -> None:
    """Give extracted files the plain names ``Read10X`` expects.

    GEO names them ``GSM10124511_A1Cr_matrix.mtx.gz`` etc. The loader's symlink
    fallback would cope, but canonical names take the direct path.
    """
    wanted = {
        "matrix": "matrix.mtx.gz",
        "barcodes": "barcodes.tsv.gz",
        "features": "features.tsv.gz",
    }
    for f in sorted(sample_dir.iterdir()):
        role = geo._mtx_role(f.name)
        if not role or role not in wanted:
            continue
        target = sample_dir / wanted[role]
        if f.name == target.name:
            continue
        if f.name.endswith(".gz"):
            target = sample_dir / wanted[role]
        else:
            target = sample_dir / wanted[role].replace(".gz", "")
        if target.exists():
            continue
        f.rename(target)


async def _prepare_geo(accession: str, session_id: str, force: bool) -> dict:
    try:
        suppl = geo.list_suppl_files(accession)
    except Exception as e:
        return {"status": "error", "note": f"Failed to list GEO series {accession}: {e}"}

    samples = geo.group_samples([f["name"] for f in suppl], accession)
    archive_mode = False
    if not samples:
        # Archive-only series: the matrices live inside *_RAW.tar. Download it
        # once and read each sample out of it.
        tars = [f for f in suppl if geo._is_archive(f["name"])]
        if not tars:
            return {
                "status": "error",
                "note": f"No loadable matrix files found for GEO series {accession}",
            }
        archive_mode = True

    geo_root = (await workdir(session_id)) / "geo" / accession
    actions: list[dict] = []
    rows: list[dict] = []
    downloaded = 0

    if archive_mode:
        tar = tars[0]
        tar_path = geo_root / tar["name"]
        try:
            if force or not tar_path.exists():
                await asyncio.to_thread(
                    geo.download_to, tar_path, geo.suppl_url(accession, tar["name"])
                )
                downloaded += tar_path.stat().st_size
            members = await asyncio.to_thread(geo.list_tar_members, tar_path)
        except Exception as e:
            return {
                "status": "error",
                "note": f"Failed to fetch archive {tar['name']}: {e}",
            }

        grouped = geo.group_archive_samples(members, accession)
        if not grouped:
            return {
                "status": "error",
                "note": f"No per-sample matrices found inside {tar['name']}",
            }

        for s in grouped:
            sample_dir = geo_root / s["sample"]
            is_h5 = any(geo._is_h5(n) for n in s["files"])
            expected = (
                sample_dir / "filtered_feature_bc_matrix.h5" if is_h5 else sample_dir
            )
            fmt = "10x h5" if is_h5 else "mtx"
            if not force and geo.is_directly_loadable(str(expected)):
                actions.append(
                    {"sample": s["sample"], "action": "passed_through", "path": str(expected)}
                )
                rows.append(
                    {"Sample": s["sample"], "RNAData": str(expected), "Format": fmt}
                )
                continue

            try:
                written = await asyncio.to_thread(
                    geo.extract_tar_members, tar_path, sample_dir, s["files"]
                )
            except Exception as e:
                return {
                    "status": "error",
                    "note": f"Failed to extract sample '{s['sample']}': {e}",
                }
            if not written:
                return {
                    "status": "error",
                    "note": f"Sample '{s['sample']}' produced no files from the archive",
                }
            if is_h5:
                h5s = [p for p in written if geo._is_h5(p.name)]
                if not h5s:
                    return {
                        "status": "error",
                        "note": (
                            f"Sample '{s['sample']}' produced no .h5 files from "
                            f"the archive"
                        ),
                    }
                chosen = next(
                    (p for p in h5s if "filtered" in p.name), h5s[0]
                )
                if chosen != expected:
                    chosen.replace(expected)
            else:
                # Canonicalise the names the loader expects; the extracted files
                # keep their GSM prefix, which the loader's symlink fallback also
                # accepts, but canonical names avoid that fallback entirely.
                await asyncio.to_thread(_canonicalise_mtx, sample_dir, s["sample"])
            if not geo.is_directly_loadable(str(expected)):
                return {
                    "status": "error",
                    "note": (
                        f"Extracted sample '{s['sample']}' is not directly loadable: "
                        f"{expected}"
                    ),
                }
            actions.append(
                {"sample": s["sample"], "action": "prepared", "path": str(expected)}
            )
            rows.append({"Sample": s["sample"], "RNAData": str(expected), "Format": fmt})
    else:
        for s in samples:
            files = [
                {"name": n, "url": geo.suppl_url(accession, n)} for n in s["files"]
            ]
            bytes_for_sample = sum(
                int(f.get("bytes") or 0) for f in suppl if f["name"] in s["files"]
            )
            sample_dir = geo_root / s["sample"]

            expected = _expected_loadable(sample_dir, files)
            if not force and expected and geo.is_directly_loadable(expected):
                fmt = "10x h5" if expected.endswith(".h5") else "mtx"
                actions.append(
                    {"sample": s["sample"], "action": "prepared", "path": expected}
                )
                rows.append(
                    {"Sample": s["sample"], "RNAData": expected, "Format": fmt}
                )
                continue

            result = await asyncio.to_thread(geo.prepare_sample_dir, sample_dir, files)
            if "error" in result:
                return {
                    "status": "error",
                    "note": f"Failed to prepare sample '{s['sample']}': {result['error']}",
                }
            if not geo.is_directly_loadable(result["path"]):
                return {
                    "status": "error",
                    "note": (
                        f"Prepared sample '{s['sample']}' is not directly loadable: "
                        f"{result['path']}"
                    ),
                }
            downloaded += bytes_for_sample
            actions.append(
                {"sample": s["sample"], "action": "prepared", "path": result["path"]}
            )
            rows.append(
                {"Sample": s["sample"], "RNAData": result["path"], "Format": result["format"]}
            )

    # Rewrite RNAData/Format for the prepared samples, leaving other columns
    # untouched (merge-by-Sample, exactly like discovery).
    await upsert_samples(rows, session_id)

    return {
        "status": "success",
        "prepared": True,
        "dataset_path": str(geo_root),
        "samples": [r["Sample"] for r in rows],
        "actions": actions,
        "downloaded_bytes": downloaded,
        "note": f"Prepared {len(rows)} sample(s) from {accession}.",
    }


async def _reconcile_prepared(accession: str, session_id: str) -> list[dict]:
    """Repoint ``samples.tsv`` rows at prepared data already under ``geo/<ACC>/``.

    Network-free: it only looks at what is already on disk. Returns one row per
    sample whose prepared directory (or 10x h5) is loadable — empty when the
    series has not been prepared on disk yet.
    """
    import pandas as pd

    geo_root = (await workdir(session_id)) / "geo" / accession
    table = await samples_table_path(session_id)
    if not geo_root.is_dir() or not table.exists():
        return []
    existing = pd.read_csv(table, sep="\t", dtype={"Sample": str})
    if "Sample" not in existing.columns:
        return []

    rows: list[dict] = []
    for value in existing["Sample"].tolist():
        sample = sample_key(value)
        if sample is None:
            continue
        sample_dir = geo_root / sample
        h5 = sample_dir / "filtered_feature_bc_matrix.h5"
        if geo.is_directly_loadable(str(h5)):
            rows.append({"Sample": sample, "RNAData": str(h5), "Format": "10x h5"})
        elif geo.is_directly_loadable(str(sample_dir)):
            rows.append({"Sample": sample, "RNAData": str(sample_dir), "Format": "mtx"})
    return rows


async def _repointed_result(
    accession: str, rows: list[dict], session_id: str
) -> dict:
    geo_root = (await workdir(session_id)) / "geo" / accession
    return {
        "status": "success",
        "prepared": False,
        "dataset_path": str(geo_root),
        "samples": [r["Sample"] for r in rows],
        "actions": [
            {"sample": r["Sample"], "action": "repointed", "path": r["RNAData"]}
            for r in rows
        ],
        "downloaded_bytes": 0,
        "repointed": len(rows),
        "note": (
            f"Repointed {len(rows)} sample(s) to prepared data already on disk "
            f"under {geo_root}."
        ),
    }


@mcp.tool()
@recorded_tool("prepare_dataset")
async def prepare_dataset(
    path: str | None = None,
    session_id: str = "",
    force: bool = False,
) -> dict:
    """Prepare a discovered dataset into a shape ``load_seurat`` can load.

    Already-loadable paths (a ``.loom``/10x h5 file, an mtx/ParseBio/hive
    directory, or a directory whose subdirectories are each loadable — e.g.
    ``prepared-data``) are passed through unchanged. A GEO accession is prepared
    into ``<session>/geo/<accession>/<sample>/`` and ``RNAData`` in the session's
    ``samples.tsv`` is rewritten to the prepared paths.

    Args:
        path: The dataset to prepare — a filesystem path, a GEO accession
            (``GSE356151``), or a GEO suppl URL. When omitted, the session's
            ``samples.tsv`` ``RNAData`` values (the discovered state) are used.
        session_id: Session ID provided in your task description.
        force: Re-prepare even when a prepared directory already exists.

    Returns:
        Dict with ``status``, ``prepared`` (bool), ``dataset_path``, ``samples``,
        per-sample ``actions`` (``passed_through`` or ``prepared`` + ``path``),
        ``downloaded_bytes``, and ``note``.
    """
    if not session_id:
        return {"error": "session_id is required but was not provided."}

    if path is not None:
        if geo.is_directly_loadable(path) or _is_prepared_layout(path):
            return await _pass_through(path, session_id)
        accession = geo.parse_accession(path) or _accession_from([path])
        if accession:
            if not force:
                rows = await _reconcile_prepared(accession, session_id)
                if rows:
                    await upsert_samples(rows, session_id)
                    return await _repointed_result(accession, rows, session_id)
            return await _prepare_geo(accession, session_id, force)
        return {
            "status": "error",
            "note": (
                f"Cannot prepare '{path}': not directly loadable and not a GEO accession."
            ),
        }

    # No path: use the discovered state (samples.tsv RNAData).
    table = await samples_table_path(session_id)
    if not table.exists():
        return {
            "error": (
                f"No sample table found for session '{session_id}'. "
                f"Run discover_dataset first."
            )
        }

    import pandas as pd

    df = pd.read_csv(table, sep="\t", dtype={"Sample": str})
    if "RNAData" not in df.columns or df["RNAData"].dropna().empty:
        return {"error": "The sample table has no RNAData values to prepare."}

    rna = [str(x) for x in df["RNAData"].dropna().unique()]
    if all(geo.is_directly_loadable(r) or _is_prepared_layout(r) for r in rna):
        if len(rna) == 1:
            result = await _pass_through(rna[0], session_id)
        else:
            # Every row already points at its own loadable path; nothing to write.
            result = {
                "status": "success",
                "prepared": False,
                "dataset_path": str(table),
                "downloaded_bytes": 0,
                "note": "Already directly loadable; no changes made.",
            }
        result["samples"] = [
            k for v in df["Sample"].tolist()
            if (k := sample_key(v)) is not None
        ]
        result["actions"] = [
            {"sample": s, "action": "passed_through"} for s in result["samples"]
        ]
        return result

    accession = _accession_from(rna)
    if not accession:
        return {
            "status": "error",
            "note": "RNAData values are neither directly loadable nor GEO suppl URLs.",
        }
    if not force:
        rows = await _reconcile_prepared(accession, session_id)
        if rows:
            await upsert_samples(rows, session_id)
            return await _repointed_result(accession, rows, session_id)
    return await _prepare_geo(accession, session_id, force)


if __name__ == "__main__":
    http.run(mcp)
