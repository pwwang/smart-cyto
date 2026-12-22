"""
MCP server for the Seurat preparation, clustering and annotation subagents.

Provides five tools:
- ``get_seurat_prep_args`` — run_seurat_prep / run_seurat_clustering parameter
  documentation
- ``run_seurat_prep`` — object preparation (NormalizeData →
  FindVariableFeatures → ScaleData → RunPCA) on the session's Seurat object
- ``run_seurat_clustering`` — clustering (FindNeighbors → FindClusters, one
  pass per resolution → RunUMAP) on the prepared object
- ``get_cluster_markers`` — each cluster's positive markers, plus a
  ready-to-answer prompt for the calling agent's own LLM
- ``set_cell_types`` — write the agent's cluster → cell-type mapping into the
  object as a ``celltype`` metadata column

Preparation and clustering are separate tools because clustering is iterative
— a resolution sweep re-runs it on the already-PCAd object — while
normalize/scale/PCA are one-shot.

The tools live on their own server so the main agent physically cannot call
them directly — it must delegate to the async subagents that own them
(preprocessing_agent, clustering_agent, celltype_annotation, differential_agent). Both prep and
clustering run on the shared ``seurat_analysis`` R daemon and overwrite the
session's ``seurat_object.qs2`` when done, so every agent's R session reloads
the latest object on its next call.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import shutil
import stat
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from mcp.server.fastmcp import FastMCP
from src.mcp_server import http

from src.mcp_server import stage_summaries
from src.mcp_server.param_guard import check_or_reject
from src.improvements.instrument import recorded_tool
from src.mcp_server.utils import active_qs2_path, call_rfunction, workdir

# LLMCelltype's standing caveat, carried verbatim into the tool docs and the
# instructions returned to the agent — the annotation is a model proposal.
HALLUCINATION_NOTE = (
    "It is always recommended to check the results returned by the model in "
    "case of AI hallucination, before going to downstream analysis."
)

# Filler for the prompt's tissue slot when the caller did not provide one.
# Naming the gap beats inventing a tissue the model would then assume.
TISSUE_PLACEHOLDER = (
    "the tissue the user is working on (ask/assume from the task description)"
)

# The catalog's celltype column — what downstream plotting groups by.
CELLTYPE_COLUMN = "celltype"

# smartcyto_seurat_cluster()'s R default.
DEFAULT_RESOLUTIONS = [0.5]


def _as_floats(value) -> list[float] | None:
    """Normalize a resolutions value (scalar or JSON array) to floats.

    ``None`` when the value is not numeric, so the caller falls through to R
    rather than guessing.
    """
    if value is None:
        return None
    items = value if isinstance(value, (list, tuple)) else [value]
    try:
        return [float(item) for item in items]
    except (TypeError, ValueError):
        return None


def _recorded_resolutions(qs2_file: Path) -> list[float]:
    """Resolutions the persisted object was last clustered at, or ``[]``.

    Reads the stage sidecar next to the qs2 file; a missing/unreadable
    sidecar means "unknown", which must not block the run.
    """
    try:
        data = json.loads(qs2_file.with_suffix(".json").read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    return _as_floats(data.get("resolutions")) or []


def _format_resolutions(values) -> str:
    return ", ".join(f"{value:g}" for value in sorted(set(values)))


def build_celltype_prompt(tissue: str, clusters: list[dict]) -> str:
    """Build the cell-type annotation prompt from per-cluster marker sets.

    Follows LLMCelltype's convention (``R/llmcelltype.R``): one row per
    cluster, ``"<cluster>:<gene1,gene2,...>"``, and an explicit output
    contract, because without it models add preambles or wrap lines.
    """

    def genes_of(cluster: dict) -> list[str]:
        # The R side returns a bare string when a cluster has exactly one
        # marker (jsonlite auto_unbox) — normalize before joining.
        genes = cluster.get("genes") or []
        return [genes] if isinstance(genes, str) else list(genes)

    rows = "\n".join(
        f"{c['cluster']}:{','.join(genes_of(c))}" for c in clusters
    )
    tissue_label = tissue.strip() or TISSUE_PLACEHOLDER
    return (
        f"Identify cell types of {tissue_label} cells using the following "
        f"markers, one row per cell type:\n"
        f"{rows}\n"
        f"Reply with exactly {len(clusters)} lines, one line per row above and "
        f"in the same order. Mixtures of cell types are allowed. Plain names "
        f"only - no numbering, no bullets, no preamble, no explanations, no "
        f"blank lines, no code fences."
    )

mcp = FastMCP(
    "SmartCyto Tools for Seurat prep",
    mount_path="/seurat_prep",
)


@mcp.tool()
def get_seurat_prep_args() -> str:
    """Get the documentation for the Seurat prep and clustering arguments.

    Covers both stages this server documents: ``run_seurat_prep``
    (NormalizeData → FindVariableFeatures → ScaleData → RunPCA) and
    ``run_seurat_clustering`` (FindNeighbors → FindClusters → RunUMAP).

    Always call this BEFORE either tool to discover what parameters are
    available.

    Returns:
        Full documentation of all arguments accepted by
        ``smartcyto_seurat_prep()`` and ``smartcyto_seurat_cluster()``.
    """
    docs = []
    for name in ("SeuratPrep", "SeuratCluster"):
        docfile = Path(__file__).parent / "seurat" / f"{name}.md"
        if not docfile.exists():
            return f"Documentation for {name} not found."
        docs.append(docfile.read_text())
    return "\n\n".join(docs)


@mcp.tool()
@recorded_tool("run_seurat_prep")
async def run_seurat_prep(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Prepare the session's Seurat object for clustering.

    Runs the one-shot preparation workflow (NormalizeData →
    FindVariableFeatures → ScaleData → RunPCA) on the session's Seurat
    object, then overwrites ``seurat_object.qs2`` with the prepared object so
    every agent's R session reloads it automatically. The preparation stops at
    PCA — clustering itself is ``run_seurat_clustering``.

    **IMPORTANT:** Call ``get_seurat_prep_args`` FIRST to see the full list
    of available parameters. Requires a persisted Seurat object — delegate
    the ``preprocessing_agent`` (load_seurat) first if ``seurat_object.qs2``
    does not exist yet.

    Args:
        session_id: Session ID provided in your task description.
            Required to locate the session's working directory.
        params: JSON string of keyword arguments forwarded to
            ``smartcyto_seurat_prep()``. Use ``get_seurat_prep_args``
            to discover valid argument names and their meanings.
            Common example: ``{"npcs": 30}``

    Returns:
        Dict with status and content keys. ``content`` carries ``npcs`` and
        the object's ``reductions``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    # Parse params JSON
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": f"`params` must be valid JSON. {e}\nReceived: {params[:200]}",
        }

    if not isinstance(r_args, dict):
        return {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }

    # Check the keys against the function's own doc before the injections
    # below, which are the tool's own: a near-miss names the documented
    # spelling, and an argument that belongs to the clustering stage
    # (`resolutions`, `run_umap`) is reported rather than silently dropped.
    rejection, guard_warnings = check_or_reject("seurat", "SeuratPrep", r_args)
    if rejection:
        return rejection

    # The prep needs a persisted Seurat object to build on
    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return {
            "status": "error",
            "content": (
                f"No seurat_object.qs2 found for session '{session_id}'. "
                "Run the preprocessing_agent (load_seurat) first — prep builds "
                "on the QC'd, persisted Seurat object. If load_seurat "
                "already ran successfully, its qs2 save failed (check the "
                "loading task's note and `persisted` field) — re-run "
                "load_seurat to retry the save."
            ),
        }

    prep_r = Path(__file__).parent / "seurat" / "prep.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"

    # The persisted Seurat object is the primary input; qs2_file tells the
    # function where to write the prepared object.
    r_args["object"] = "r:seurat_obj"
    r_args["qs2_file"] = str(qs2_file)

    # Reload the persisted object before the prep (mtime-guarded). Same
    # seurat_analysis daemon as load_seurat / analysis.
    setup = (
        f"source('{prep_r}')\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    tag = "seurat_analysis"

    try:
        result = await call_rfunction(
            rfunction="smartcyto_seurat_prep",
            args=r_args,
            tag=tag,
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=1800,  # 30 min — normalize/scale/PCA on large data
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                "Seurat prep timed out (30 minute limit). "
                "The dataset may be too large or there may be an issue with the data."
            ),
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error running Seurat prep: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    await stage_summaries.record(session_id, "prep", result)
    response = {
        "status": "success",
        "content": result,
    }

    # Undocumented arguments went to R as-is and may have been ignored —
    # report which, without failing a run that did happen.
    if guard_warnings:
        response["warnings"] = guard_warnings

    return response


@mcp.tool()
@recorded_tool("run_seurat_clustering")
async def run_seurat_clustering(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Run unsupervised clustering on the session's prepared Seurat object.

    Runs FindNeighbors → FindClusters (one pass per resolution) → RunUMAP on
    the session's Seurat object, then overwrites ``seurat_object.qs2`` with
    the clustered object so every agent's R session reloads it automatically.
    The object carries the ``umap`` reduction afterwards, ready for plotting.

    The clustering is **re-runnable**: it uses the ``pca`` reduction the
    preparation already computed, so calling it again at new resolutions
    re-runs neither normalize/scale nor PCA.

    A request for only resolutions the persisted object was already clustered
    at is refused before any R work — it would reproduce the same partition.
    If the identical re-run is genuinely wanted, pass ``"force_rerun": true``
    in ``params``.

    **IMPORTANT:** Call ``get_seurat_prep_args`` FIRST to see the full list
    of available parameters. Requires a *prepared* persisted Seurat object —
    delegate the ``preprocessing_agent`` (load_seurat, then
    run_seurat_prep) first if ``seurat_object.qs2`` does not exist yet.

    Args:
        session_id: Session ID provided in your task description.
            Required to locate the session's working directory.
        params: JSON string of keyword arguments forwarded to
            ``smartcyto_seurat_cluster()``. Use ``get_seurat_prep_args``
            to discover valid argument names and their meanings.
            Common example: ``{"resolutions": [0.5, 1]}``. Add
            ``"force_rerun": true`` to re-run a resolution already applied.

    Returns:
        Dict with status and content keys. ``content`` carries one entry per
        resolution: ``n_clusters`` and ``cells_per_cluster``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    # Parse params JSON
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": f"`params` must be valid JSON. {e}\nReceived: {params[:200]}",
        }

    if not isinstance(r_args, dict):
        return {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }

    # Same guard as the prep: a near-miss on `resolutions` is rejected with
    # the documented spelling, before the injections below.
    rejection, guard_warnings = check_or_reject("seurat", "SeuratCluster", r_args)
    if rejection:
        return rejection

    # Clustering builds on the persisted (prepared) Seurat object
    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return {
            "status": "error",
            "content": (
                f"No seurat_object.qs2 found for session '{session_id}'. "
                "Run the preprocessing_agent (load_seurat, then "
                "run_seurat_prep) first — clustering "
                "builds on the prepared, persisted Seurat object."
            ),
        }

    prep_r = Path(__file__).parent / "seurat" / "prep.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"

    # A resolution the persisted object was already clustered at would
    # reproduce the same partition, so refuse the identical re-run before
    # spending any compute. `force_rerun` is the deliberate escape hatch, and
    # it is the tool's own argument — never forwarded to R.
    requested = _as_floats(r_args.get("resolutions", DEFAULT_RESOLUTIONS))
    recorded = _recorded_resolutions(qs2_file)
    force_rerun = bool(r_args.pop("force_rerun", False))
    if (
        not force_rerun
        and requested
        and recorded
        and set(requested) <= set(recorded)
        and r_args.get("run_umap") is not False
    ):
        applied = _format_resolutions(set(requested) & set(recorded))
        alternatives = [
            value for value in (0.2, 0.5, 1.0, 1.5)
            if value not in set(recorded)
        ]
        suggestion = alternatives[0] if alternatives else max(recorded) * 2
        forced = json.dumps(
            {"resolutions": sorted(set(requested)), "force_rerun": True}
        )
        return {
            "status": "error",
            "guard": "duplicate-clustering",
            "content": (
                f"Clustering already ran at resolution(s) {applied}, recorded "
                f"on the persisted object — an identical re-run would "
                f"reproduce the same partition, so nothing was dispatched. "
                f"Either pick a different resolution, e.g. "
                f"params={{\"resolutions\": [{suggestion:g}]}}, or, if you "
                f"really do want the deterministic re-run, pass "
                f"params={forced}."
            ),
        }

    # The persisted Seurat object is the primary input; qs2_file tells the
    # function where to write the clustered object.
    r_args["object"] = "r:seurat_obj"
    r_args["qs2_file"] = str(qs2_file)

    # Reload the persisted object before clustering (mtime-guarded), then
    # cluster it. Same seurat_analysis daemon as load_seurat / analysis.
    setup = (
        f"source('{prep_r}')\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )

    try:
        result = await call_rfunction(
            rfunction="smartcyto_seurat_cluster",
            args=r_args,
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
            _timeout=1800,  # 30 min — FindClusters + UMAP on large data
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                "Seurat clustering timed out (30 minute limit). "
                "The dataset may be too large — a resolution sweep over many "
                "resolutions is the usual cause; retry with fewer resolutions."
            ),
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error running Seurat clustering: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    await stage_summaries.record(session_id, "clustering", result)
    response = {
        "status": "success",
        "content": result,
    }

    # Undocumented arguments went to R as-is and may have been ignored —
    # report which, without failing a run that did happen.
    if guard_warnings:
        response["warnings"] = guard_warnings

    return response


def _annotation_setup(qs2_file: Path) -> str:
    """R setup shared by both annotation tools.

    Sources the annotation helpers and the persistence helpers, registers the
    session's qs2 file for autosave, and reloads the persisted object when
    another agent has overwritten it (mtime-guarded).
    """
    celltype_r = Path(__file__).parent / "seurat" / "celltype.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    return (
        f"source('{celltype_r}')\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
    )


def _no_seurat_object(session_id: str, tool: str) -> dict:
    return {
        "status": "error",
        "content": (
            f"No seurat_object.qs2 found for session '{session_id}'. "
            f"{tool} needs a persisted Seurat object — delegate the "
            "preprocessing_agent (load_seurat, run_seurat_prep) first, then "
            "cluster it (run_seurat_clustering) so the object has clusters to "
            "annotate."
        ),
    }


@mcp.tool()
@recorded_tool("get_cluster_markers")
async def get_cluster_markers(
    session_id: str = "",
    group_by: str = "seurat_clusters",
    top_n: int = 10,
    tissue: str = "",
    min_pct: float = 0.25,
    logfc_threshold: float = 0.25,
) -> dict:
    """Get each cluster's marker genes and the prompt to annotate them with.

    Runs ``Seurat::FindAllMarkers`` on the session's Seurat object (positive
    markers only, top ``top_n`` per cluster by ``avg_log2FC``) and returns
    them together with a ready-to-answer prompt. **This server has no LLM
    ability** — read the returned ``prompt``, answer it yourself with your own
    knowledge, then pass the answer to ``set_cell_types``. Do not call any
    other tool to "run" the prompt: answering it is your job.

    FindAllMarkers on a large object is slow — this call can take many
    minutes. Requires a clustered object (run ``run_seurat_clustering``
    first).

    Args:
        session_id: Session ID provided in your task description.
        group_by: Metadata column holding the cluster assignment.
        top_n: Number of top marker genes per cluster (by avg_log2FC).
        tissue: The tissue/organism the data comes from, taken from your task
            description. Left empty, the prompt asks the model to infer it
            rather than naming a tissue — do not invent one.
        min_pct: Minimum fraction of cells expressing the gene in either group.
        logfc_threshold: Minimum log2 fold change to call a marker.

    Returns:
        Dict with status and content keys. ``content`` carries ``prompt``
        (answer it verbatim, one line per cluster), ``instructions`` (the
        answering contract), ``clusters`` (the markers behind each row),
        ``n_clusters`` and ``marker_table_path`` (the full marker table CSV).

        Note: It is always recommended to check the results returned by the
        model in case of AI hallucination, before going to downstream analysis.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "get_cluster_markers")

    marker_csv = wdir / "cluster_markers.csv"

    try:
        result = await call_rfunction(
            rfunction="smartcyto_get_cluster_markers",
            args={
                "object": "r:seurat_obj",
                "group_by": group_by,
                "top_n": top_n,
                "min_pct": min_pct,
                "logfc_threshold": logfc_threshold,
                "out_csv": str(marker_csv),
            },
            tag="seurat_analysis",
            setup=_annotation_setup(qs2_file),
            force_setup=True,
            session_id=session_id,
            _timeout=1800,  # 30 min — FindAllMarkers is slow on large data
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": (
                "Finding cluster markers timed out (30 minute limit). The "
                "dataset may be too large — retry with a higher min_pct or "
                "logfc_threshold, or annotate fewer clusters at a time."
            ),
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error getting cluster markers: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    clusters = result.get("clusters") or []
    if not clusters:
        return {
            "status": "success",
            "content": {
                "prompt": "",
                "clusters": [],
                "n_clusters": 0,
                "marker_table_path": str(marker_csv),
                "message": result.get("message", "No positive markers found."),
                "instructions": (
                    "There is no prompt to answer — do not call "
                    "set_cell_types. Report this to the main agent as-is."
                ),
            },
        }

    return {
        "status": "success",
        "content": {
            "prompt": build_celltype_prompt(tissue, clusters),
            "clusters": clusters,
            "n_clusters": len(clusters),
            "marker_table_path": str(marker_csv),
            "instructions": (
                f"Answer the prompt above with your own knowledge — one line "
                f"per cluster, in the order given ({len(clusters)} lines "
                "total), plain cell-type names only, no numbering or preamble. "
                "Mixtures are allowed (e.g. 'Mixture of T cells and "
                "monocytes'). Use the tissue/organism context from your task "
                "description — if it is absent, say so and prefer conservative "
                "names ('Unknown', 'Mixture of ...') over a guess. Answer "
                "'Unknown' for any cluster the markers do not support. Then "
                "call set_cell_types with the mapping. Do not invent markers: "
                "use only the genes listed above. " + HALLUCINATION_NOTE
            ),
        },
    }


