"""Tests for the prep pipeline's embedding step.

``run_seurat_prep`` must leave the object ready for exploration, so the UMAP
is part of preparation — plotting tools default to ``reduction = "umap"``.
Needs R + Seurat, like the rest of the R-backed suite.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server.seurat_prep import run_seurat_prep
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


# ---------------------------------------------------------------------------
# Argument handling (pure Python — fails before any daemon call)
# ---------------------------------------------------------------------------


@asyncio_test
async def test_session_id_is_required():
    assert (await run_seurat_prep())["status"] == "error"


@asyncio_test
async def test_prep_errors_without_a_persisted_object(session_id):
    """Refuses early, pointing at the load step — no daemon spawned."""
    result = await run_seurat_prep(session_id=session_id)
    assert result["status"] == "error"
    assert "No seurat_object.qs2" in result["content"]


@asyncio_test
async def test_prep_rejects_bad_params(session_id):
    result = await run_seurat_prep(session_id=session_id, params="{not json")
    assert result["status"] == "error"
    assert "must be valid JSON" in result["content"]


# ---------------------------------------------------------------------------
# The embedding step, against a real (toy) object
# ---------------------------------------------------------------------------


@asyncio_test
async def test_prep_produces_the_umap_reduction(session_id):
    """The prep is the embedding step: `umap` is in the object afterwards."""
    qs2_file = await _seed_toy_object(session_id)

    result = await run_seurat_prep(
        session_id=session_id, params='{"resolutions": [0.5]}'
    )

    assert result["status"] == "success", result
    # One entry per resolution, shape unchanged by the embedding step
    assert result["content"]["0.5"]["n_clusters"] >= 2
    assert sum(result["content"]["0.5"]["cells_per_cluster"]) == 60

    # The sidecar records the reduction, so the status tool reports it
    sidecar = json.loads(qs2_file.with_suffix(".json").read_text())
    assert sidecar["stage"] == "prepared"
    assert "umap" in sidecar["reductions"]
    assert "pca" in sidecar["reductions"]

    # ...and it is really queryable in the persisted object, not just recorded
    reductions = await _probe_persisted(
        session_id, qs2_file, "probe <- as.list(Seurat::Reductions(probe_obj))"
    )
    assert "umap" in reductions

    # The embedding has one coordinate pair per cell — a reduction name with
    # nothing behind it would satisfy the checks above and still break plots.
    n_cells = await _probe_persisted(
        session_id, qs2_file,
        "probe <- nrow(Seurat::Embeddings(probe_obj, 'umap'))",
    )
    assert n_cells == 60


@asyncio_test
async def test_run_umap_false_skips_the_embedding(session_id):
    """Skipping it must leave no `umap` reduction, in memory or on disk."""
    qs2_file = await _seed_toy_object(session_id)

    result = await run_seurat_prep(
        session_id=session_id, params='{"run_umap": false}'
    )

    assert result["status"] == "success", result
    assert result["content"]["0.5"]["n_clusters"] >= 2

    sidecar = json.loads(qs2_file.with_suffix(".json").read_text())
    assert "umap" not in sidecar["reductions"]

    reductions = await _probe_persisted(
        session_id, qs2_file, "probe <- as.list(Seurat::Reductions(probe_obj))"
    )
    assert "umap" not in reductions
    assert "pca" in reductions  # the rest of the pipeline still ran


@asyncio_test
async def test_prep_summary_is_unchanged_per_resolution(session_id):
    """Two resolutions → two entries, `n_clusters` + `cells_per_cluster` only."""
    await _seed_toy_object(session_id)

    result = await run_seurat_prep(
        session_id=session_id, params='{"resolutions": [0.5, 1]}'
    )

    assert result["status"] == "success", result
    assert sorted(result["content"].keys()) == ["0.5", "1"]
    for entry in result["content"].values():
        assert set(entry.keys()) == {"n_clusters", "cells_per_cluster"}
        assert len(entry["cells_per_cluster"]) == entry["n_clusters"]
        assert sum(entry["cells_per_cluster"]) == 60
