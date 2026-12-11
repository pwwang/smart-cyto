"""The parent refuses a duplicate clustering dispatch before launching it.

``run_seurat_clustering``'s own guard is unreachable from the failing
scenario, because the parent delegates to ``clustering_agent`` instead of
calling that tool. These tests exercise the guard at the dispatch point: the
wrapped ``start_async_task`` must return the error instead of calling the
underlying launcher, and must not block any uncertain case.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from langchain.tools import ToolRuntime

from src.mcp_server import main
from src.mcp_server.utils import session_dir
from src.patches import deepagents_async

pytestmark = pytest.mark.asyncio


def _write_sidecar(wdir, payload: dict) -> None:
    (wdir / "seurat_object.qs2").write_bytes(b"not a real qs2 file")
    (wdir / "seurat_object.json").write_text(json.dumps(payload))


def _runtime(session_id: str) -> ToolRuntime:
    return ToolRuntime(
        state={},
        context=None,
        config={"configurable": {"thread_id": session_id}},
        stream_writer=lambda _: None,
        tool_call_id="call-1",
        store=None,
        tools=[],
    )


@pytest.fixture
def session(session_id):
    """A session dir (the sidecar is written by each test)."""
    wdir = session_dir(session_id)
    wdir.mkdir(parents=True, exist_ok=True)
    return session_id, wdir


@pytest.fixture
def launcher(session):
    """The wrapped ``start_async_task`` tool plus the spy on its launcher."""
    sid, _ = session
    calls = []

    def fake(description, subagent_type, runtime):
        calls.append((description, subagent_type))
        return "dispatched"

    tool = SimpleNamespace(name="start_async_task", func=fake, coroutine=None)
    deepagents_async._wrap_tool(tool)
    return tool, calls, _runtime(sid)


async def test_repeat_resolution_is_refused_without_dispatching(session, launcher):
    _, wdir = session
    _write_sidecar(wdir, {"resolutions": [0.8]})
    tool, calls, runtime = launcher

    result = tool.func(
        description="Re-run the clustering at resolution 0.8, then re-annotate.",
        subagent_type="clustering_agent",
        runtime=runtime,
    )

    assert result["status"] == "error"
    assert result["guard"] == "duplicate-clustering"
    assert "0.8" in result["content"]
    assert "force_rerun" in result["content"]
    assert calls == []


async def test_force_rerun_is_dispatched(session, launcher):
    _, wdir = session
    _write_sidecar(wdir, {"resolutions": [0.8]})
    tool, calls, runtime = launcher

    result = tool.func(
        description="Re-cluster at resolution 0.8 again; force_rerun is intended.",
        subagent_type="clustering_agent",
        runtime=runtime,
    )

    assert result == "dispatched"
    assert len(calls) == 1


async def test_different_resolution_is_dispatched(session, launcher):
    _, wdir = session
    _write_sidecar(wdir, {"resolutions": [0.8]})
    tool, calls, runtime = launcher

    result = tool.func(
        description="Cluster at resolution 0.2.",
        subagent_type="clustering_agent",
        runtime=runtime,
    )

    assert result == "dispatched"
    assert len(calls) == 1


async def test_description_without_a_resolution_is_dispatched(session, launcher):
    _, wdir = session
    _write_sidecar(wdir, {"resolutions": [0.8]})
    tool, calls, runtime = launcher

    result = tool.func(
        description="Re-run the clustering on the prepared object.",
        subagent_type="clustering_agent",
        runtime=runtime,
    )

    assert result == "dispatched"
    assert len(calls) == 1


async def test_missing_sidecar_is_dispatched(session, launcher):
    """No recorded resolutions means no evidence — never block."""
    _, wdir = session
    (wdir / "seurat_object.qs2").write_bytes(b"not a real qs2 file")
    tool, calls, runtime = launcher

    result = tool.func(
        description="Cluster at resolution 0.8.",
        subagent_type="clustering_agent",
        runtime=runtime,
    )

    assert result == "dispatched"
    assert len(calls) == 1


async def test_async_launch_path_is_guarded_too(session):
    """The real async-subagent tool runs its coroutine; that path is guarded."""
    sid, wdir = session
    _write_sidecar(wdir, {"resolutions": [0.8]})
    calls = []

    async def fake(description, subagent_type, runtime):
        calls.append(description)
        return "dispatched"

    tool = SimpleNamespace(name="start_async_task", func=None, coroutine=fake)
    deepagents_async._wrap_tool(tool)

    result = await tool.coroutine(
        description="Cluster at resolution 0.8.",
        subagent_type="clustering_agent",
        runtime=_runtime(sid),
    )

    assert result["guard"] == "duplicate-clustering"
    assert calls == []


async def test_status_reports_recorded_resolutions(session):
    sid, wdir = session
    _write_sidecar(
        wdir,
        {
            "stage": "prepared",
            "saved_at": "2026-01-01T00:00:00Z",
            "clustered_at": "2026-01-01T00:10:00Z",
            "n_clusters": 25,
            "commands": ["LoadSeuratSamples", "FindClusters"],
            "has_clusters": True,
            "reductions": ["pca", "umap"],
            "resolutions": [0.8],
        },
    )

    result = await main.get_seurat_object_status(session_id=sid)

    assert result["status"] == "found"
    assert result["resolutions"] == [0.8]
    assert result["clustered_at"] == "2026-01-01T00:10:00Z"
    assert "Clustered at resolution(s) 0.8 (25 clusters)." in result["content"]
    assert "identical partition" in result["content"]
    # The existing summary survives the addition.
    assert "The Seurat object is prepared — analysis can start directly." in result[
        "content"
    ]


async def test_status_without_recorded_resolutions_has_no_key(session):
    sid, wdir = session
    _write_sidecar(
        wdir,
        {
            "stage": "loaded",
            "n_cells": 100,
            "n_features": 200,
            "commands": ["LoadSeuratSamples"],
            "has_clusters": False,
        },
    )

    result = await main.get_seurat_object_status(session_id=sid)

    assert result["status"] == "found"
    assert "resolutions" not in result
    assert "Clustered at resolution" not in result["content"]
