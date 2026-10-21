"""End-to-end tests for the autosave-on-modification path (G1 + G8).

Needs R plus `biopipen.utils` (qs2 serialization) and `Seurat`; skipped when
either is missing, like the rest of the suite skips without RSQLite/DBI.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server.utils import call_rfunction, workdir, write_samples_table

PERSIST_R = Path(__file__).parent.parent / "seurat" / "seurat_persist.R"

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module", autouse=True)
def seurat_available():
    """Skip if R, biopipen.utils or Seurat is missing."""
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


async def _make_session(session_id, tmp_path) -> Path:
    """Create a 2-sample table and return the session's qs2 path."""
    import pandas as pd

    table = pd.DataFrame({
        "Sample": ["C1", "C2"],
        "RNAData": [str(tmp_path / "c1"), str(tmp_path / "c2")],
        "Format": ["10X", "10X"],
    })
    await write_samples_table(table, session_id)
    return (await workdir(session_id)) / "seurat_object.qs2"


async def test_sidecar_commands_are_the_objects_commands(session_id, tmp_path):
    """`commands` in the sidecar is names(seurat_obj@commands) — nothing else.

    The biopipen stage functions write their own names (FindVariableFeatures
    stamps RunPCA.RNA, RunPCA stamps FindNeighbors.RNA.pca), so what the
    sidecar must carry is whatever the object says, not what was called.
    """
    qs2_file = await _make_session(session_id, tmp_path)
    # smartcyto_commands: list() (JSON []) when nothing is in memory.
    commands_r = await call_rfunction(
        rfunction=".setup",
        args={"code": "cmds <- smartcyto_commands()\n"},
        tag="seurat_analysis",
        setup=(
            f"library(Seurat)\n"
            f"source('{PERSIST_R}')\n"
            f"smartcyto_register_qs2('{qs2_file}')\n"
        ),
        force_setup=True,
        session_id=session_id,
    )
    assert commands_r is None
    assert await call_rfunction(
        rfunction="identity",
        args={"x": "r:cmds"},
        tag="seurat_analysis",
        session_id=session_id,
    ) == []

    # Mark the object through biopipen's own QC stage, then save it — the
    # sidecar is written from that object, not from what was called.
    prefix = (
        f"library(Seurat)\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        "counts <- matrix(1:24, nrow = 6, ncol = 4, "
        "dimnames = list(paste0('g', 1:6), paste0('c', 1:4)))\n"
    )
    for code in (
        "seurat_obj <- biopipen.utils::PerformSeuratQC("
        "SeuratObject::CreateSeuratObject(counts))\n",
        "seurat_obj <- NormalizeData(seurat_obj, verbose = FALSE)\n"
        "seurat_obj <- FindVariableFeatures(seurat_obj, verbose = FALSE)\n"
        "seurat_obj <- ScaleData(seurat_obj, verbose = FALSE)\n"
        "seurat_obj <- RunPCA(seurat_obj, npcs = 3, verbose = FALSE)\n"
        f"smartcyto_save_seurat('{qs2_file}', stage = 'prepared')\n",
    ):
        await call_rfunction(
            rfunction=".setup",
            args={"code": ""},
            tag="seurat_analysis",
            setup=prefix + code,
            force_setup=True,
            session_id=session_id,
        )

    sidecar = json.loads(qs2_file.with_suffix(".json").read_text())
    # The object's own names — read from the object, not restated here.
    await call_rfunction(
        rfunction=".setup",
        args={"code": (
            "object_commands <- names(seurat_obj@commands)\n"
            "seurat_obj <- biopipen.utils::load_obj("
            f"'{qs2_file}', type = 'qs2')\n"
            "persisted_commands <- names(seurat_obj@commands)\n"
        )},
        tag="seurat_analysis",
        setup="",
        session_id=session_id,
    )
    object_commands = await call_rfunction(
        rfunction="identity", args={"x": "r:object_commands"},
        tag="seurat_analysis", session_id=session_id,
    )
    persisted_commands = await call_rfunction(
        rfunction="identity", args={"x": "r:persisted_commands"},
        tag="seurat_analysis", session_id=session_id,
    )
    assert sidecar["commands"] == object_commands == persisted_commands
    assert sidecar["commands"], "the object records no commands"
    assert "PerformSeuratQC" in sidecar["commands"]
    assert "FindVariableFeatures.RNA" in sidecar["commands"]
    assert sidecar["stage"] == "prepared"
    assert sidecar["reductions"] == ["pca"]


async def test_status_reports_the_sidecar_commands(session_id, tmp_path):
    """get_seurat_object_status returns `commands` and names the stages."""
    from src.mcp_server.main import get_seurat_object_status

    qs2_file = await _make_session(session_id, tmp_path)
    # A hand-written sidecar: this is about reading it, not producing it.
    qs2_file.write_bytes(b"x" * 1024)
    qs2_file.with_suffix(".json").write_text(json.dumps({
        "stage": "prepared",
        "saved_at": "2026-10-20T00:00:00Z",
        "commands": ["PerformSeuratQC", "NormalizeData.RNA", "FindClusters"],
        "has_clusters": True,
        "reductions": ["pca", "umap"],
        "has_celltype": False,
        "n_celltypes": 0,
    }))

    result = await get_seurat_object_status(session_id=session_id)
    assert result["status"] == "found"
    assert result["commands"] == [
        "PerformSeuratQC", "NormalizeData.RNA", "FindClusters"
    ]
    assert "Stages recorded: PerformSeuratQC, NormalizeData.RNA, FindClusters." in result["content"]

    # An older sidecar without `commands` keeps today's message.
    qs2_file.with_suffix(".json").write_text(json.dumps({
        "stage": "prepared", "has_clusters": True, "reductions": ["pca"],
    }))
    old = await get_seurat_object_status(session_id=session_id)
    assert old["commands"] == []
    assert "Stages recorded" not in old["content"]
    assert old["stage"] == "prepared"


async def test_modification_is_persisted_and_staged(session_id, tmp_path):
    """A call returning a Seurat object autosaves it and writes the stage."""
    qs2_file = await _make_session(session_id, tmp_path)
    setup = (
        f"library(Seurat)\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
    )
    # Build a small object and store it as the resident seurat_obj, exactly
    # as the daemon does when a call returns a Seurat object.
    await call_rfunction(
        rfunction=".setup",
        args={"code": (
            "counts <- matrix(1:12, nrow = 4, ncol = 3, "
            "dimnames = list(paste0('g', 1:4), paste0('c', 1:3)))\n"
            "seurat_obj <- SeuratObject::CreateSeuratObject(counts)\n"
            "modify_obj <- function() { seurat_obj <- seurat_obj; "
            "seurat_obj }"
        )},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )

    # A call whose return value is a Seurat object takes the daemon's
    # capture branch, which now autosaves.
    result = await call_rfunction(
        rfunction="modify_obj",
        args={},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )

    assert result["modified"] is True, result
    assert result["persisted"] is True, result
    assert qs2_file.exists()
    assert str(qs2_file) in result["message"]

    # The stage sidecar describes the saved object (G8).
    sidecar = qs2_file.with_suffix(".json")
    assert sidecar.exists(), "stage sidecar not written"
    stage = json.loads(sidecar.read_text())
    assert stage["stage"] == "modified"
    assert stage["n_cells"] == 3 and stage["n_features"] == 4
    assert stage["has_clusters"] is False
    assert stage["reductions"] == []
    assert stage["size_bytes"] == qs2_file.stat().st_size
    assert "T" in stage["saved_at"]  # ISO-8601

    # A read-only call (non-Seurat return) keeps today's shape: no autosave
    # keys at all, so call_seurat_function reports object_modified: false.
    plain = await call_rfunction(
        rfunction="ncol",
        args={"x": "r:seurat_obj"},
        tag="seurat_analysis",
        session_id=session_id,
    )
    assert plain == 3


async def test_autosave_failure_is_reported_not_raised(session_id, tmp_path):
    """A failing autosave never fails the call — it is reported instead."""
    await _make_session(session_id, tmp_path)
    # A directory where the qs2 file should be: qs_save cannot overwrite it.
    blocker = (await workdir(session_id)) / "blocked.qs2"
    blocker.mkdir()
    setup = (
        f"library(Seurat)\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{blocker}')\n"
        f"seurat_obj <- SeuratObject::CreateSeuratObject("
        f"matrix(1:12, nrow = 4, ncol = 3, "
        f"dimnames = list(paste0('g', 1:4), paste0('c', 1:3))))\n"
        f"modify_obj <- function() seurat_obj\n"
    )
    result = await call_rfunction(
        rfunction="modify_obj",
        args={},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )

    assert result["modified"] is True
    assert result["persisted"] is False
    assert "persist_error" in result
    # The call itself still succeeded — the Seurat object was captured.
    assert result["ok"] is True
