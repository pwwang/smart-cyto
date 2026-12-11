"""Stage functions cannot be run one step at a time through the catalog.

Normalization, clustering, loading and QC are owned by the ``seurat_prep`` /
``seurat_qc`` subagents' tools, which run the stage as a whole and persist
the object. The catalog tool rejects the individual steps and names the
owning tool.
"""

from __future__ import annotations

import json

import pytest

from src.mcp_server import main, seurat_prep

pytestmark = pytest.mark.asyncio

STAGES = {
    "NormalizeData": "run_seurat_prep",
    "FindVariableFeatures": "run_seurat_prep",
    "ScaleData": "run_seurat_prep",
    "RunPCA": "run_seurat_prep",
    "SCTransform": "run_seurat_prep",
    "SeuratPrep": "run_seurat_prep",
    "FindNeighbors": "run_seurat_clustering",
    "FindClusters": "run_seurat_clustering",
    "RunUMAP": "run_seurat_clustering",
    "RunTSNE": "run_seurat_clustering",
    "SeuratCluster": "run_seurat_clustering",
    "RunSeuratCellTypeAnnotation": "get_cluster_markers",
    "LoadSeuratSamples": "load_seurat",
    "LoadSeuratAndPerformQC": "load_seurat",
    "RunContamCorrection": "run_contam_correction",
    "RunSeuratDoubletDetection": "run_doublet_detection",
}


@pytest.fixture
def spy_daemon(monkeypatch):
    """Record daemon calls and refuse them — a rejection must stay local."""
    calls = []

    async def _fake(*args, **kwargs):
        calls.append(kwargs.get("rfunction"))
        raise AssertionError("the daemon must not be called")

    monkeypatch.setattr(main, "call_rfunction", _fake)
    return calls


@pytest.mark.parametrize("function_name,replacement", sorted(STAGES.items()))
async def test_every_stage_function_is_delegated(
    session_id, spy_daemon, function_name, replacement
):
    result = await main.call_seurat_function(
        function_name=function_name, session_id=session_id
    )

    assert result["status"] == "error"
    assert result["guard"] == "delegation"
    assert function_name in result["content"]
    assert replacement in result["content"]
    assert "start_async_task" in result["content"]
    assert spy_daemon == []


async def test_owner_agent_is_named(session_id, spy_daemon):
    prep = await main.call_seurat_function(
        function_name="RunPCA", session_id=session_id
    )
    assert "seurat_prep_agent" in prep["content"]

    qc = await main.call_seurat_function(
        function_name="LoadSeuratAndPerformQC", session_id=session_id
    )
    assert "seurat_qc_agent" in qc["content"]


async def test_free_form_function_still_reaches_the_daemon(
    session_id, monkeypatch
):
    """Non-stage catalog calls are unaffected by the guard."""
    calls = []

    async def _fake(*args, **kwargs):
        calls.append(kwargs.get("rfunction"))
        return {"n": 1}

    monkeypatch.setattr(main, "call_rfunction", _fake)

    result = await main.call_seurat_function(
        function_name="subset", params='{"idents": "A"}', session_id=session_id
    )

    assert result["status"] == "success"
    assert calls == ["subset"]


# ---------------------------------------------------------------------------
# Duplicate clustering guard (run_seurat_clustering)
# ---------------------------------------------------------------------------


@pytest.fixture
def cluster_session(tmp_path, session_id):
    """A session dir with a persisted object; returns (session_id, qs2 path)."""
    wdir = tmp_path / ".smart-cyto" / session_id
    wdir.mkdir(parents=True)
    qs2_file = wdir / "seurat_object.qs2"
    qs2_file.write_bytes(b"not a real qs2 file")
    return session_id, qs2_file


@pytest.fixture
def spy_r(monkeypatch):
    """Record calls to the R bridge and return a cluster summary."""
    calls = []

    async def _fake(*args, **kwargs):
        calls.append(kwargs)
        return {"0.8": {"n_clusters": 2, "cells_per_cluster": [3, 3]}}

    monkeypatch.setattr(seurat_prep, "call_rfunction", _fake)
    return calls


def _write_sidecar(qs2_file, resolutions):
    qs2_file.with_suffix(".json").write_text(
        json.dumps({"resolutions": resolutions})
    )


async def test_duplicate_resolution_is_refused_before_the_daemon(
    cluster_session, spy_r
):
    """The object already ran 0.8 — the identical re-run costs no compute."""
    session_id, qs2_file = cluster_session
    _write_sidecar(qs2_file, [0.8])

    result = await seurat_prep.run_seurat_clustering(
        session_id=session_id, params='{"resolutions": [0.8]}'
    )

    assert result["status"] == "error"
    assert result["guard"] == "duplicate-clustering"
    assert "0.8" in result["content"]
    assert "force_rerun" in result["content"]
    assert spy_r == []


async def test_force_rerun_bypasses_the_guard(cluster_session, spy_r):
    """The escape hatch keeps the legitimate 'I know it is the same' case."""
    session_id, qs2_file = cluster_session
    _write_sidecar(qs2_file, [0.8])

    result = await seurat_prep.run_seurat_clustering(
        session_id=session_id,
        params='{"resolutions": [0.8], "force_rerun": true}',
    )

    assert result["status"] == "success"
    assert len(spy_r) == 1
    # `force_rerun` is the tool's own argument, never forwarded to R.
    assert "force_rerun" not in spy_r[0]["args"]
    assert spy_r[0]["args"]["resolutions"] == [0.8]


async def test_different_resolution_reaches_the_daemon(
    cluster_session, spy_r
):
    session_id, qs2_file = cluster_session
    _write_sidecar(qs2_file, [0.8])

    result = await seurat_prep.run_seurat_clustering(
        session_id=session_id, params='{"resolutions": [0.2]}'
    )

    assert result["status"] == "success"
    assert len(spy_r) == 1
    assert spy_r[0]["args"]["resolutions"] == [0.2]


@pytest.mark.parametrize(
    "sidecar",
    [None, "{not json", '{"stage": "prepared"}'],
    ids=["missing", "corrupt", "no-resolutions"],
)
async def test_unreadable_sidecar_falls_through(
    cluster_session, spy_r, sidecar
):
    """No (readable) record means no guard — the R bridge still runs."""
    session_id, qs2_file = cluster_session
    if sidecar is not None:
        qs2_file.with_suffix(".json").write_text(sidecar)

    result = await seurat_prep.run_seurat_clustering(
        session_id=session_id, params='{"resolutions": [0.8]}'
    )

    assert result["status"] == "success"
    assert len(spy_r) == 1