@mcp.tool()
@recorded_tool("set_cell_types")
async def set_cell_types(
    session_id: str = "",
    assignments: str = "{}",
    group_by: str = "seurat_clusters",
    column: str = "celltype",
    tissue: str = "",
) -> dict:
    """Write cluster → cell-type assignments into the Seurat object.

    Adds (or overwrites) a ``celltype`` metadata column mapping each cluster
    to the cell type your LLM decided on. This is a **modification**: the
    object is autosaved to the session's ``seurat_object.qs2``, so every
    agent's R session sees the annotation on its next call.

    Call this only after ``get_cluster_markers`` — answer that prompt first,
    then pass the answer here. The mapping is an LLM-derived proposal; report
    it to the user as such and offer to adjust names.

    Args:
        session_id: Session ID provided in your task description.
        assignments: JSON object string mapping cluster id to cell type, e.g.
            ``{"0": "CD4 T cells", "1": "B cells"}``. One entry per cluster
            row of the prompt, in the same order. Clusters left out become
            "Unknown".
        group_by: Metadata column the cluster ids refer to.
        column: Metadata column to write (default ``celltype``).
        tissue: The tissue the assignment was made for — recorded in the
            session's ``cell_types.json`` audit file.

    Returns:
        Dict with status and content keys, plus ``object_modified`` and
        ``persisted`` (whether the annotated object reached disk) and a
        ``note``.

        Note: It is always recommended to check the results returned by the
        model in case of AI hallucination, before going to downstream analysis.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }

    try:
        parsed = json.loads(assignments)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": (
                f"`assignments` must be valid JSON. {e}\n"
                f"Received: {assignments[:200]}"
            ),
        }
    if not isinstance(parsed, dict):
        return {
            "status": "error",
            "content": (
                "`assignments` must be a JSON object mapping cluster id to "
                "cell type, e.g. {\"0\": \"CD4 T cells\", \"1\": \"B cells\"}."
            ),
        }
    if not parsed:
        return {
            "status": "error",
            "content": "`assignments` is empty — no cluster to annotate.",
        }

    # Cluster ids are JSON keys, so they are always strings; the cell types
    # are the part the LLM wrote and the part worth validating here (the R
    # side validates the cluster ids against the object's real levels).
    bad_values = [
        f"{k!r}: {v!r}"
        for k, v in parsed.items()
        if not isinstance(v, str) or not v.strip()
    ]
    if bad_values:
        return {
            "status": "error",
            "content": (
                "Every assignment must be a non-empty string cell-type name. "
                f"Offending entries — {', '.join(bad_values)}. Use "
                "'Unknown' for a cluster you are not sure about."
            ),
        }

    cluster_ids = list(parsed.keys())
    celltypes = [parsed[k].strip() for k in cluster_ids]

    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "set_cell_types")

    setup = _annotation_setup(qs2_file)

    try:
        result = await call_rfunction(
            rfunction="smartcyto_set_cell_types",
            args={
                "object": "r:seurat_obj",
                "clusters": cluster_ids,
                "celltypes": celltypes,
                "group_by": group_by,
                "column": column,
            },
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
        )
    except TimeoutError:
        return {
            "status": "error",
            "content": "Timed out writing cell types (5 minute limit).",
        }
    except RuntimeError as e:
        return {
            "status": "error",
            "content": f"R error setting cell types: {e}",
        }
    except Exception as e:
        return {
            "status": "error",
            "content": f"Unexpected error: {type(e).__name__}: {e}",
        }

    # The daemon replaced the Seurat return value with its status dict, so the
    # write's summary is read back by a second, cheap call. Never let that
    # read-back turn a successful write into an error.
    try:
        summary = await call_rfunction(
            rfunction="smartcyto_celltype_result",
            args={},
            tag="seurat_analysis",
            session_id=session_id,
        )
    except Exception as e:
        summary = {"summary_error": f"{type(e).__name__}: {e}"}

    summary = summary or {}
    # The mapping is recorded for auditability: which clusters, which names,
    # which tissue, and when — the qs2 file alone does not say who decided.
    audit = {
        "tissue": tissue,
        "group_by": group_by,
        "column": column,
        "assignments": parsed,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        **summary,
    }
    try:
        (wdir / "cell_types.json").write_text(json.dumps(audit, indent=2))
    except OSError as e:
        summary["audit_error"] = f"could not write cell_types.json: {e}"

    await stage_summaries.record(session_id, "annotation", {
        "n_celltypes": len(set(celltypes)),
        "tissue": tissue,
    })

    return {
        "status": "success",
        "content": summary,
        "object_modified": True,
        "persisted": bool(result.get("persisted")),
        "note": result.get("message", ""),
    }


# -- differential expression and enrichment ---------------------------------


def _r_str(text) -> str:
    """A Python str as a single-quoted R string literal (JSON escaping is
    valid R too: ``\\"``, ``\\n``, ``\\\\``)."""
    return json.dumps(str(text))


def _r_lit(value) -> str:
    """An R literal for a JSON value: strings quoted, numbers/bools/NULL bare.

    A JSON array becomes an R vector, recursively — each element follows the
    scalar rules above. Without this a list collapsed into one quoted repr,
    so ``features`` reached ``FindMarkers`` as the single gene name
    ``"['PDCD1', ...]"`` and R failed with ``subscript out of bounds``.
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (list, tuple)):
        return "c(" + ", ".join(_r_lit(v) for v in value) + ")"
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(str(value))


def _read_scratch(var: str) -> str:
    """Read a per-call R result and best-effort remove its scratch name.

    The read and the ``rm`` are one daemon evaluation, so concurrent calls
    cannot interleave between reading their result and clearing it. Each
    call uses its own name, so one call never clobbers another's result.
    """
    return (
        f"r:local({{ .smartcyto_res <- {var}; "
        f"try(rm(list = {_r_str(var)}, envir = .GlobalEnv), silent = TRUE); "
        f".smartcyto_res }})"
    )


def _analysis_setup(qs2_file: Path, code: str = "") -> str:
    """R setup for the analysis tools: the helpers, then the call.

    An R function call cannot hand over JSON keys that are not R names (``a
    b``, ``x:ident``), so the arguments are evaluated in ``code`` and the
    results are stored as ordinary variables of the same names — the
    functions read them from there (or as their own arguments).
    """
    analysis_r = Path(__file__).parent / "seurat" / "analysis.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    return (
        f"source('{analysis_r}')\n"
        f"source('{persist_r}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"smartcyto_reload_seurat('{qs2_file}')\n"
        f"{code}\n"
    )


def _stage_error(tool: str, e: Exception) -> dict:
    if isinstance(e, TimeoutError):
        return {
            "status": "error",
            "content": f"{tool} timed out (30 minute limit). The dataset may be too large.",
        }
    if isinstance(e, RuntimeError):
        return {"status": "error", "content": f"R error running {tool}: {e}"}
    return {
        "status": "error",
        "content": f"Unexpected error: {type(e).__name__}: {e}",
    }


_SEURAT_FUNCTIONS = Path(__file__).parent / "seurat" / "functions.json"

# enrichit::FetchGMT ships these offline libraries; any other plain name is an
# Enrichr library fetched on demand. A "file:<path>" value is passed through
# as a path instead (RunEnrichment treats a character vector as GMT locations).
_ENRICHIT_DATABASES = (
    "BioCarta_2016",
    "GO_Biological_Process_2025",
    "GO_Cellular_Component_2025",
    "GO_Molecular_Function_2025",
    "KEGG_2021_Human",
    "MSigDB_Hallmark_2020",
    "Reactome_Pathways_2024",
    "WikiPathways_2024_Human",
)


@mcp.tool()
def get_de_args() -> str:
    """Get the documentation for the ``run_de`` arguments.

    ``run_de`` is one tool, two modes of ``biopipen.utils::RunSeuratDEAnalysis``:

    - **markers** (step 9): ``params = {"group_by": "celltype"}`` — every
      group's markers against the rest, one gene set per group.
    - **contrast** (step 11): ``params = {"group_by": "group", "ident_1":
      "disease", "ident_2": "control"}`` — disease vs control.

    The other arguments (``assay``, ``subset``, ``error``) and the ones
    forwarded to ``Seurat::FindMarkers`` are documented by
    ``get_seurat_function_args("FindMarkers")`` on the main server.

    Returns:
        The argument documentation for ``run_de``.
    """
    docfile = Path(__file__).parent / "seurat" / "RunSeuratDEAnalysis.md"
    if not docfile.exists():
        return "Documentation for RunSeuratDEAnalysis not found."
    return docfile.read_text()


@mcp.tool()
def list_enrichment_gene_sets() -> list[str]:
    """List the gene-set collections this server can use for ``run_enrichment``.

    Each is either a ``biopipen.utils`` function that returns a gene set on
    the session's object, an ``enrichit`` built-in database (offline, no
    download), or any other Enrichr library name. The result of a gene-set
    function (obtained with ``call_seurat_function`` on the main server) is
    passed to ``run_enrichment``'s ``dbs``; a built-in database name (or a
    list of names) can be passed directly.

    Returns:
        The gene-set sources available to ``run_enrichment``.
    """
    names = set(_ENRICHIT_DATABASES)
    if _SEURAT_FUNCTIONS.exists():
        with _SEURAT_FUNCTIONS.open() as fh:
            names.update(
                name for name in json.load(fh)
                if "geneset" in name.lower() or "msig" in name.lower()
            )
    return sorted(names)


@mcp.tool()
def get_enrichment_args() -> str:
    """Get the documentation for the ``run_enrichment`` arguments.

    Wraps ``biopipen.utils::RunEnrichment`` (enrichit's ``EnrichIt``): a
    hypergeometric/Fisher over-representation test of a gene list against
    named gene sets.

    Returns:
        The argument documentation for ``run_enrichment``.
    """
    docfile = Path(__file__).parent / "seurat" / "RunEnrichment.md"
    if not docfile.exists():
        return "Documentation for RunEnrichment not found."
    return docfile.read_text()


def _de_output_path(wdir: Path, r_args: dict, prefix: str = "") -> Path:
    """Per-contrast DE filename so runs cannot overwrite each other.

    With ``prefix``, the name is ``de.<prefix>@<ident parts>.csv`` (or
    ``de.<prefix>.csv`` in marker mode) — one file per celltype when a loop
    over groups runs one contrast at a time. ``@`` separates the prefix from
    the identifiers because neither a sanitised prefix nor a sanitised
    identifier can contain it, so identifiers that keep a dot stay
    parseable.
    """

    def _safe(value) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("_") or "NA"

    def _safe_prefix(value) -> str:
        # No dot, and (together with _safe) no '@': the report label splits
        # the prefix from ident_1 at the '@' only, so a dotted prefix cannot
        # swallow an identifier and a dotted identifier cannot become one.
        return re.sub(r"[^A-Za-z0-9_-]+", "_", str(value)).strip("_") or "NA"

    bits = ["de"]
    parts = [
        _safe(x)
        for x in (r_args.get("ident_1"), r_args.get("ident_2"))
        if x not in (None, "")
    ]
    if prefix:
        head = _safe_prefix(prefix)
        bits.append(f"{head}@{'_vs_'.join(parts)}" if parts else head)
    elif parts:
        bits.append("_vs_".join(parts))
    return wdir / "differential-output" / (".".join(bits) + ".csv")


@mcp.tool()
@recorded_tool("run_de")
async def run_de(
    session_id: str = "",
    params: str = "{}",
    geneset: str = "",
    prefix: str = "",
) -> dict:
    """Differential expression: markers per group, or a two-group contrast.

    Runs ``biopipen.utils::RunSeuratDEAnalysis`` on the session's Seurat
    object — marker mode (``group_by`` only), or contrast mode (``ident_1``
    vs ``ident_2``). Each contrast keeps its own file:
    ``differential-output/de.<ident_1>_vs_<ident_2>.csv`` (or
    ``de.<ident>.csv`` when only one identifier is given), and
    ``differential-output/de.csv`` is refreshed as the latest copy so
    existing consumers keep working. Marker mode writes ``de.csv`` directly.
    With ``prefix``, the per-run file is ``de.<prefix>@...csv`` — use it when
    looping (e.g. one contrast per celltype) so the runs cannot overwrite
    each other. With ``geneset``, the table instead goes to
    ``enrichment-input/<geneset>.csv``: the marker table of *that* group, the
    gene list to enrich, one gene per row. The object is untouched on disk;
    the run is appended to ``commands``.

    **IMPORTANT:** Call ``get_de_args`` FIRST for the two modes.

    Args:
        session_id: Session ID provided in your task description.
        params: JSON string of the DE arguments — ``group_by`` (required),
            ``ident_1`` / ``ident_2`` for contrast mode, and optionally
            ``assay``, ``subset``, ``error``, or ``FindMarkers`` arguments
            such as ``min.pct``, ``logfc.threshold`` and ``features`` (a
            JSON array of gene names, e.g. ``{"features": ["PDCD1"]}``).
            Values that are R code go as strings, e.g. ``"subset": "group
            == 'disease'"``.
        geneset: The group (e.g. a cell type) to write to
            ``enrichment-input/<geneset>.csv`` instead of the DE output
            path. Empty: the DE output path.
        prefix: Optional plain name inserted into the DE output filename
            (``de.<prefix>@<ident parts>.csv``). Empty: the existing name.

    Returns:
        Dict with status and content keys. ``content`` carries ``groups``,
        ``n_rows``, threshold counts (``n_sig_fdr05``, ``n_up_fdr05``,
        ``n_down_fdr05``, ``n_sig_fdr05_lfc05``, ``n_up_fdr05_lfc05``,
        ``n_down_fdr05_lfc05``, ``per_group_counts``), ``top_genes`` (up to 10
        per group by adjusted p-value), ``top_stats`` (the same genes with
        ``avg_log2FC``, ``p_val``, ``p_val_adj``, ``pct.1``, ``pct.2``),
        ``de_head`` (the first five rows) and ``output_path``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": f"`params` must be valid JSON. {e}\nReceived: {params[:200]}",
        }
    if not isinstance(r_args, dict):
        return {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }
    if not r_args.get("group_by"):
        return {
            "status": "error",
            "content": (
                "`group_by` (a metadata column, e.g. \"celltype\" or "
                "\"seurat_clusters\") is required. See `get_de_args`."
            ),
        }

    if prefix:
        parts = Path(prefix.replace("\\", "/"))
        if parts.name in ("", ".", "..") or len(parts.parts) != 1:
            return {
                "status": "error",
                "content": "`prefix` must be a plain name (it names a file).",
            }

    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "run_de")

    if geneset:
        parts = Path(geneset.replace("\\", "/"))
        if parts.name in ("", ".", "..") or len(parts.parts) != 1:
            return {
                "status": "error",
                "content": "`geneset` must be a plain name (it names a file).",
            }
        if "ident_1" in r_args:
            return {
                "status": "error",
                "content": (
                    "`geneset` is a marker-mode output (one group's markers); "
                    "it cannot be combined with the contrast mode's `ident_1`."
                ),
            }
        out_csv = wdir / "enrichment-input" / f"{parts.name}.csv"
    else:
        out_csv = _de_output_path(wdir, r_args, prefix)

    # One argument per line: `.setup` runs the code verbatim, so no `;`.
    call = ",\n    ".join(
        [f"group_by = {_r_lit(r_args['group_by'])}", f"out_csv = {_r_lit(str(out_csv))}"]
        + [f"{k} = {_r_lit(v)}" for k, v in r_args.items() if k != "group_by"]
        + ([f"selection = {_r_str(geneset)}"] if geneset else [])
    )
    # A per-call name: parallel contrasts share this daemon's .GlobalEnv, so
    # a fixed `de_result` let the last-started call overwrite the summary
    # every other call read back.
    res_var = f".smartcyto_de_res_{uuid.uuid4().hex[:12]}"
    code = (
        f"{res_var} <- smartcyto_de(\n"
        f"  seurat_obj, {_r_str(qs2_file)},\n    {call}\n)\n"
    )

    try:
        # `.setup` evaluates the code and returns NULL, so the summary the
        # code stored is read back with a second, cheap call.
        await call_rfunction(
            rfunction=".setup",
            args={"code": code},
            tag="seurat_analysis",
            setup=_analysis_setup(qs2_file),
            force_setup=True,
            session_id=session_id,
            _timeout=1800,
        )
        result = await call_rfunction(
            rfunction="identity",
            args={"x": _read_scratch(res_var)},
            tag="seurat_analysis",
            session_id=session_id,
        )
    except Exception as e:
        return _stage_error("run_de", e)

    if geneset:
        return {
            "status": "success",
            "content": {**result, "geneset": geneset},
            "object_modified": False,
        }

    # Existing consumers (build_report, insights context) read de.csv;
    # keep it as the latest table while the contrast keeps its own copy.
    if out_csv.name != "de.csv":
        latest_csv = wdir / "differential-output" / "de.csv"
        latest_csv.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out_csv, latest_csv)

    return {
        "status": "success",
        "content": {**result, "output_path": str(out_csv)},
        "object_modified": False,
    }


