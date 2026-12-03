"""Tests for the prep / clustering split.

Preparation is one-shot and stops at PCA (``run_seurat_prep``); clustering is
a separate, re-runnable call (``run_seurat_clustering``) and it is the stage
that adds the UMAP embedding — plotting tools default to ``reduction =
"umap"``, so an object without one is not ready to explore.
Needs R + Seurat, like the rest of the R-backed suite.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server.seurat_prep import run_seurat_clustering, run_seurat_prep
from src.mcp_server.utils import call_rfunction, workdir

# Applied per-test rather than via pytestmark: the early-return tests are
# synchronous pure-Python checks.
asyncio_test = pytest.mark.asyncio

# A two-cluster toy object, just big enough for RunPCA/RunUMAP: clusters are
# driven by two disjoint gene blocks so the structure is real.
TOY_OBJECT_R = """
set.seed(1)
counts <- matrix(
  rpois(40 * 60, 1), nrow = 40, ncol = 60,
  dimnames = list(paste0('g', 1:40), paste0('c', 1:60))
)
grp <- rep(0:1, each = 30)
for (k in 0:1) {
  cells <- which(grp == k)
  genes <- (k * 5 + 1):(k * 5 + 5)
  counts[genes, cells] <- counts[genes, cells] + 30
}
seurat_obj <- Seurat::CreateSeuratObject(counts)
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


