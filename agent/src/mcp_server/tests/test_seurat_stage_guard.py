"""Stage functions cannot be run one step at a time through the catalog.

Normalization, clustering, loading and QC are owned by the ``seurat_prep`` /
``seurat_qc`` subagents' tools, which run the stage as a whole and persist
the object. The catalog tool rejects the individual steps and names the
owning tool.
"""

from __future__ import annotations

import pytest

from src.mcp_server import main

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