@mcp.tool()
@recorded_tool("run_enrichment")
async def run_enrichment(
    session_id: str = "",
    params: str = "{}",
    geneset: str = "",
    top_n: int = 0,
) -> dict:
    """Over-representation enrichment of a gene list against gene sets.

    Runs ``biopipen.utils::RunEnrichment`` (enrichit's ``EnrichIt``): for
    each gene set, which terms are over-represented among ``userlist``. The
    table is written to ``enrichment-output/enrichment.csv``. The object is
    untouched on disk; the run is appended to ``commands``.

    **IMPORTANT:** Call ``get_enrichment_args`` FIRST. A gene list comes
    from ``run_de`` (``geneset=<group>`` writes ``enrichment-input/<group>.csv``);
    gene sets from a ``biopipen.utils`` gene-set function (see
    ``list_enrichment_gene_sets``, called through ``call_seurat_function``
    on the main server), or from a local gene-set file.

    Args:
        session_id: Session ID provided in your task description.
        params: JSON string of the enrichment arguments:
            - ``userlist`` (required) — the genes to test: a JSON array,
              ``"from:<geneset>"`` for ``enrichment-input/<geneset>.csv``
              from ``run_de``, ``"file:<path>"`` for a one-gene-per-line
              file, or ``"de:<csv_filename>[:up|:down]"`` for a
              ``differential-output`` contrast table (significant DEGs,
              optionally up- or down-regulated only).
            - ``dbs`` (required) — the gene sets: a JSON object of term ->
              genes (a list of such objects = several collections), a
              built-in database name from ``list_enrichment_gene_sets`` (or
              a list of names), or ``"file:<path>"`` for a ``.gmt``.
            - ``style`` (``"enrichr"`` default, or ``"clusterProfiler"``),
              ``method``, ``padjust_method``, ``background``.
        geneset: Short name of the analysis (default ``enrichment``); names
            ``enrichment-output/<geneset>.csv``.
        top_n: Number of leading genes of ``userlist`` to test — useful
            after a full marker table, e.g. the top 200. Applies to every
            ``userlist`` source; ``de:`` lists are ranked by ``p_val_adj``.
            0: all genes.

    Returns:
        Dict with status and content keys. ``content`` carries
        ``n_results``, ``databases``, ``top`` (up to 10 rows) and
        ``output_path``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    try:
        r_args = json.loads(params)
    except json.JSONDecodeError as e:
        return {
            "status": "error",
            "content": f"`params` must be valid JSON. {e}\nReceived: {params[:200]}",
        }
    if not isinstance(r_args, dict):
        return {
            "status": "error",
            "content": "`params` must be a JSON object (dictionary).",
        }
    for key in ("userlist", "dbs"):
        if not r_args.get(key):
            return {
                "status": "error",
                "content": f"`{key}` is required. See `get_enrichment_args`.",
            }
    name = geneset or "enrichment"
    if Path(name.replace("\\", "/")).parts != (name,) or name in (".", ".."):
        return {
            "status": "error",
            "content": "`geneset` must be a plain name (it names a file).",
        }

    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "run_enrichment")

    def _r_value(key: str) -> str:
        """R code producing the argument: a JSON value, a gene-list source
        (``from:``, ``file:``, ``de:``), or a database name/GMT path.

        JSON is not R syntax (``{`` does not start an object), so the JSON
        text is decoded by jsonlite: a JSON array becomes a character
        vector (``userlist``) and an object of term -> genes a named list
        (``dbs``). ``top_n`` slices the resulting ``userlist`` vector —
        jsonlite has no ``top_n`` argument, and the limit applies to every
        source, not just JSON arrays.
        """
        value = r_args[key]
        limit = key == "userlist" and top_n > 0

        def head(expr: str) -> str:
            return f"utils::head({expr}, {int(top_n)})" if limit else expr

        if isinstance(value, str) and value.startswith("from:"):
            path = wdir / "enrichment-input" / f"{value[len('from:'):]}.csv"
            return head(f"read.csv({_r_str(path)})$gene")
        if isinstance(value, str) and value.startswith("file:"):
            path = value[len("file:"):]
            # RunEnrichment treats a character vector as GMT locations, so a
            # database file stays a path; a userlist file is gene lines.
            if key == "dbs":
                return _r_str(path)
            return head(f"readLines({_r_str(path)})")
        if (
            isinstance(value, str)
            and key == "userlist"
            and value.startswith("de:")
        ):
            spec = value[len("de:"):]
            direction = ""
            if spec.endswith(":up"):
                direction, spec = "up", spec[:-3]
            elif spec.endswith(":down"):
                direction, spec = "down", spec[:-5]
            parts = Path(spec.replace("\\", "/"))
            if parts.name in ("", ".", "..") or len(parts.parts) != 1:
                raise ValueError(
                    "`userlist` `de:` input must name a file in "
                    "`differential-output` (no path components)."
                )
            path = wdir / "differential-output" / parts.name
            if direction == "up":
                significant = "x$p_val_adj < 0.05 & x$avg_log2FC > 0.5"
            elif direction == "down":
                significant = "x$p_val_adj < 0.05 & x$avg_log2FC < -0.5"
            else:
                significant = "x$p_val_adj < 0.05 & abs(x$avg_log2FC) > 0.5"
            expr = (
                f"local({{ x <- read.csv({_r_str(path)}, check.names = FALSE); "
                f"x <- x[{significant}, , drop = FALSE]; "
                f"x <- x[order(x$p_val_adj), , drop = FALSE]; "
                f"x$gene }})"
            )
            return head(expr)
        return head(
            f"jsonlite::fromJSON({_r_str(json.dumps(value))}, "
            f"simplifyVector = TRUE)"
        )

    out_csv = wdir / "enrichment-output" / f"{name}.csv"
    try:
        call = ",\n    ".join(
            [f"out_csv = {_r_str(out_csv)}"]
            + [f"{k} = {_r_value(k)}" for k in ("userlist", "dbs")]
            + [f"{k} = {_r_lit(v)}" for k, v in r_args.items() if k not in ("userlist", "dbs")]
        )
    except ValueError as e:
        return {"status": "error", "content": str(e)}

    # Per-call name so parallel enrichment calls cannot clobber each other's
    # result in the shared daemon .GlobalEnv (same race as run_de).
    res_var = f".smartcyto_enrich_res_{uuid.uuid4().hex[:12]}"
    code = (
        f"{res_var} <- smartcyto_enrichment(\n"
        f"  seurat_obj, {_r_str(qs2_file)},\n    {call}\n)\n"
    )

    try:
        await call_rfunction(
            rfunction=".setup",
            args={"code": code},
            tag="seurat_analysis",
            setup=_analysis_setup(qs2_file),
            force_setup=True,
            session_id=session_id,
            _timeout=1800,
        )
        result = await call_rfunction(
            rfunction="identity",
            args={"x": _read_scratch(res_var)},
            tag="seurat_analysis",
            session_id=session_id,
        )
    except Exception as e:
        return _stage_error("run_enrichment", e)

    return {
        "status": "success",
        "content": result,
        "object_modified": False,
    }



# -- donor-level pseudobulk counts, edgeR-QLF DE and support ----------------

_PSEUDOBULK_DIR = "pseudobulk-output"
_PSEUDOBULK_SUPPORT_COLUMNS = [
    "celltype",
    "de_celltype",
    "contrast",
    "pb_file",
    "de_file",
    "status",
    "tested_genes",
    "pb_hits",
    "sc_hits",
    "supported",
    "concordant",
    "support_pct",
    "pb_in_sc_pct",
    "concordance_pct",
    "zero_hit",
]
_EDGER_FILE_RE = re.compile(r"^edgeR@([^@]+)@(.+)\.csv$")


def _pseudobulk_setup(qs2_file: Path) -> str:
    """R setup for the pseudobulk tools: persistence + pseudobulk helpers."""
    pb_r = Path(__file__).parent / "seurat" / "pseudobulk.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    return (
        f"source({_r_str(pb_r)})\n"
        f"source({_r_str(persist_r)})\n"
        f"smartcyto_register_qs2({_r_str(qs2_file)})\n"
        f"smartcyto_reload_seurat({_r_str(qs2_file)})\n"
    )


def _parse_json_str_list(raw: str, name: str) -> tuple[list[str] | None, str | None]:
    """Parse an optional JSON array of non-empty strings."""
    if not raw or not raw.strip():
        return None, None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, f"`{name}` must be valid JSON. {e}"
    if not isinstance(parsed, list) or not all(
        isinstance(item, str) and item.strip() for item in parsed
    ):
        return None, f"`{name}` must be a JSON array of non-empty strings."
    return [item.strip() for item in parsed], None


def _parse_contrasts(raw: str) -> tuple[list[list[str]] | None, str | None]:
    """Parse JSON contrasts as ``[[ident_1, ident_2], ...]`` or ``[{ident_1, ident_2}, ...]``."""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, f"`contrasts` must be valid JSON. {e}"
    if not isinstance(parsed, list) or not parsed:
        return None, "`contrasts` must be a non-empty JSON array of [ident_1, ident_2] pairs."
    out: list[list[str]] = []
    for item in parsed:
        if isinstance(item, dict) and {"ident_1", "ident_2"} <= set(item):
            g1, g2 = item.get("ident_1"), item.get("ident_2")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            g1, g2 = item[0], item[1]
        else:
            return None, (
                "Each contrast must be a [ident_1, ident_2] pair or "
                '{"ident_1": ..., "ident_2": ...} object.'
            )
        if (
            not isinstance(g1, str)
            or not isinstance(g2, str)
            or not g1.strip()
            or not g2.strip()
            or g1.strip() == g2.strip()
        ):
            return None, "Each contrast needs two distinct non-empty string group labels."
        out.append([g1.strip(), g2.strip()])
    return out, None


def _resolve_session_subdir(wdir: Path, rel_dir: str, name: str) -> tuple[Path | None, str | None]:
    """Resolve a session-relative directory and reject absolute paths or traversal."""
    if not isinstance(rel_dir, str) or not rel_dir.strip():
        return None, f"`{name}` must be a non-empty session-relative directory path."
    raw = rel_dir.strip().replace("\\", "/")
    candidate = Path(raw)
    if candidate.is_absolute() or re.match(r"^[A-Za-z]:", raw):
        return None, f"`{name}` must be session-relative, not an absolute path."
    if ".." in candidate.parts:
        return None, f"`{name}` must stay inside the session directory (no '..')."
    root = wdir.resolve()
    resolved = (root / candidate).resolve()
    if resolved == root or not resolved.is_relative_to(root):
        return None, f"`{name}` must be a subdirectory inside the session directory."
    return resolved, None


def _clean_rel_dir(rel_dir: str) -> str:
    """Normalize a validated session-relative directory string to clean POSIX form."""
    return PurePosixPath(rel_dir.strip().replace("\\", "/")).as_posix().strip("/")


def _validate_nonempty_str(value, name: str) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return f"`{name}` must be a non-empty string."
    return None


def _validate_min_cells(min_cells) -> tuple[int | None, str | None]:
    if min_cells is None:
        return None, None
    if isinstance(min_cells, bool) or not isinstance(min_cells, int) or min_cells < 1:
        return None, "`min_cells` must be a positive integer or None."
    return min_cells, None


def _validate_finite_float(
    value,
    name: str,
    *,
    low: float,
    low_inclusive: bool,
    high: float | None = None,
) -> tuple[float | None, str | None]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, f"`{name}` must be a finite number."
    num = float(value)
    if not math.isfinite(num):
        return None, f"`{name}` must be a finite number."
    if (num < low) or (not low_inclusive and num == low):
        op = ">=" if low_inclusive else ">"
        return None, f"`{name}` must be {op} {low}."
    if high is not None and num > high:
        bracket = "(" if not low_inclusive else "["
        return None, f"`{name}` must be in {bracket}{low}, {high}]."
    return num, None


def _normalize_pb_empty_maps(result, *, kind: str):
    if not isinstance(result, dict):
        return result
    if kind == "counts":
        items = result.get("celltypes")
        keys = ("cells_per_donor", "groups")
    else:
        items = result.get("results")
        keys = ("cells_per_donor", "n_donors_by_group", "n_cells_by_group")
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                for key in keys:
                    if item.get(key) == []:
                        item[key] = {}
    return result


def _normalize_pb_de_outcome(result) -> tuple[str, object]:
    result = _normalize_pb_empty_maps(result, kind="de")
    if not isinstance(result, dict):
        return "not_computed", {
            "computed": False,
            "reason": "No result returned from smartcyto_pseudobulk_de.",
            "missing_packages": [],
        }
    n_computed = result.get("n_contrasts_computed")
    computed = bool(result.get("computed")) and (n_computed is None or n_computed > 0)
    if computed:
        return "success", result
    raw_missing = result.get("missing_packages")
    if isinstance(raw_missing, str):
        missing_pkgs = [raw_missing] if raw_missing else []
    elif isinstance(raw_missing, list):
        missing_pkgs = [str(p) for p in raw_missing if p]
    else:
        missing_pkgs = []
    result["missing_packages"] = missing_pkgs
    reason = result.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        if "edgeR" in missing_pkgs:
            reason = "edgeR package is not installed on the R daemon; no substitute test was run."
        else:
            per_reasons: list[str] = []
            for entry in result.get("results") or []:
                if isinstance(entry, dict):
                    r = entry.get("reason")
                    if isinstance(r, str) and r.strip() and r.strip() not in per_reasons:
                        per_reasons.append(r.strip())
            reason = (
                f"No contrasts computed: {'; '.join(per_reasons)}"
                if per_reasons
                else "No contrasts were computed."
            )
        result["reason"] = reason
    return "not_computed", result


def _parse_celltype_map(raw: str) -> tuple[dict[str, str] | None, str | None]:
    if not raw or not raw.strip():
        return {}, None
    try:
        parsed_map = json.loads(raw)
    except json.JSONDecodeError as e:
        return None, f"`celltype_map` must be valid JSON. {e}"
    if not isinstance(parsed_map, dict):
        return None, "`celltype_map` must be a JSON object mapping strings to strings."
    ct_map: dict[str, str] = {}
    for k, v in parsed_map.items():
        if not isinstance(k, str) or not isinstance(v, str) or not k.strip() or not v.strip():
            return None, "`celltype_map` must map non-empty strings to non-empty strings."
        k_s, v_s = k.strip(), v.strip()
        if "\x00" in k_s or "\x00" in v_s:
            return None, "`celltype_map` entries cannot contain NUL bytes."
        if "/" in v_s or "\\" in v_s or ".." in v_s:
            return None, (
                f"`celltype_map` value {v_s!r} cannot contain path separators or '..'."
            )
        if not re.sub(r"[^A-Za-z0-9_-]+", "_", k_s).strip("_"):
            return None, f"`celltype_map` key {k_s!r} is empty after normalization."
        if not re.sub(r"[^A-Za-z0-9_-]+", "_", v_s).strip("_"):
            return None, f"`celltype_map` value {v_s!r} is empty after normalization."
        norm_k = _pb_safe_key(k_s)
        norm_v = _pb_safe_key(v_s)
        if norm_k in ct_map and ct_map[norm_k] != norm_v:
            return None, (
                f"`celltype_map` key collision after normalization: '{norm_k}' maps to "
                f"both '{ct_map[norm_k]}' and '{norm_v}'."
            )
        ct_map[norm_k] = norm_v
    return ct_map, None


def _parse_float(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.upper() in {"NA", "NAN"}:
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def _sign(value: float | None) -> int:
    if value is None or value == 0.0:
        return 0
    return 1 if value > 0.0 else -1


def _pb_safe_key(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(value)).strip("_") or "NA"


@mcp.tool()
@recorded_tool("pseudobulk_counts")
async def pseudobulk_counts(
    session_id: str = "",
    celltype_col: str = "celltype",
    sample_col: str = "Sample",
    group_col: str = "Group",
    layer: str = "counts",
    assay: str = "RNA",
    celltypes: str = "",
    min_cells: int | None = None,
) -> dict:
    """Aggregate raw counts by donor for each cell type.

    Sums the counts layer across cells per donor using a sparse indicator
    matrix and writes one genes-by-donors CSV per cell type to
    ``pseudobulk-output/pseudobulk_counts.<celltype>.csv``. Keeps all donors
    unless ``min_cells`` is explicitly supplied, and returns per-donor cell
    counts and coverage summaries. Does not modify the Seurat object.

    Args:
        session_id: Session ID provided in your task description.
        celltype_col: Metadata column defining cell types.
        sample_col: Metadata column defining donors/samples.
        group_col: Metadata column defining experimental groups (each donor
            must map to a single group value).
        layer: Assay layer containing raw integer counts (default ``counts``).
        assay: Seurat assay to read counts from (default ``RNA``).
        celltypes: Optional JSON array of cell type labels to restrict to;
            empty processes all non-empty cell types in ``celltype_col``.
        min_cells: Optional minimum cells per donor within a cell type.
            ``None`` (default) keeps all donors.

    Returns:
        Dict with ``status``, ``object_modified`` (``False``), and ``content``
        carrying session-relative ``output_dir`` / ``output_paths`` plus
        per-celltype donor cell counts and coverage summaries.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    for name, val in (
        ("celltype_col", celltype_col),
        ("sample_col", sample_col),
        ("group_col", group_col),
        ("layer", layer),
        ("assay", assay),
    ):
        err = _validate_nonempty_str(val, name)
        if err:
            return {"status": "error", "content": err}
    mc, err = _validate_min_cells(min_cells)
    if err:
        return {"status": "error", "content": err}
    ct_list, err = _parse_json_str_list(celltypes, "celltypes")
    if err:
        return {"status": "error", "content": err}

    wdir = await workdir(session_id)
    wdir_root = wdir.resolve()
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "pseudobulk_counts")

    out_dir = wdir_root / _PSEUDOBULK_DIR
    out_resolved = out_dir.resolve()
    if out_resolved == wdir_root or not out_resolved.is_relative_to(wdir_root):
        return {
            "status": "error",
            "content": f"Output directory '{_PSEUDOBULK_DIR}' resolves outside the session directory.",
        }
    res_var = f".smartcyto_pb_counts_res_{uuid.uuid4().hex[:12]}"
    call = ",\n    ".join([
        "object = seurat_obj",
        f"out_dir = {_r_str(out_dir)}",
        f"celltype_col = {_r_str(celltype_col.strip())}",
        f"sample_col = {_r_str(sample_col.strip())}",
        f"group_col = {_r_str(group_col.strip())}",
        f"layer = {_r_str(layer.strip())}",
        f"assay = {_r_str(assay.strip())}",
        f"celltypes = {_r_lit(ct_list)}",
        f"min_cells = {_r_lit(mc)}",
        f"out_rel_dir = {_r_str(_PSEUDOBULK_DIR)}",
    ])
    code = f"{res_var} <- smartcyto_pseudobulk_counts(\n    {call}\n)\n"

    try:
        await call_rfunction(
            rfunction=".setup",
            args={"code": code},
            tag="seurat_analysis",
            setup=_pseudobulk_setup(qs2_file),
            force_setup=True,
            session_id=session_id,
            _timeout=1800,
        )
        result = await call_rfunction(
            rfunction="identity",
            args={"x": _read_scratch(res_var)},
            tag="seurat_analysis",
            session_id=session_id,
        )
    except Exception as e:
        return _stage_error("pseudobulk_counts", e)

    return {
        "status": "success",
        "content": _normalize_pb_empty_maps(result, kind="counts"),
        "object_modified": False,
    }