async def _seed_toy_object(session_id) -> Path:
    """Persist a toy object the way load_seurat would, for prep to build on."""
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    setup = (
        f"{TOY_OBJECT_R}"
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
    return qs2_file


async def _probe_persisted(session_id, qs2_file: Path, code: str):
    """Run `code` against the qs2 file on disk, leaving its value in `probe`.

    Reads the persisted object rather than the daemon's in-memory copy, so a
    passing check means the embedding survived the save/load round trip.
    """
    await call_rfunction(
        rfunction=".setup",
        args={"code": (
            f"probe_obj <- biopipen.utils::load_obj('{qs2_file}', type = 'qs2')\n"
            f"{code}\n"
            "rm(probe_obj)\n"
        )},
        tag="seurat_analysis",
        force_setup=False,
        session_id=session_id,
    )
    return await call_rfunction(
        rfunction="identity",
        args={"x": "r:probe"},
        tag="seurat_analysis",
        session_id=session_id,
    )


def _sidecar(qs2_file: Path) -> dict:
    return json.loads(qs2_file.with_suffix(".json").read_text())


# ---------------------------------------------------------------------------
# Argument handling (pure Python — fails before any daemon call)
# ---------------------------------------------------------------------------


@asyncio_test
async def test_session_id_is_required():
    assert (await run_seurat_prep())["status"] == "error"
    assert (await run_seurat_clustering())["status"] == "error"


@asyncio_test
async def test_prep_errors_without_a_persisted_object(session_id):
    """Refuses early, pointing at the load step — no daemon spawned."""
    result = await run_seurat_prep(session_id=session_id)
    assert result["status"] == "error"
    assert "No seurat_object.qs2" in result["content"]


@asyncio_test
async def test_clustering_errors_without_a_persisted_object(session_id):
    """Clustering names the whole chain it depends on: load, then prep."""
    result = await run_seurat_clustering(session_id=session_id)
    assert result["status"] == "error"
    assert "No seurat_object.qs2" in result["content"]
    assert "run_seurat_prep" in result["content"]


@asyncio_test
async def test_bad_params_are_rejected(session_id):
    for tool in (run_seurat_prep, run_seurat_clustering):
        result = await tool(session_id=session_id, params="{not json")
        assert result["status"] == "error"
        assert "must be valid JSON" in result["content"]


# ---------------------------------------------------------------------------
# The two stages, against a real (toy) object
# ---------------------------------------------------------------------------


@asyncio_test
async def test_prep_stops_at_pca_and_clustering_adds_the_umap(session_id):
    """The split, end to end: pca after prep, pca + umap + clusters after."""
    qs2_file = await _seed_toy_object(session_id)

    prepped = await run_seurat_prep(session_id=session_id, params='{"npcs": 30}')
    assert prepped["status"] == "success", prepped
    assert prepped["content"]["npcs"] == 30
    assert prepped["content"]["reductions"] == ["pca"]

    sidecar = _sidecar(qs2_file)
    assert sidecar["stage"] == "prepared"
    assert sidecar["reductions"] == ["pca"]
    # The prep really stopped before clustering: nothing to cluster on yet.
    assert sidecar["has_clusters"] is False
    assert await _probe_persisted(
        session_id, qs2_file, "probe <- as.list(Seurat::Reductions(probe_obj))"
    ) == ["pca"]

    clustered = await run_seurat_clustering(session_id=session_id)
    assert clustered["status"] == "success", clustered
    assert clustered["content"]["0.5"]["n_clusters"] >= 2
    assert sum(clustered["content"]["0.5"]["cells_per_cluster"]) == 60

    sidecar = _sidecar(qs2_file)
    assert sidecar["stage"] == "prepared"
    assert "umap" in sidecar["reductions"]
    assert sidecar["has_clusters"] is True

    # ...and it is really queryable in the persisted object, not just recorded
    assert await _probe_persisted(
        session_id, qs2_file, "probe <- as.list(Seurat::Reductions(probe_obj))"
    ) == ["pca", "umap"]

    # The embedding has one coordinate pair per cell — a reduction name with
    # nothing behind it would satisfy the checks above and still break plots.
    assert await _probe_persisted(
        session_id, qs2_file,
        "probe <- nrow(Seurat::Embeddings(probe_obj, 'umap'))",
    ) == 60


@asyncio_test
async def test_run_umap_false_skips_the_embedding(session_id):
    """Skipping it must leave no `umap` reduction, in memory or on disk."""
    qs2_file = await _seed_toy_object(session_id)
    await run_seurat_prep(session_id=session_id)

    result = await run_seurat_clustering(
        session_id=session_id, params='{"run_umap": false}'
    )

    assert result["status"] == "success", result
    assert result["content"]["0.5"]["n_clusters"] >= 2

    assert "umap" not in _sidecar(qs2_file)["reductions"]
    reductions = await _probe_persisted(
        session_id, qs2_file, "probe <- as.list(Seurat::Reductions(probe_obj))"
    )
    assert "umap" not in reductions
    assert "pca" in reductions  # the rest of the pipeline still ran


async def _seed_qc_marked_object(session_id) -> Path:
    """The toy object with a `.QC` column marking cells c1-c10 as failing —
    the state `run_qc` leaves behind (load keeps every cell)."""
    qs2_file = await workdir(session_id) / "seurat_object.qs2"
    setup = (
        f"{TOY_OBJECT_R}"
        "seurat_obj$.QC <- !colnames(seurat_obj) %in% paste0('c', 1:10)\n"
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
    return qs2_file


@asyncio_test
async def test_prep_filters_the_cells_qc_marked_failing(session_id):
    """PerformSeuratQC only marks `.QC`; prep must drop the failing cells and
    the marker, so the persisted object has 50 cells and no `.QC` column."""
    await _seed_qc_marked_object(session_id)

    result = await run_seurat_prep(session_id=session_id)

    assert result["status"] == "success", result
    assert await _probe_persisted(
        session_id, await workdir(session_id) / "seurat_object.qs2",
        "probe <- c(ncol(probe_obj), '.QC' %in% colnames(probe_obj@meta.data))",
    ) == [50, False]


@asyncio_test
async def test_clustering_records_itself_in_commands(session_id):
    """The stage table reads `RunSeuratClustering`; the sidecar must carry it."""
    qs2_file = await _seed_toy_object(session_id)
    await run_seurat_prep(session_id=session_id)

    result = await run_seurat_clustering(session_id=session_id)

    assert result["status"] == "success", result
    assert "RunSeuratClustering" in _sidecar(qs2_file)["commands"]


@asyncio_test
async def test_clustering_summary_is_per_resolution_and_re_runnable(session_id):
    """Two resolutions → two entries; a second call re-clusters on the same
    prepared object (no re-prep) and its clusters are the persisted ones."""
    qs2_file = await _seed_toy_object(session_id)
    await run_seurat_prep(session_id=session_id)

    sweep = await run_seurat_clustering(
        session_id=session_id, params='{"resolutions": [0.5, 1]}'
    )

    assert sweep["status"] == "success", sweep
    assert sorted(sweep["content"].keys()) == ["0.5", "1"]
    for entry in sweep["content"].values():
        assert set(entry.keys()) == {"n_clusters", "cells_per_cluster"}
        assert len(entry["cells_per_cluster"]) == entry["n_clusters"]
        assert sum(entry["cells_per_cluster"]) == 60

    # Re-run at another resolution: the preparation is not repeated, and the
    # object keeps pca + umap while `seurat_clusters` becomes the new call's.
    again = await run_seurat_clustering(
        session_id=session_id, params='{"resolutions": [0.2]}'
    )
    assert again["status"] == "success", again
    assert sorted(again["content"].keys()) == ["0.2"]

    assert await _probe_persisted(
        session_id, qs2_file, "probe <- as.list(Seurat::Reductions(probe_obj))"
    ) == ["pca", "umap"]
    assert await _probe_persisted(
        session_id, qs2_file,
        "probe <- length(unique(as.character(probe_obj$seurat_clusters)))",
    ) == again["content"]["0.2"]["n_clusters"]
