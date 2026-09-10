"""Tests for LLM cell-type annotation: the prompt builder, the assignment
validation, and the R round trip (markers → cell types → autosaved column).

The prompt builder and the input validation are pure Python; the round trip
needs R + Seurat + biopipen.utils, like the rest of the R-backed suite.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server.seurat_prep import (
    HALLUCINATION_NOTE,
    build_celltype_prompt,
    get_cluster_markers,
    set_cell_types,
)
from src.mcp_server.utils import call_rfunction, workdir

CELLTYPE_R = Path(__file__).parent.parent / "seurat" / "celltype.R"
PERSIST_R = Path(__file__).parent.parent / "seurat" / "seurat_persist.R"

# Applied per-test rather than via pytestmark: the prompt-builder and
# reference-wording tests are synchronous pure-Python checks.
asyncio_test = pytest.mark.asyncio

# A 3-cluster toy object: cluster k is driven by genes 3k+1..3k+3, so every
# cluster has three unambiguous positive markers.
TOY_OBJECT_R = """
set.seed(1)
counts <- matrix(
  rpois(30 * 60, 1), nrow = 30, ncol = 60,
  dimnames = list(paste0('g', 1:30), paste0('c', 1:60))
)
grp <- rep(0:2, each = 20)
for (k in 0:2) {
  cells <- which(grp == k)
  genes <- (k * 3 + 1):(k * 3 + 3)
  counts[genes, cells] <- counts[genes, cells] + 30
}
seurat_obj <- Seurat::CreateSeuratObject(counts)
seurat_obj <- Seurat::NormalizeData(seurat_obj, verbose = FALSE)
seurat_obj$seurat_clusters <- factor(grp)
"""


@pytest.fixture(scope="module", autouse=True)
def seurat_available():
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")
    result = subprocess.run(
        ["Rscript", "-e",
         "library(Seurat); library(biopipen.utils); library(jsonlite)"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        pytest.skip(
            "Seurat/biopipen.utils not installed: " + result.stderr.strip()[-300:]
        )


# ---------------------------------------------------------------------------
# Prompt builder (pure Python)
# ---------------------------------------------------------------------------

CLUSTERS = [
    {"cluster": "0", "genes": ["CD3D", "CD3E", "IL7R"], "n_cells": 20},
    {"cluster": "1", "genes": ["MS4A1", "CD79A"], "n_cells": 15},
    {"cluster": "2", "genes": ["LYZ"], "n_cells": 5},
]


def test_prompt_matches_the_reference_shape():
    prompt = build_celltype_prompt("human PBMC", CLUSTERS)

    assert prompt == (
        "Identify cell types of human PBMC cells using the following markers, "
        "one row per cell type:\n"
        "0:CD3D,CD3E,IL7R\n"
        "1:MS4A1,CD79A\n"
        "2:LYZ\n"
        "Reply with exactly 3 lines, one line per row above and in the same "
        "order. Mixtures of cell types are allowed. Plain names only - no "
        "numbering, no bullets, no preamble, no explanations, no blank lines, "
        "no code fences."
    )


def test_prompt_rows_follow_cluster_order():
    """One row per cluster, in the order given — the answer's lines line up."""
    prompt = build_celltype_prompt("liver", CLUSTERS)
    rows = prompt.split("\n")[1:4]
    assert rows == ["0:CD3D,CD3E,IL7R", "1:MS4A1,CD79A", "2:LYZ"]


def test_prompt_without_tissue_does_not_invent_one():
    prompt = build_celltype_prompt("", CLUSTERS)
    assert "the tissue the user is working on" in prompt
    assert prompt.startswith("Identify cell types of the tissue the user")


def test_prompt_single_gene_cluster_is_not_split_into_characters():
    """A one-marker cluster arrives as a bare string (jsonlite auto_unbox)."""
    prompt = build_celltype_prompt("blood", [{"cluster": "7", "genes": "CD3D"}])
    assert "7:CD3D\n" in prompt
    assert "Reply with exactly 1 lines" in prompt