@mcp.tool()
@recorded_tool("pseudobulk_de")
async def pseudobulk_de(
    session_id: str = "",
    contrasts: str = "[]",
    celltype_col: str = "celltype",
    sample_col: str = "Sample",
    group_col: str = "Group",
    layer: str = "counts",
    assay: str = "RNA",
    celltypes: str = "",
    design: str = "~ group",
    covariates: str = "",
    test: str = "edgeR-QLF",
    min_cells: int | None = None,
    padj: float = 0.05,
    lfc: float = 0.0,
) -> dict:
    """Donor-level pseudobulk DE using the audited edgeR quasi-likelihood model.

    Aggregates raw counts by donor per cell type and runs
    ``DGEList -> filterByExpr -> TMM -> model.matrix -> estimateDisp ->
    glmQLFit -> glmQLFTest(coef=<group term>) -> topTags(n=Inf)``. Writes
    ``pseudobulk-output/edgeR@<celltype>@<contrast>.csv`` with columns
    ``gene, logFC, logCPM, F, PValue, FDR`` and returns exact tested-gene,
    donor, and cell counts per contrast. Positive ``logFC`` means higher in
    ``ident_1``. Probes ``edgeR`` on the R daemon: if absent, returns
    ``status="not_computed"`` and never substitutes another test. Does not
    modify the Seurat object.

    Args:
        session_id: Session ID provided in your task description.
        contrasts: JSON array of contrasts, each ``[ident_1, ident_2]`` or
            ``{"ident_1": ..., "ident_2": ...}``.
        celltype_col: Metadata column defining cell types.
        sample_col: Metadata column defining donors/samples.
        group_col: Metadata column defining experimental groups.
        layer: Assay layer containing raw counts (default ``counts``).
        assay: Seurat assay to read counts from (default ``RNA``).
        celltypes: Optional JSON array of cell type labels to restrict to.
        design: Model formula string referencing ``group`` (default
            ``"~ group"``). Coefficient index is matched to the ``group`` term.
        covariates: Optional JSON array of donor-constant covariate columns.
        test: Statistical test; only ``"edgeR-QLF"`` is supported.
        min_cells: Optional minimum cells per donor within a cell type.
            ``None`` (default) keeps all donors.
        padj: FDR threshold for the per-contrast summary count (default 0.05).
        lfc: Optional absolute ``logFC`` threshold for summary counts (default
            0.0, matching ``FDR < padj``). The CSV always holds all tested genes.

    Returns:
        Dict with ``status`` (``"success"`` or ``"not_computed"``),
        ``object_modified`` (``False``), and ``content`` carrying per-contrast
        results, session-relative ``output_paths``, and exact counts.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    for name, val in (
        ("celltype_col", celltype_col),
        ("sample_col", sample_col),
        ("group_col", group_col),
        ("layer", layer),
        ("assay", assay),
    ):
        err = _validate_nonempty_str(val, name)
        if err:
            return {"status": "error", "content": err}
    if test != "edgeR-QLF":
        return {
            "status": "error",
            "content": (
                f"Unsupported test {test!r}. Only 'edgeR-QLF' is implemented; "
                "no substitute test is run."
            ),
        }
    parsed_contrasts, err = _parse_contrasts(contrasts)
    if err:
        return {"status": "error", "content": err}
    if not isinstance(design, str) or not design.strip().startswith("~"):
        return {
            "status": "error",
            "content": "`design` must be a formula string starting with '~', e.g. '~ group'.",
        }
    if not re.search(r"\bgroup\b", design):
        return {
            "status": "error",
            "content": "`design` must include the 'group' term (e.g. '~ group' or '~ group + sex').",
        }
    cov_list, err = _parse_json_str_list(covariates, "covariates")
    if err:
        return {"status": "error", "content": err}
    ct_list, err = _parse_json_str_list(celltypes, "celltypes")
    if err:
        return {"status": "error", "content": err}
    mc, err = _validate_min_cells(min_cells)
    if err:
        return {"status": "error", "content": err}
    padj_f, err = _validate_finite_float(padj, "padj", low=0.0, low_inclusive=False, high=1.0)
    if err:
        return {"status": "error", "content": err}
    lfc_f, err = _validate_finite_float(lfc, "lfc", low=0.0, low_inclusive=True)
    if err:
        return {"status": "error", "content": err}

    wdir = await workdir(session_id)
    wdir_root = wdir.resolve()
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "pseudobulk_de")

    out_dir = wdir_root / _PSEUDOBULK_DIR
    out_resolved = out_dir.resolve()
    if out_resolved == wdir_root or not out_resolved.is_relative_to(wdir_root):
        return {
            "status": "error",
            "content": f"Output directory '{_PSEUDOBULK_DIR}' resolves outside the session directory.",
        }
    res_var = f".smartcyto_pb_de_res_{uuid.uuid4().hex[:12]}"
    call = ",\n    ".join([
        "object = seurat_obj",
        f"out_dir = {_r_str(out_dir)}",
        f"contrasts = jsonlite::fromJSON({_r_str(json.dumps(parsed_contrasts))}, simplifyVector = FALSE)",
        f"celltype_col = {_r_str(celltype_col.strip())}",
        f"sample_col = {_r_str(sample_col.strip())}",
        f"group_col = {_r_str(group_col.strip())}",
        f"layer = {_r_str(layer.strip())}",
        f"assay = {_r_str(assay.strip())}",
        f"celltypes = {_r_lit(ct_list)}",
        f"design = {_r_str(design.strip())}",
        f"covariates = {_r_lit(cov_list)}",
        f"test = {_r_str(test)}",
        f"min_cells = {_r_lit(mc)}",
        f"padj = {_r_lit(padj_f)}",
        f"lfc = {_r_lit(lfc_f)}",
        f"out_rel_dir = {_r_str(_PSEUDOBULK_DIR)}",
    ])
    code = f"{res_var} <- smartcyto_pseudobulk_de(\n    {call}\n)\n"

    try:
        await call_rfunction(
            rfunction=".setup",
            args={"code": code},
            tag="seurat_analysis",
            setup=_pseudobulk_setup(qs2_file),
            force_setup=True,
            session_id=session_id,
            _timeout=1800,
        )
        result = await call_rfunction(
            rfunction="identity",
            args={"x": _read_scratch(res_var)},
            tag="seurat_analysis",
            session_id=session_id,
        )
    except Exception as e:
        return _stage_error("pseudobulk_de", e)

    status, norm_result = _normalize_pb_de_outcome(result)
    return {
        "status": status,
        "content": norm_result,
        "object_modified": False,
    }


@mcp.tool()
@recorded_tool("pseudobulk_support")
async def pseudobulk_support(
    session_id: str = "",
    de_dir: str = "differential-output",
    pseudobulk_dir: str = "pseudobulk-output",
    padj: float = 0.05,
    lfc: float = 0.5,
    celltype_map: str = "",
) -> dict:
    """Compare single-cell DE tables against donor-level edgeR pseudobulk tables.

    For each ``edgeR@<celltype>@<contrast>.csv`` in ``pseudobulk_dir``, pairs
    it with ``de.<de_celltype>@<contrast>.csv`` in ``de_dir`` (using optional
    ``celltype_map`` when labels differ, e.g. plural vs singular). Applies
    ``p_val_adj < padj & abs(avg_log2FC) > lfc`` to single-cell DE and
    ``FDR < padj`` to edgeR (matching the audited GSE350921 support check).
    Contrasts with zero edgeR hits or zero single-cell hits are flagged with
    ``zero_hit=True`` and ``support_pct=None`` instead of reporting a false 0%.

    Writes ``pseudobulk-output/pseudobulk_support.csv`` and
    ``pseudobulk-output/pseudobulk_support_totals.json``.

    Args:
        session_id: Session ID provided in your task description.
        de_dir: Session-relative directory holding ``de.<ct>@<contrast>.csv``.
        pseudobulk_dir: Session-relative directory holding
            ``edgeR@<ct>@<contrast>.csv``.
        padj: Adjusted p-value / FDR threshold (default 0.05).
        lfc: Absolute ``avg_log2FC`` threshold for single-cell DEGs (default 0.5).
        celltype_map: Optional JSON object mapping pseudobulk celltype labels
            to DE filename prefixes.

    Returns:
        Dict with ``status``, ``object_modified`` (``False``), and ``content``
        carrying session-relative output paths, per-contrast ``rows``,
        ``zero_hit_contrasts``, and overall ``totals``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    padj_f, err = _validate_finite_float(padj, "padj", low=0.0, low_inclusive=False, high=1.0)
    if err:
        return {"status": "error", "content": err}
    lfc_f, err = _validate_finite_float(lfc, "lfc", low=0.0, low_inclusive=True)
    if err:
        return {"status": "error", "content": err}
    assert padj_f is not None and lfc_f is not None

    ct_map, err = _parse_celltype_map(celltype_map)
    if err:
        return {"status": "error", "content": err}
    assert ct_map is not None

    wdir = await workdir(session_id)
    wdir_root = wdir.resolve()
    de_path, err = _resolve_session_subdir(wdir, de_dir, "de_dir")
    if err:
        return {"status": "error", "content": err}
    pb_path, err = _resolve_session_subdir(wdir, pseudobulk_dir, "pseudobulk_dir")
    if err:
        return {"status": "error", "content": err}
    assert de_path is not None and pb_path is not None

    de_rel_dir = _clean_rel_dir(de_dir)
    pb_rel_dir = _clean_rel_dir(pseudobulk_dir)
    de_root = de_path.resolve()
    pb_root = pb_path.resolve()

    if not de_path.exists():
        return {
            "status": "error",
            "content": f"DE directory '{de_rel_dir}' does not exist in this session.",
        }
    if not de_path.is_dir():
        return {
            "status": "error",
            "content": f"DE directory '{de_rel_dir}' is not a directory.",
        }
    if not pb_path.exists():
        return {
            "status": "error",
            "content": f"Pseudobulk directory '{pb_rel_dir}' does not exist in this session.",
        }
    if not pb_path.is_dir():
        return {
            "status": "error",
            "content": f"Pseudobulk directory '{pb_rel_dir}' is not a directory.",
        }

    out_dir = wdir_root / _PSEUDOBULK_DIR
    out_resolved = out_dir.resolve()
    if out_resolved == wdir_root or not out_resolved.is_relative_to(wdir_root):
        return {
            "status": "error",
            "content": f"Output directory '{_PSEUDOBULK_DIR}' resolves outside the session directory.",
        }

    edger_files: list[tuple[str, str, str, Path]] = []
    try:
        entries = sorted(pb_path.iterdir())
    except OSError as e:
        return {
            "status": "error",
            "content": f"Failed to list pseudobulk directory '{pb_rel_dir}': {e}",
        }
    for item in entries:
        match = _EDGER_FILE_RE.match(item.name)
        if not match:
            continue
        resolved_pb = item.resolve()
        if not resolved_pb.is_relative_to(pb_root):
            return {
                "status": "error",
                "content": f"Pseudobulk file '{pb_rel_dir}/{item.name}' resolves outside '{pb_rel_dir}'.",
            }
        if not resolved_pb.is_file():
            return {
                "status": "error",
                "content": f"Pseudobulk path '{pb_rel_dir}/{item.name}' is not a regular file.",
            }
        edger_files.append((match.group(1), match.group(2), item.name, resolved_pb))

    if not edger_files:
        return {
            "status": "error",
            "content": f"No edgeR@<celltype>@<contrast>.csv files found in '{pb_rel_dir}'.",
        }

    rows: list[dict] = []
    zero_hit_contrasts: list[dict] = []
    total_pb_hits = 0
    total_sc_hits = 0
    total_supported = 0
    total_concordant = 0
    n_matched = 0
    n_missing_de = 0
    n_zero_pb = 0
    n_zero_sc = 0

    for pb_ct, contrast, pb_name, pb_file in edger_files:
        de_ct = ct_map.get(_pb_safe_key(pb_ct)) or _pb_safe_key(pb_ct)
        de_fname = f"de.{de_ct}@{contrast}.csv"
        de_file = de_path / de_fname
        pb_rel = f"{pb_rel_dir}/{pb_name}"
        de_rel = f"{de_rel_dir}/{de_fname}"

        de_resolved = de_file.resolve()
        if not de_resolved.is_relative_to(de_root):
            return {
                "status": "error",
                "content": f"DE file '{de_rel}' resolves outside '{de_rel_dir}'.",
            }

        try:
            with pb_file.open(newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                if not reader.fieldnames or not {"gene", "FDR", "logFC"} <= set(reader.fieldnames):
                    return {
                        "status": "error",
                        "content": (
                            f"Pseudobulk file '{pb_rel}' must contain columns gene, FDR, logFC. "
                            f"Found: {reader.fieldnames}"
                        ),
                    }
                pb_rows = list(reader)
        except (OSError, UnicodeDecodeError, csv.Error) as e:
            return {
                "status": "error",
                "content": f"Failed to read pseudobulk file '{pb_rel}': {e}",
            }

        if not de_resolved.exists():
            n_missing_de += 1
            rows.append({
                "celltype": pb_ct,
                "de_celltype": de_ct,
                "contrast": contrast,
                "pb_file": pb_rel,
                "de_file": "",
                "status": "missing_de",
                "tested_genes": None,
                "pb_hits": None,
                "sc_hits": None,
                "supported": None,
                "concordant": None,
                "support_pct": None,
                "pb_in_sc_pct": None,
                "concordance_pct": None,
                "zero_hit": False,
            })
            continue

        if not de_resolved.is_file():
            return {
                "status": "error",
                "content": f"DE path '{de_rel}' is not a regular file.",
            }

        try:
            with de_resolved.open(newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                if not reader.fieldnames or not {"gene", "p_val_adj", "avg_log2FC"} <= set(reader.fieldnames):
                    return {
                        "status": "error",
                        "content": (
                            f"DE file '{de_rel}' must contain columns gene, p_val_adj, avg_log2FC. "
                            f"Found: {reader.fieldnames}"
                        ),
                    }
                de_rows = list(reader)
        except (OSError, UnicodeDecodeError, csv.Error) as e:
            return {
                "status": "error",
                "content": f"Failed to read DE file '{de_rel}': {e}",
            }

        pb_sig: dict[str, float | None] = {}
        for r in pb_rows:
            fdr = _parse_float(r.get("FDR"))
            if fdr is not None and fdr < padj_f:
                gene = (r.get("gene") or "").strip()
                if gene and gene not in pb_sig:
                    pb_sig[gene] = _parse_float(r.get("logFC"))

        sc_sig: list[tuple[str, float]] = []
        for r in de_rows:
            pval = _parse_float(r.get("p_val_adj"))
            avg_lfc = _parse_float(r.get("avg_log2FC"))
            if pval is not None and avg_lfc is not None and pval < padj_f and abs(avg_lfc) > lfc_f:
                gene = (r.get("gene") or "").strip()
                if gene:
                    sc_sig.append((gene, avg_lfc))

        pb_hits = len(pb_sig)
        sc_hits = len(sc_sig)
        supported = 0
        concordant = 0
        for gene, avg_lfc in sc_sig:
            if gene in pb_sig:
                supported += 1
                pb_lfc_val = pb_sig[gene]
                if pb_lfc_val is not None and _sign(avg_lfc) == _sign(pb_lfc_val) and _sign(avg_lfc) != 0:
                    concordant += 1

        zero_pb = pb_hits == 0
        zero_sc = sc_hits == 0
        zero_hit = zero_pb or zero_sc
        if zero_pb and zero_sc:
            row_status = "zero_pb_and_sc_hits"
        elif zero_pb:
            row_status = "zero_pb_hits"
        elif zero_sc:
            row_status = "zero_sc_hits"
        else:
            row_status = "ok"

        if zero_pb:
            n_zero_pb += 1
        if zero_sc:
            n_zero_sc += 1
        if zero_hit:
            zero_hit_contrasts.append({
                "celltype": pb_ct,
                "contrast": contrast,
                "status": row_status,
            })

        support_pct = None if zero_hit else round(100.0 * supported / sc_hits, 1)
        pb_in_sc_pct = None if zero_pb else round(100.0 * supported / pb_hits, 1)
        concordance_pct = None if supported == 0 else round(100.0 * concordant / supported, 1)

        n_matched += 1
        total_pb_hits += pb_hits
        total_sc_hits += sc_hits
        total_supported += supported
        total_concordant += concordant

        rows.append({
            "celltype": pb_ct,
            "de_celltype": de_ct,
            "contrast": contrast,
            "pb_file": pb_rel,
            "de_file": de_rel,
            "status": row_status,
            "tested_genes": len(pb_rows),
            "pb_hits": pb_hits,
            "sc_hits": sc_hits,
            "supported": supported,
            "concordant": concordant,
            "support_pct": support_pct,
            "pb_in_sc_pct": pb_in_sc_pct,
            "concordance_pct": concordance_pct,
            "zero_hit": zero_hit,
        })

    totals = {
        "pb_hits": total_pb_hits,
        "sc_hits": total_sc_hits,
        "supported": total_supported,
        "concordant": total_concordant,
        "support_pct": (
            round(100.0 * total_supported / total_sc_hits, 1)
            if total_sc_hits > 0 and total_pb_hits > 0
            else None
        ),
        "concordance_pct": (
            round(100.0 * total_concordant / total_supported, 1)
            if total_supported > 0
            else None
        ),
    }

    out_csv = out_dir / "pseudobulk_support.csv"
    totals_json = out_dir / "pseudobulk_support_totals.json"
    if not out_csv.resolve().is_relative_to(out_resolved) or not totals_json.resolve().is_relative_to(out_resolved):
        return {
            "status": "error",
            "content": f"Output file in '{_PSEUDOBULK_DIR}' resolves outside the session directory.",
        }
    out_csv_rel = f"{_PSEUDOBULK_DIR}/pseudobulk_support.csv"
    totals_rel = f"{_PSEUDOBULK_DIR}/pseudobulk_support_totals.json"

    payload = {
        "output_path": out_csv_rel,
        "totals_path": totals_rel,
        "de_dir": de_rel_dir,
        "pseudobulk_dir": pb_rel_dir,
        "padj": padj_f,
        "lfc": lfc_f,
        "pb_lfc": 0.0,
        "n_rows": len(rows),
        "n_matched": n_matched,
        "n_missing_de": n_missing_de,
        "n_zero_hit": len(zero_hit_contrasts),
        "n_zero_pb_hits": n_zero_pb,
        "n_zero_sc_hits": n_zero_sc,
        "zero_hit_contrasts": zero_hit_contrasts,
        "totals": totals,
    }

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        with out_csv.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=_PSEUDOBULK_SUPPORT_COLUMNS)
            writer.writeheader()
            for row in rows:
                serial = {
                    k: (
                        "true" if v is True else "false" if v is False else "" if v is None else v
                    )
                    for k, v in row.items()
                }
                writer.writerow(serial)
        totals_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError as e:
        return {
            "status": "error",
            "content": f"Failed to write pseudobulk support outputs: {e}",
        }

    return {
        "status": "success",
        "content": {**payload, "rows": rows},
        "object_modified": False,
    }


# -- P1 DE summary, DE comparison, and marker-panel check tools -------------

_DE_REQUIRED_COLUMNS = {"gene", "avg_log2FC", "p_val_adj"}
_DE_OUTPUT_DIR = "differential-output"
_MARKER_PANEL_MAX_GENES = 200


def _validate_pos_int(value, name: str) -> tuple[int | None, str | None]:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None, f"`{name}` must be a positive integer."
    return value, None


def _resolve_session_file(
    wdir: Path, rel_path: str, name: str
) -> tuple[Path | None, str | None, str | None]:
    """Resolve a session-relative regular file and reject traversal/symlinks."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None, None, f"`{name}` must be a non-empty session-relative file path."
    if "\x00" in rel_path:
        return None, None, f"`{name}` cannot contain NUL bytes."
    raw = rel_path.strip().replace("\\", "/")
    candidate = Path(raw)
    if candidate.is_absolute() or re.match(r"^[A-Za-z]:", raw):
        return None, None, f"`{name}` must be session-relative, not an absolute path."
    if ".." in candidate.parts:
        return None, None, f"`{name}` must stay inside the session directory (no '..')."
    root = wdir.resolve()
    resolved = (root / candidate).resolve()
    if resolved == root or not resolved.is_relative_to(root):
        return None, None, f"`{name}` resolves outside the session directory."
    if not resolved.exists():
        rel_disp = PurePosixPath(raw).as_posix().lstrip("./")
        return None, None, f"File '{rel_disp}' does not exist in this session."
    try:
        st = resolved.stat()
    except OSError as e:
        return None, None, f"Could not inspect `{name}`: {e}"
    if not stat.S_ISREG(st.st_mode):
        rel_disp = resolved.relative_to(root).as_posix()
        return None, None, f"Path '{rel_disp}' is not a regular file."
    return resolved, resolved.relative_to(root).as_posix(), None


def _read_de_csv(
    path: Path, rel_posix: str, group_col: str, group: str
) -> tuple[list[dict] | None, list[str] | None, str | None]:
    """Read a DE CSV, validate required columns, and optionally filter by group."""
    try:
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            fieldnames = list(reader.fieldnames or [])
            missing = sorted(_DE_REQUIRED_COLUMNS - set(fieldnames))
            if missing:
                return None, None, (
                    f"DE file '{rel_posix}' is missing required column(s): "
                    f"{', '.join(missing)}. Found: {fieldnames}"
                )
            if group and group_col not in fieldnames:
                return None, None, (
                    f"Column '{group_col}' not found in '{rel_posix}'. "
                    f"Available columns: {fieldnames}"
                )
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        return None, None, f"Failed to read DE file '{rel_posix}': {e}"

    if group:
        rows = [r for r in rows if (r.get(group_col) or "").strip() == group]
    return rows, fieldnames, None


def _de_row_summary(row: dict, fieldnames: list[str], group_col: str) -> dict:
    out: dict[str, object] = {
        "gene": (row.get("gene") or "").strip(),
        "avg_log2FC": _parse_float(row.get("avg_log2FC")),
        "p_val_adj": _parse_float(row.get("p_val_adj")),
    }
    for col in ("p_val", "pct.1", "pct.2"):
        if col in fieldnames:
            out[col] = _parse_float(row.get(col))
    if group_col in fieldnames:
        out[group_col] = (row.get(group_col) or "").strip()
    return out


def _validate_plain_output_name(output_name: str) -> tuple[str | None, str | None]:
    if not isinstance(output_name, str) or not output_name.strip():
        return None, "`output_name` must be a plain filename without '/', '\\', '..', or '.'."
    raw = output_name.strip()
    if "\x00" in raw or "/" in raw or "\\" in raw or "." in raw:
        return None, "`output_name` must be a plain filename without '/', '\\', '..', or '.'."
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_")
    if not safe:
        return None, "`output_name` is empty after sanitization."
    return safe, None


def _write_csv_atomic(out_csv: Path, fieldnames: list[str], rows: list[dict]) -> None:
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{out_csv.name}.",
        suffix=".tmp",
        dir=out_csv.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(tmp_path, out_csv)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _summary_setup(qs2_file: Path) -> str:
    summary_r = Path(__file__).parent / "seurat" / "summary.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"
    return (
        f"source({_r_str(summary_r)})\n"
        f"source({_r_str(persist_r)})\n"
        f"smartcyto_register_qs2({_r_str(qs2_file)})\n"
        f"smartcyto_reload_seurat({_r_str(qs2_file)})\n"
    )


@mcp.tool()
@recorded_tool("summarise_de")
async def summarise_de(
    session_id: str = "",
    de_file: str = "differential-output/de.csv",
    padj: float = 0.05,
    lfc: float = 0.5,
    group: str = "",
    group_col: str = "Group",
    top_n: int = 10,
) -> dict:
    """Summarise a session DE CSV at custom thresholds without R or qs2.

    Reads a session-relative CSV containing ``gene``, ``avg_log2FC``, and
    ``p_val_adj`` directly in pure Python (no R daemon and no
    ``seurat_object.qs2`` required). When ``lfc == 0``, ``n_sig`` counts all
    rows with finite ``p_val_adj < padj``; when ``lfc > 0``, it additionally
    requires finite ``abs(avg_log2FC) > lfc``. ``n_up`` / ``n_down`` count
    significant rows with strictly positive / negative finite ``avg_log2FC``.

    Note: ``group_col`` defaults to ``"Group"`` (exact match); Seurat
    ``run_de`` CSVs use lowercase ``"group"`` so pass ``group_col="group"``
    when grouping or filtering those files.

    Args:
        session_id: Session ID provided in your task description.
        de_file: Session-relative DE CSV path (default
            ``differential-output/de.csv``).
        padj: Adjusted p-value cutoff in ``(0, 1]`` (default 0.05).
        lfc: Absolute ``avg_log2FC`` cutoff ``>= 0`` (default 0.5).
        group: Optional exact group label to filter rows by.
        group_col: Group column name (default ``"Group"``).
        top_n: Maximum rows to return in ``top_up`` and ``top_down`` (default 10).

    Returns:
        Dict with ``status``, ``object_modified`` (``False``), and ``content``
        containing ``de_file``, ``padj``, ``lfc``, ``group``, ``n_rows``,
        ``n_sig``, ``n_up``, ``n_down``, ``top_up``, ``top_down``,
        ``per_group_counts`` (``{}`` when ``group_col`` is absent), and
        ``zero_hit``.
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    padj_f, err = _validate_finite_float(padj, "padj", low=0.0, low_inclusive=False, high=1.0)
    if err:
        return {"status": "error", "content": err}
    lfc_f, err = _validate_finite_float(lfc, "lfc", low=0.0, low_inclusive=True)
    if err:
        return {"status": "error", "content": err}
    top_n_i, err = _validate_pos_int(top_n, "top_n")
    if err:
        return {"status": "error", "content": err}
    if not isinstance(group, str):
        return {"status": "error", "content": "`group` must be a string."}
    err = _validate_nonempty_str(group_col, "group_col")
    if err:
        return {"status": "error", "content": err}
    assert padj_f is not None and lfc_f is not None and top_n_i is not None

    group_val = group.strip()
    group_col_val = group_col.strip()
    wdir = await workdir(session_id)
    resolved, rel_posix, err = _resolve_session_file(wdir, de_file, "de_file")
    if err:
        return {"status": "error", "content": err}
    assert resolved is not None and rel_posix is not None

    rows, fieldnames, err = _read_de_csv(resolved, rel_posix, group_col_val, group_val)
    if err:
        return {"status": "error", "content": err}
    assert rows is not None and fieldnames is not None

    has_group_col = group_col_val in fieldnames
    n_sig = 0
    n_up = 0
    n_down = 0
    up_candidates: list[tuple[tuple[float, float, str], dict]] = []
    down_candidates: list[tuple[tuple[float, float, str], dict]] = []
    per_group: dict[str, dict[str, int]] = {}

    for row in rows:
        pval = _parse_float(row.get("p_val_adj"))
        lfc_val = _parse_float(row.get("avg_log2FC"))
        gene = (row.get("gene") or "").strip()

        if lfc_f == 0.0:
            is_sig = pval is not None and pval < padj_f
        else:
            is_sig = (
                pval is not None
                and lfc_val is not None
                and pval < padj_f
                and abs(lfc_val) > lfc_f
            )
        is_up = is_sig and lfc_val is not None and lfc_val > 0.0
        is_down = is_sig and lfc_val is not None and lfc_val < 0.0

        if is_sig:
            n_sig += 1
        if is_up:
            n_up += 1
            assert pval is not None and lfc_val is not None
            up_candidates.append(((pval, -lfc_val, gene), _de_row_summary(row, fieldnames, group_col_val)))
        elif is_down:
            n_down += 1
            assert pval is not None and lfc_val is not None
            down_candidates.append(((pval, lfc_val, gene), _de_row_summary(row, fieldnames, group_col_val)))

        if has_group_col:
            g_label = (row.get(group_col_val) or "").strip() or "NA"
            bucket = per_group.setdefault(
                g_label, {"n_rows": 0, "n_sig": 0, "n_up": 0, "n_down": 0}
            )
            bucket["n_rows"] += 1
            if is_sig:
                bucket["n_sig"] += 1
            if is_up:
                bucket["n_up"] += 1
            elif is_down:
                bucket["n_down"] += 1

    up_candidates.sort(key=lambda item: item[0])
    down_candidates.sort(key=lambda item: item[0])
    per_group_counts = dict(sorted(per_group.items())) if has_group_col else {}

    return {
        "status": "success",
        "object_modified": False,
        "content": {
            "de_file": rel_posix,
            "padj": padj_f,
            "lfc": lfc_f,
            "group": group_val,
            "n_rows": len(rows),
            "n_sig": n_sig,
            "n_up": n_up,
            "n_down": n_down,
            "top_up": [entry for _, entry in up_candidates[:top_n_i]],
            "top_down": [entry for _, entry in down_candidates[:top_n_i]],
            "per_group_counts": per_group_counts,
            "zero_hit": n_sig == 0,
        },
    }


def _select_sig_de_map(
    rows: list[dict], padj_f: float, lfc_f: float
) -> dict[str, tuple[float, float]]:
    """Map gene -> (avg_log2FC, p_val_adj) for significant DEGs (best row wins).

    Requires non-zero finite ``avg_log2FC`` strictly exceeding ``lfc_f`` so
    every significant gene has a well-defined direction (+1 or -1).
    """
    best: dict[str, tuple[float, float]] = {}
    for row in rows:
        gene = (row.get("gene") or "").strip()
        if not gene:
            continue
        pval = _parse_float(row.get("p_val_adj"))
        lfc_val = _parse_float(row.get("avg_log2FC"))
        if pval is None or lfc_val is None:
            continue
        if pval < padj_f and abs(lfc_val) > lfc_f:
            prev = best.get(gene)
            if prev is None or (pval, -abs(lfc_val)) < (prev[1], -abs(prev[0])):
                best[gene] = (lfc_val, pval)
    return best


@mcp.tool()
@recorded_tool("compare_de_sets")
async def compare_de_sets(
    session_id: str = "",
    de_file_a: str = "",
    de_file_b: str = "",
    padj: float = 0.05,
    lfc: float = 0.5,
    group_a: str = "",
    group_b: str = "",
    group_col: str = "Group",
    output_name: str = "",
    top_n: int = 25,
) -> dict:
    """Compare significant DEG sets and directions across two DE CSV files.

    Pure Python (no R daemon and no ``seurat_object.qs2`` required). Deduplicates
    repeated genes within each filtered set by keeping the lowest ``p_val_adj``
    (tie-broken by largest ``abs(avg_log2FC)``). Zero-hit contrasts set
    ``zero_hit=True`` and ``direction_concordance_pct=None`` when overlap is 0
    (and ``jaccard=None`` when union is 0) instead of reporting a false 0%.

    Args:
        session_id: Session ID provided in your task description.
        de_file_a: Session-relative path to the first DE CSV.
        de_file_b: Session-relative path to the second DE CSV.
        padj: Adjusted p-value cutoff in ``(0, 1]`` (default 0.05).
        lfc: Absolute ``avg_log2FC`` cutoff ``>= 0`` (default 0.5). Every
            retained DEG satisfies ``abs(avg_log2FC) > lfc`` so direction is
            always defined.
        group_a: Optional exact group label filter for ``de_file_a``.
        group_b: Optional exact group label filter for ``de_file_b``.
        group_col: Group column name (default ``"Group"``; pass ``"group"``
            for Seurat ``run_de`` CSVs).
        output_name: Optional plain name (no ``/``, ``\\``, ``..``, or ``.``)
            to write the full comparison CSV to
            ``differential-output/<safe_name>.csv``.
        top_n: Maximum genes returned per capped list (default 25).

    Returns:
        Dict with ``status``, ``object_modified`` (``False``), and ``content``
        carrying overlap/direction counts, ``jaccard``,
        ``direction_concordance_pct``, ``zero_hit``, ``zero_hit_reason``,
        capped gene lists, and session-relative ``output_path`` (or ``""``).
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    padj_f, err = _validate_finite_float(padj, "padj", low=0.0, low_inclusive=False, high=1.0)
    if err:
        return {"status": "error", "content": err}
    lfc_f, err = _validate_finite_float(lfc, "lfc", low=0.0, low_inclusive=True)
    if err:
        return {"status": "error", "content": err}
    top_n_i, err = _validate_pos_int(top_n, "top_n")
    if err:
        return {"status": "error", "content": err}
    if not isinstance(group_a, str) or not isinstance(group_b, str):
        return {"status": "error", "content": "`group_a` and `group_b` must be strings."}
    err = _validate_nonempty_str(group_col, "group_col")
    if err:
        return {"status": "error", "content": err}
    if not isinstance(output_name, str):
        return {"status": "error", "content": "`output_name` must be a string."}
    assert padj_f is not None and lfc_f is not None and top_n_i is not None

    safe_out_name = ""
    if output_name != "":
        safe_out, err = _validate_plain_output_name(output_name)
        if err:
            return {"status": "error", "content": err}
        assert safe_out is not None
        safe_out_name = safe_out

    group_col_val = group_col.strip()
    group_a_val = group_a.strip()
    group_b_val = group_b.strip()

    wdir = await workdir(session_id)
    wdir_root = wdir.resolve()
    path_a, rel_a, err = _resolve_session_file(wdir, de_file_a, "de_file_a")
    if err:
        return {"status": "error", "content": err}
    path_b, rel_b, err = _resolve_session_file(wdir, de_file_b, "de_file_b")
    if err:
        return {"status": "error", "content": err}
    assert path_a is not None and rel_a is not None and path_b is not None and rel_b is not None

    rows_a, _, err = _read_de_csv(path_a, rel_a, group_col_val, group_a_val)
    if err:
        return {"status": "error", "content": err}
    rows_b, _, err = _read_de_csv(path_b, rel_b, group_col_val, group_b_val)
    if err:
        return {"status": "error", "content": err}
    assert rows_a is not None and rows_b is not None

    sig_a = _select_sig_de_map(rows_a, padj_f, lfc_f)
    sig_b = _select_sig_de_map(rows_b, padj_f, lfc_f)

    shared_same: list[tuple[tuple[float, str], dict]] = []
    shared_opp: list[tuple[tuple[float, str], dict]] = []
    only_a: list[tuple[tuple[float, str], dict]] = []
    only_b: list[tuple[tuple[float, str], dict]] = []

    for gene, (lfc_a, padj_a) in sig_a.items():
        if gene in sig_b:
            lfc_b, padj_b = sig_b[gene]
            same = _sign(lfc_a) == _sign(lfc_b)
            rec = {
                "gene": gene,
                "status": "shared_same" if same else "shared_opposite",
                "log2FC_a": lfc_a,
                "padj_a": padj_a,
                "log2FC_b": lfc_b,
                "padj_b": padj_b,
            }
            sort_key = (min(padj_a, padj_b), gene)
            if same:
                shared_same.append((sort_key, rec))
            else:
                shared_opp.append((sort_key, rec))
        else:
            only_a.append((
                (padj_a, gene),
                {
                    "gene": gene,
                    "status": "only_a",
                    "log2FC_a": lfc_a,
                    "padj_a": padj_a,
                    "log2FC_b": "",
                    "padj_b": "",
                },
            ))

    for gene, (lfc_b, padj_b) in sig_b.items():
        if gene not in sig_a:
            only_b.append((
                (padj_b, gene),
                {
                    "gene": gene,
                    "status": "only_b",
                    "log2FC_a": "",
                    "padj_a": "",
                    "log2FC_b": lfc_b,
                    "padj_b": padj_b,
                },
            ))

    shared_same.sort(key=lambda item: item[0])
    shared_opp.sort(key=lambda item: item[0])
    only_a.sort(key=lambda item: item[0])
    only_b.sort(key=lambda item: item[0])

    n_sig_a = len(sig_a)
    n_sig_b = len(sig_b)
    n_same = len(shared_same)
    n_opp = len(shared_opp)
    n_overlap = n_same + n_opp
    n_only_a = len(only_a)
    n_only_b = len(only_b)
    n_union = n_overlap + n_only_a + n_only_b

    zero_a = n_sig_a == 0
    zero_b = n_sig_b == 0
    zero_hit = zero_a or zero_b
    if zero_a and zero_b:
        zero_hit_reason = "zero_both_hits"
    elif zero_a:
        zero_hit_reason = "zero_a_hits"
    elif zero_b:
        zero_hit_reason = "zero_b_hits"
    else:
        zero_hit_reason = ""

    jaccard = None if n_union == 0 else n_overlap / n_union
    direction_concordance_pct = (
        None if n_overlap == 0 else round(100.0 * n_same / n_overlap, 1)
    )

    output_path = ""
    if safe_out_name:
        out_dir = (wdir_root / _DE_OUTPUT_DIR).resolve()
        if out_dir == wdir_root or not out_dir.is_relative_to(wdir_root):
            return {
                "status": "error",
                "content": f"Output directory '{_DE_OUTPUT_DIR}' resolves outside the session directory.",
            }
        fname = f"{safe_out_name}.csv"
        out_csv = (out_dir / fname).resolve()
        if not out_csv.is_relative_to(out_dir):
            return {
                "status": "error",
                "content": f"Output file '{_DE_OUTPUT_DIR}/{fname}' resolves outside '{_DE_OUTPUT_DIR}'.",
            }
        all_rows = (
            [r for _, r in shared_same]
            + [r for _, r in shared_opp]
            + [r for _, r in only_a]
            + [r for _, r in only_b]
        )
        try:
            _write_csv_atomic(
                out_csv,
                ["gene", "status", "log2FC_a", "padj_a", "log2FC_b", "padj_b"],
                all_rows,
            )
        except OSError as e:
            return {
                "status": "error",
                "content": f"Failed to write comparison CSV: {e}",
            }
        output_path = f"{_DE_OUTPUT_DIR}/{fname}"

    return {
        "status": "success",
        "object_modified": False,
        "content": {
            "de_file_a": rel_a,
            "de_file_b": rel_b,
            "group_a": group_a_val,
            "group_b": group_b_val,
            "padj": padj_f,
            "lfc": lfc_f,
            "n_sig_a": n_sig_a,
            "n_sig_b": n_sig_b,
            "n_overlap": n_overlap,
            "n_same_direction": n_same,
            "n_opposite_direction": n_opp,
            "n_only_a": n_only_a,
            "n_only_b": n_only_b,
            "jaccard": jaccard,
            "direction_concordance_pct": direction_concordance_pct,
            "zero_hit": zero_hit,
            "zero_hit_reason": zero_hit_reason,
            "shared_same_genes": [r["gene"] for _, r in shared_same[:top_n_i]],
            "shared_opposite_genes": [r["gene"] for _, r in shared_opp[:top_n_i]],
            "only_a_genes": [r["gene"] for _, r in only_a[:top_n_i]],
            "only_b_genes": [r["gene"] for _, r in only_b[:top_n_i]],
            "output_path": output_path,
        },
    }


@mcp.tool()
@recorded_tool("check_marker_panel")
async def check_marker_panel(
    session_id: str = "",
    genes: str = "[]",
    group_by: str = "seurat_clusters",
    assay: str = "RNA",
    layer: str = "data",
    min_expr: float = 0.0,
) -> dict:
    """Compute per-group detection percent and mean expression for marker genes.

    Read-only sparse summary on the session's Seurat object (never modifies
    ``.GlobalEnv$seurat_obj`` or ``seurat_object.qs2``). Handles split Assay5
    layers (e.g. ``data.1`` / ``data.2``) by joining on a local copy only.

    Args:
        session_id: Session ID provided in your task description.
        genes: Non-empty JSON array of gene symbols (at most 200 entries).
        group_by: Metadata column defining groups (default ``seurat_clusters``).
        assay: Seurat assay name (default ``RNA``).
        layer: Assay layer name (default ``data``).
        min_expr: Expression threshold ``>= 0`` for detection (default ``0.0``).

    Returns:
        Dict with ``status``, ``object_modified`` (``False``), and ``content``
        carrying ``group_by``, ``assay``, ``layer``, ``min_expr``,
        ``genes_present``, ``missing_genes``, ``groups``, ``n_cells_by_group``,
        and ``stats`` (``gene``, ``group``, ``n_cells``, ``n_expressing``,
        ``pct_expressed`` on 0–100 scale, ``mean_expr``, and ``mean_expr_pos``).
    """
    if not session_id:
        return {
            "status": "error",
            "content": "`session_id` is required. It was provided in your task description.",
        }
    for name, val in (
        ("group_by", group_by),
        ("assay", assay),
        ("layer", layer),
    ):
        err = _validate_nonempty_str(val, name)
        if err:
            return {"status": "error", "content": err}
    min_expr_f, err = _validate_finite_float(min_expr, "min_expr", low=0.0, low_inclusive=True)
    if err:
        return {"status": "error", "content": err}
    if not isinstance(genes, str) or not genes.strip():
        return {"status": "error", "content": "`genes` must be a non-empty JSON array of strings."}
    try:
        parsed_genes = json.loads(genes)
    except json.JSONDecodeError as e:
        return {"status": "error", "content": f"`genes` must be valid JSON. {e}"}
    if not isinstance(parsed_genes, list) or not parsed_genes:
        return {"status": "error", "content": "`genes` must be a non-empty JSON array of strings."}
    if len(parsed_genes) > _MARKER_PANEL_MAX_GENES:
        return {
            "status": "error",
            "content": f"`genes` supports at most {_MARKER_PANEL_MAX_GENES} genes per call.",
        }
    if not all(isinstance(g, str) and g.strip() for g in parsed_genes):
        return {"status": "error", "content": "`genes` must contain only non-empty strings."}
    deduped_genes = list(dict.fromkeys(g.strip() for g in parsed_genes))

    wdir = await workdir(session_id)
    qs2_file = active_qs2_path(wdir)
    if not qs2_file.exists():
        return _no_seurat_object(session_id, "check_marker_panel")

    res_var = f".smartcyto_marker_panel_res_{uuid.uuid4().hex[:12]}"
    call = ",\n    ".join([
        "object = seurat_obj",
        f"genes_json = {_r_str(json.dumps(deduped_genes))}",
        f"group_by = {_r_str(group_by.strip())}",
        f"assay = {_r_str(assay.strip())}",
        f"layer = {_r_str(layer.strip())}",
        f"min_expr = {_r_lit(min_expr_f)}",
    ])
    code = f"{res_var} <- smartcyto_check_marker_panel(\n    {call}\n)\n"

    try:
        await call_rfunction(
            rfunction=".setup",
            args={"code": code},
            tag="seurat_analysis",
            setup=_summary_setup(qs2_file),
            force_setup=True,
            session_id=session_id,
            _timeout=600,
        )
        result = await call_rfunction(
            rfunction="identity",
            args={"x": _read_scratch(res_var)},
            tag="seurat_analysis",
            session_id=session_id,
        )
    except Exception as e:
        return _stage_error("check_marker_panel", e)

    if isinstance(result, dict):
        for key in ("genes_present", "missing_genes", "groups"):
            val = result.get(key)
            if isinstance(val, str):
                result[key] = [val]
            elif val is None:
                result[key] = []
        if result.get("n_cells_by_group") == []:
            result["n_cells_by_group"] = {}
        if result.get("stats") is None:
            result["stats"] = []

    return {
        "status": "success",
        "content": result,
        "object_modified": False,
    }


if __name__ == "__main__":
    http.run(mcp)
