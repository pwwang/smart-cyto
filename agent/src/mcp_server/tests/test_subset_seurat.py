"""Reproducible, stratified subsetting of a large session object.

A dataset that does not fit the host's memory/time budget is analysed on a
seeded subset capped per group. The subset is a NEW object: the full object
on disk is untouched (and still loadable), and the subset has its own qs2 +
sidecar recording the stage and command.
"""

from __future__ import annotations

import hashlib

import pytest

from src.mcp_server import main
from src.mcp_server.tests.conftest import read_sidecar, seed_toy_object
from src.mcp_server.utils import call_rfunction, workdir

pytestmark = pytest.mark.asyncio


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def test_subset_writes_new_object_and_leaves_full_on_disk(session_id):
    qs2_file = await seed_toy_object(session_id)
    original_hash = _sha(qs2_file)

    result = await main.subset_seurat_object(
        session_id=session_id, n_per_sample=10, stratify_by="group", seed=7
    )

    assert result["status"] == "success"
    assert result["object_modified"] is True
    content = result["content"]
    assert content["subset"] is True
    assert content["n_cells_before"] == 40
    assert content["n_per_sample"] == 10
    assert content["seed"] == 7
    # The toy object has 20 cells in each of two groups; the cap keeps 10 per
    # group, so every group is preserved with at most the requested cells.
    by_group = {k: int(v) for k, v in content["by_stratum"].items()}
    assert by_group == {"A": 10, "B": 10}
    assert all(n <= 10 for n in by_group.values())
    assert content["n_cells"] == 20

    subset_file = (await workdir(session_id)) / "seurat_object_subset.qs2"
    assert subset_file.exists()
    assert content["subset_file"] == str(subset_file)
    # The full object was not overwritten by this tool...
    assert _sha(qs2_file) == original_hash

    # ...and it is still loadable at its original size.
    await call_rfunction(
        rfunction=".setup",
        args={"code": ""},
        tag="verify_full",
        setup=(
            "library(biopipen.utils)\n"
            f"full <- load_obj('{qs2_file}', type = 'qs2')\n"
            "full_ncells <- function() ncol(full)\n"
        ),
        force_setup=True,
        session_id=session_id,
    )
    assert await call_rfunction(
        rfunction="full_ncells", args={}, tag="verify_full",
        session_id=session_id,
    ) == 40

    sidecar = read_sidecar(subset_file)
    assert sidecar["stage"] == "subset"
    assert sidecar["n_cells"] == 20
    assert "SubsetSeuratObject" in sidecar["commands"]


async def test_subset_is_reproducible(session_id):
    """Same object + same seed → the same cells, in a fresh R session."""
    other = f"{session_id}_b"
    await seed_toy_object(session_id)
    await seed_toy_object(other)

    first = await main.subset_seurat_object(
        session_id=session_id, n_per_sample=10, stratify_by="group", seed=7
    )
    second = await main.subset_seurat_object(
        session_id=other, n_per_sample=10, stratify_by="group", seed=7
    )

    assert first["status"] == second["status"] == "success"
    assert first["content"]["n_cells"] == second["content"]["n_cells"] == 20

    cells = []
    for sid in (session_id, other):
        got = await main.run_r_code(
            code="colnames(seurat_obj)", session_id=sid
        )
        assert got["status"] == "success"
        cells.append(sorted(got["content"]))
    assert cells[0] == cells[1]


async def test_no_subset_when_every_group_is_within_the_cap(session_id):
    await seed_toy_object(session_id)

    result = await main.subset_seurat_object(
        session_id=session_id, n_per_sample=100
    )

    assert result["status"] == "success"
    assert result["object_modified"] is False
    assert result["content"]["subset"] is False
    assert "nothing was subset" in result["note"]
    assert not (await workdir(session_id)).joinpath(
        "seurat_object_subset.qs2"
    ).exists()


async def test_unknown_stratum_column_is_an_error(session_id):
    await seed_toy_object(session_id)

    result = await main.subset_seurat_object(
        session_id=session_id, n_per_sample=10, stratify_by="nope"
    )

    assert result["status"] == "error"
    assert "not in the object's metadata" in result["content"]


async def test_invalid_arguments_are_rejected(session_id):
    # No daemon work happens when the arguments are invalid.
    empty = await main.subset_seurat_object(session_id="")
    assert empty["status"] == "error"
    bad_n = await main.subset_seurat_object(session_id=session_id, n_per_sample=0)
    assert bad_n["status"] == "error"
    bad_seed = await main.subset_seurat_object(session_id=session_id, seed=-1)
    assert bad_seed["status"] == "error"