def test_prompt_scales_with_cluster_count():
    many = [{"cluster": str(i), "genes": ["G1", "G2"]} for i in range(12)]
    prompt = build_celltype_prompt("kidney", many)
    assert "Reply with exactly 12 lines" in prompt
    assert len(prompt.split("\n")[1:13]) == 12


def test_hallucination_note_is_the_reference_wording():
    assert HALLUCINATION_NOTE == (
        "It is always recommended to check the results returned by the model "
        "in case of AI hallucination, before going to downstream analysis."
    )


# ---------------------------------------------------------------------------
# Assignment validation (pure Python — fails before any daemon call)
# ---------------------------------------------------------------------------


@asyncio_test
async def test_assignments_rejects_bad_json(session_id):
    result = await set_cell_types(session_id=session_id, assignments="{not json")
    assert result["status"] == "error"
    assert "must be valid JSON" in result["content"]


@asyncio_test
async def test_assignments_rejects_non_object_json(session_id):
    result = await set_cell_types(session_id=session_id, assignments='["0"]')
    assert result["status"] == "error"
    assert "must be a JSON object" in result["content"]


@asyncio_test
async def test_assignments_rejects_empty_object(session_id):
    result = await set_cell_types(session_id=session_id, assignments="{}")
    assert result["status"] == "error"
    assert "is empty" in result["content"]


@asyncio_test
async def test_assignments_rejects_non_string_values(session_id):
    result = await set_cell_types(
        session_id=session_id, assignments='{"0": 3, "1": "B cells"}'
    )
    assert result["status"] == "error"
    assert "'0': 3" in result["content"]
    assert "non-empty string" in result["content"]


@asyncio_test
async def test_assignments_rejects_blank_values(session_id):
    result = await set_cell_types(session_id=session_id, assignments='{"0": "  "}')
    assert result["status"] == "error"
    assert "Use 'Unknown'" in result["content"]


@asyncio_test
async def test_session_id_is_required():
    assert (await get_cluster_markers())["status"] == "error"
    assert (await set_cell_types())["status"] == "error"


@asyncio_test
async def test_annotation_tools_error_without_a_persisted_object(session_id):
    """Both tools refuse early, pointing at the load step — no daemon spawned."""
    markers = await get_cluster_markers(session_id=session_id)
    assert markers["status"] == "error"
    assert "No seurat_object.qs2" in markers["content"]

    writing = await set_cell_types(
        session_id=session_id, assignments='{"0": "T cells"}'
    )
    assert writing["status"] == "error"
    assert "No seurat_object.qs2" in writing["content"]


# ---------------------------------------------------------------------------
# Round trip against a real (toy) object
# ---------------------------------------------------------------------------


async def _seed_toy_object(session_id) -> Path:
    """Build the 3-cluster toy object as the daemon's resident seurat_obj."""
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    setup = (
        f"source('{CELLTYPE_R}')\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"{TOY_OBJECT_R}"
        # The tools require a persisted object, exactly like run_seurat_prep
        # does — persist it as a real prep would, so the tests exercise the
        # reload path the tools actually take.
        f"smartcyto_save_seurat('{qs2_file}', stage = 'prepared')\n"
    )
    await call_rfunction(
        rfunction=".setup",
        args={"code": setup},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )
    return qs2_file


