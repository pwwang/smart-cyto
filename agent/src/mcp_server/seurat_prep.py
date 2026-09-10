"""
MCP server for the seurat_prep_agent async subagent.

Provides four tools:
- ``get_seurat_prep_args`` — run_seurat_prep parameter documentation
- ``run_seurat_prep`` — unsupervised clustering (NormalizeData → … →
  FindClusters → RunUMAP) on the session's Seurat object
- ``get_cluster_markers`` — each cluster's positive markers, plus a
  ready-to-answer prompt for the calling agent's own LLM
- ``set_cell_types`` — write the agent's cluster → cell-type mapping into the
  object as a ``celltype`` metadata column

The tools live on their own server so the main agent physically cannot call
them directly — it must delegate clustering to the seurat_prep_agent async
subagent. The prep runs on the shared ``seurat_analysis`` R daemon and
overwrites the session's ``seurat_object.qs2`` when done, so every agent's
R session reloads the clustered object on its next call.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from src.mcp_server.param_guard import check_or_reject
from src.mcp_server.utils import call_rfunction, workdir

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
    "SmartCyto Tools for the seurat_prep_agent",
    mount_path="/seurat_prep",
)


@mcp.tool()
def get_seurat_prep_args() -> str:
    """Get the documentation for the Seurat prep (unsupervised clustering) arguments.

    Always call this BEFORE ``run_seurat_prep`` to discover what clustering
    parameters are available.

    Returns:
        Full documentation of all arguments accepted by
        ``smartcyto_seurat_prep()``.
    """
    docfile = Path(__file__).parent / "seurat" / "SeuratPrep.md"
    if not docfile.exists():
        return "Documentation for SeuratPrep not found."
    return docfile.read_text()


@mcp.tool()
async def run_seurat_prep(
    session_id: str = "",
    params: str = "{}",
) -> dict:
    """Run unsupervised clustering on the session's Seurat object.

    Runs the standard clustering workflow (NormalizeData →
    FindVariableFeatures → ScaleData → RunPCA → FindNeighbors →
    FindClusters, one pass per resolution → RunUMAP) on the session's Seurat
    object, then overwrites ``seurat_object.qs2`` with the clustered object so
    every agent's R session reloads it automatically. The object carries the
    ``umap`` reduction afterwards, ready for plotting.

    **IMPORTANT:** Call ``get_seurat_prep_args`` FIRST to see the full list
    of available parameters. Requires a persisted Seurat object — delegate
    the ``seurat_qc_agent`` (load_seurat) first if ``seurat_object.qs2``
    does not exist yet.

    Args:
        session_id: Session ID provided in your task description.
            Required to locate the session's working directory.
        params: JSON string of keyword arguments forwarded to
            ``smartcyto_seurat_prep()``. Use ``get_seurat_prep_args``
            to discover valid argument names and their meanings.
            Common example: ``{"resolutions": [0.5, 1]}``

    Returns:
        Dict with status and content keys.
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

    # `smartcyto_seurat_prep` takes `...`, so a misspelled argument would be
    # accepted and ignored (a `resolution` instead of `resolutions` would
    # silently cluster at the default). Check the keys against its doc before
    # the injections below, which are the tool's own.
    rejection, guard_warnings = check_or_reject("seurat", "SeuratPrep", r_args)
    if rejection:
        return rejection

    # The prep needs a persisted Seurat object to build on
    wdir = await workdir(session_id)
    qs2_file = wdir / "seurat_object.qs2"
    if not qs2_file.exists():
        return {
            "status": "error",
            "content": (
                f"No seurat_object.qs2 found for session '{session_id}'. "
                "Run the seurat_qc_agent (load_seurat) first — prep builds "
                "on the QC'd, persisted Seurat object. If load_seurat "
                "already ran successfully, its qs2 save failed (check the "
                "loading task's note and `persisted` field) — re-run "
                "load_seurat to retry the save."
            ),
        }

    prep_r = Path(__file__).parent / "seurat" / "prep.R"
    persist_r = Path(__file__).parent / "seurat" / "seurat_persist.R"

    # The persisted Seurat object is the primary input; qs2_file tells the
    # function where to write the clustered object.
    r_args["object"] = "r:seurat_obj"
    r_args["qs2_file"] = str(qs2_file)

    # Reload the persisted object before clustering (mtime-guarded), then
    # run the prep. Same seurat_analysis daemon as load_seurat / analysis.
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
            _timeout=1800,  # 30 min — full clustering pipeline on large data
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
            "seurat_qc_agent (load_seurat) first, then run the clustering "
            "step (run_seurat_prep) so the object has clusters to annotate."
        ),
    }


@mcp.tool()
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
    minutes. Requires a clustered object (run ``run_seurat_prep`` first).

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
    qs2_file = wdir / "seurat_object.qs2"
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
    qs2_file = wdir / "seurat_object.qs2"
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

    return {
        "status": "success",
        "content": summary,
        "object_modified": True,
        "persisted": bool(result.get("persisted")),
        "note": result.get("message", ""),
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