@asyncio_test
async def test_get_cluster_markers_returns_genes_per_cluster(session_id):
    await _seed_toy_object(session_id)
    result = await get_cluster_markers(session_id=session_id, tissue="human blood")

    assert result["status"] == "success", result
    content = result["content"]
    assert content["n_clusters"] == 3
    # Cluster order follows the object's metadata, not FindAllMarkers' — the
    # prompt rows and the answer lines must line up with it.
    assert sorted(c["cluster"] for c in content["clusters"]) == ["0", "1", "2"]
    for cluster in content["clusters"]:
        assert cluster["n_cells"] == 20
        assert len(cluster["genes"]) >= 1
        # The markers behind the row carry the stats, not just gene names
        assert set(cluster["markers"][0]) == {
            "gene", "avg_log2FC", "pct.1", "pct.2", "p_val_adj"
        }

    # The prompt was built from those rows and states the same count
    assert "Reply with exactly 3 lines" in content["prompt"]
    assert "human blood" in content["prompt"]
    for cluster in content["clusters"]:
        assert f"{cluster['cluster']}:{','.join(cluster['genes'])}" in content["prompt"]

    # The full marker table reached disk
    csv = Path(content["marker_table_path"])
    assert csv.exists() and csv.stat().st_size > 0
    assert csv.name == "cluster_markers.csv"


@asyncio_test
async def test_round_trip_writes_celltype_and_autosaves(session_id):
    qs2_file = await _seed_toy_object(session_id)
    await get_cluster_markers(session_id=session_id, tissue="human blood")

    result = await set_cell_types(
        session_id=session_id,
        assignments='{"0": "T cells", "1": "B cells", "2": "Monocytes"}',
        tissue="human blood",
    )

    assert result["status"] == "success", result
    # The write is a modification, reported like call_seurat_function does
    assert result["object_modified"] is True
    assert result["persisted"] is True, result
    assert result["content"]["column"] == "celltype"
    assert result["content"]["n_cells"] == 60
    assert result["content"]["by_celltype"] == {
        "T cells": 20, "B cells": 20, "Monocytes": 20
    }
    assert result["content"]["unmapped"] == []
    assert result["content"]["levels_not_in_mapping"] == []

    # The annotated object on disk really carries the column — reload it from
    # the qs2 file rather than trusting the in-memory copy.
    probe = await call_rfunction(
        rfunction=".setup",
        args={"code": (
            f"probe <- biopipen.utils::load_obj('{qs2_file}', type = 'qs2')\n"
            "probe_types <- "
            "as.list(table(as.character(probe$celltype)))\n"
            "probe_levels <- as.list(levels(probe$celltype))\n"
            "rm(probe)"
        )},
        tag="seurat_analysis",
        setup="",
        force_setup=False,
        session_id=session_id,
    )
    assert probe is None  # .setup returns nothing

    # The annotated object reached disk, with the stage and celltype recorded
    assert qs2_file.exists()
    sidecar = json.loads(qs2_file.with_suffix(".json").read_text())
    assert sidecar["stage"] == "modified"
    assert sidecar["has_celltype"] is True
    assert sidecar["n_celltypes"] == 3

    # The mapping is recorded for audit
    audit = json.loads(((await workdir(session_id)) / "cell_types.json").read_text())
    assert audit["tissue"] == "human blood"
    assert audit["assignments"]["2"] == "Monocytes"
    assert "T" in audit["updated_at"]  # ISO-8601

    # The reloaded column counts match what the tool reported — the write went
    # through the object, not just into the summary.
    read_back = await call_rfunction(
        rfunction="identity",
        args={"x": "r:probe_types"},
        tag="seurat_analysis",
        session_id=session_id,
    )
    assert read_back == {"T cells": 20, "B cells": 20, "Monocytes": 20}

    # The factor's levels are the cell types present, not the cluster ids —
    # a leftover "0"/"1"/"2" level would plot as an empty category.
    probe_levels = await call_rfunction(
        rfunction="identity",
        args={"x": "r:probe_levels"},
        tag="seurat_analysis",
        session_id=session_id,
    )
    assert sorted(probe_levels) == ["B cells", "Monocytes", "T cells"]


@asyncio_test
async def test_unmapped_cluster_becomes_unknown(session_id):
    await _seed_toy_object(session_id)
    result = await set_cell_types(
        session_id=session_id, assignments='{"0": "T cells"}'
    )

    assert result["status"] == "success", result
    assert result["content"]["unmapped"] == ["1", "2"]
    assert result["content"]["levels_not_in_mapping"] == ["1", "2"]
    assert result["content"]["by_celltype"] == {
        "T cells": 20, "Unknown": 40
    }


@asyncio_test
async def test_unknown_cluster_is_reported_with_valid_levels(session_id):
    await _seed_toy_object(session_id)
    result = await set_cell_types(
        session_id=session_id, assignments='{"0": "T cells", "9": "B cells"}'
    )

    assert result["status"] == "error"
    assert "Unknown cluster(s) in the mapping: 9" in result["content"]
    assert "0, 1, 2" in result["content"]


@asyncio_test
async def test_duplicate_cluster_keeps_the_first_assignment(session_id):
    """The R guard, reached directly: a JSON object cannot carry a repeated
    key (``json.loads`` keeps the last), but the R helper's contract accepts
    parallel vectors and must survive one."""
    qs2_file = await _seed_toy_object(session_id)
    setup = (
        f"source('{CELLTYPE_R}')\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
    )
    await call_rfunction(
        rfunction="smartcyto_set_cell_types",
        args={
            "object": "r:seurat_obj",
            "clusters": ["0", "0"],
            "celltypes": ["T cells", "B cells"],
        },
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )
    summary = await call_rfunction(
        rfunction="smartcyto_celltype_result",
        args={},
        tag="seurat_analysis",
        session_id=session_id,
    )

    assert summary["duplicated_clusters"] == ["0"]
    # The first assignment wins; clusters 1 and 2 fall to Unknown.
    assert summary["by_celltype"]["T cells"] == 20
    assert summary["by_celltype"]["Unknown"] == 40


@asyncio_test
async def test_markers_error_on_an_unclustered_object(session_id):
    """A missing group-by column is a clean error listing what is available."""
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    setup = (
        f"source('{CELLTYPE_R}')\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        "seurat_obj <- Seurat::CreateSeuratObject(matrix(1:12, nrow = 4,"
        " dimnames = list(paste0('g', 1:4), paste0('c', 1:3))))\n"
        f"biopipen.utils::save_obj(seurat_obj, '{qs2_file}', type = 'qs2')\n"
    )
    await call_rfunction(
        rfunction=".setup",
        args={"code": setup},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )

    result = await get_cluster_markers(session_id=session_id)

    assert result["status"] == "error"
    assert "not found in the object metadata" in result["content"]
    assert "nCount_RNA" in result["content"]  # the available columns are listed


@asyncio_test
async def test_no_positive_markers_returns_no_prompt(session_id):
    """One cluster has nothing to compare against — no markers, no prompt.

    The tool must say so rather than hand the agent an empty prompt to
    answer, and must not send it to set_cell_types.
    """
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    setup = (
        f"source('{CELLTYPE_R}')\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        "seurat_obj <- Seurat::CreateSeuratObject("
        "matrix(rpois(20 * 30, 5), nrow = 20, ncol = 30,"
        " dimnames = list(paste0('g', 1:20), paste0('c', 1:30))))\n"
        "seurat_obj <- Seurat::NormalizeData(seurat_obj, verbose = FALSE)\n"
        "seurat_obj$seurat_clusters <- factor(rep(0, 30))\n"
        f"smartcyto_save_seurat('{qs2_file}', stage = 'prepared')\n"
    )
    await call_rfunction(
        rfunction=".setup",
        args={"code": setup},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )

    result = await get_cluster_markers(session_id=session_id)

    assert result["status"] == "success", result
    assert result["content"]["prompt"] == ""
    assert result["content"]["clusters"] == []
    assert result["content"]["n_clusters"] == 0
    assert "No positive markers" in result["content"]["message"]
    assert "do not call set_cell_types" in result["content"]["instructions"]
