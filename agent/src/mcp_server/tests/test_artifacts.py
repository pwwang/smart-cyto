"""Tests for the /artifacts session-listing endpoint.

Pure filesystem work — no R, no daemon. A temp session directory is seeded
with the shapes real sessions have (qs2 + stage sidecar, a tag-named plot
directory, logs, the SQLite queue and its journals) and the listing is
checked for classification, containment and the missing-session case.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from src import session_server
from src.mcp_server import artifacts

SAMPLE_TABLE = "Sample\tRNAData\ns1\t/data/s1\n"


@pytest.fixture(autouse=True)
def data_dir(monkeypatch, tmp_path):
    """Point the server's data dir at a temp tree, as conftest does for the tools.

    The containment guard resolves against the configured data dir, so both
    the endpoint and the pure walk need it redirected.
    """
    monkeypatch.setattr(artifacts.utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def client():
    return TestClient(session_server.app)


@pytest.fixture
def layout(data_dir):
    """A session directory shaped like the real ones under workdir/.smart-cyto/."""
    session = data_dir / ".smart-cyto" / "sess-1"
    (session / "seurat_analysis-output").mkdir(parents=True)
    (session / "samples.tsv").write_text(SAMPLE_TABLE)
    (session / "seurat_object.qs2").write_text("qs2")
    (session / "seurat_object.json").write_text('{"stage": "loaded"}')
    (session / "cluster_markers.csv").write_text("cluster,gene\n1,CD3D\n")
    (session / "seurat_analysis-output" / "8.png").write_bytes(b"\x89PNG8")
    (session / "seurat_analysis-output" / "qc_report.html").write_text("<html/>")
    (session / "seurat_analysis.log").write_text("load ok\n")
    (session / "seurat_analysis.db").write_text("")
    (session / "seurat_analysis.db-wal").write_text("")
    (session / "seurat_analysis.db-shm").write_text("")
    return session


def kinds(artifacts: list[dict]) -> dict[str, str]:
    return {a["rel_path"]: a["kind"] for a in artifacts}


# -- classification ---------------------------------------------------------


def test_every_artifact_shape_is_classified(layout):
    found = kinds(session_server.collect_artifacts(layout))

    assert found == {
        "seurat_analysis-output/8.png": "plot",
        "seurat_analysis-output/qc_report.html": "report",
        "samples.tsv": "table",
        "cluster_markers.csv": "table",
        "seurat_object.qs2": "object",
        "seurat_object.json": "data",
        "seurat_analysis.log": "log",
        # The job queue and its journal files — noise the UI hides.
        "seurat_analysis.db": "internal",
        "seurat_analysis.db-wal": "internal",
        "seurat_analysis.db-shm": "internal",
    }


def test_artifact_carries_size_mtime_and_a_resource_url(layout):
    plot = next(
        a
        for a in session_server.collect_artifacts(layout)
        if a["rel_path"].endswith("8.png")
    )

    assert plot["name"] == "8.png"
    assert plot["ext"] == ".png"
    assert plot["size"] == 5
    assert plot["mtime"].endswith("+00:00")  # ISO-8601 UTC, parseable by the UI
    # The /resource/<abs path> form the frontend already proxies.
    assert plot["url"].startswith("/resource/")
    assert plot["url"].endswith("/.smart-cyto/sess-1/seurat_analysis-output/8.png")


def test_unknown_extension_falls_back_to_internal(layout):
    (layout / "mystery.bin").write_text("?")
    found = kinds(session_server.collect_artifacts(layout))
    assert found["mystery.bin"] == "internal"


def test_walk_stops_at_the_depth_cap(layout):
    deep = layout / "a" / "b" / "c"
    deep.mkdir(parents=True)
    (deep / "too-deep.png").write_bytes(b"x")
    (layout / "a" / "b" / "at-the-cap.png").write_bytes(b"x")

    found = kinds(session_server.collect_artifacts(layout))

    assert "a/b/at-the-cap.png" in found
    assert "a/b/c/too-deep.png" not in found


def test_missing_session_dir_is_empty_not_an_error(data_dir):
    assert session_server.collect_artifacts(data_dir / "nope") == []


# -- containment ------------------------------------------------------------


def test_symlink_escaping_the_session_is_skipped(layout, tmp_path):
    secret = tmp_path / "outside.png"
    secret.write_bytes(b"secret")
    os.symlink(secret, layout / "escape.png")
    inside = layout / "seurat_analysis-output" / "8.png"
    os.symlink(inside, layout / "alias.png")

    found = kinds(session_server.collect_artifacts(layout))

    assert "escape.png" not in found
    # A link that stays inside the session resolves to its target and is fine.
    assert "seurat_analysis-output/8.png" in found
    assert "alias.png" not in found  # resolves to the same target, listed once


def test_session_id_cannot_climb_out_of_the_smart_cyto_root(client, layout):
    for session_id in ("..", ".", "a/b", ""):
        with pytest.raises(artifacts.ArtifactError) as exc:
            session_server.session_directory(session_id)
        assert exc.value.status_code == 404

    # And through the HTTP surface, where the id is a URL path segment. A
    # live uvicorn normalizes `%2E%2E` away before routing, so this proves the
    # handler's own refusal rather than the router's.
    res = client.get("/artifacts/%2E%2E")
    assert res.status_code == 404
    assert res.json()["detail"] == "Session not found"


# -- endpoint ---------------------------------------------------------------


def test_endpoint_returns_the_listing_as_json(client, layout):
    res = client.get("/artifacts/sess-1")

    assert res.status_code == 200
    body = res.json()
    assert isinstance(body, list)
    assert len(body) == 10
    assert {a["name"] for a in body} >= {"samples.tsv", "8.png", "seurat_object.qs2"}


def test_endpoint_returns_an_empty_list_for_an_unknown_session(client, layout):
    res = client.get("/artifacts/no-such-session")

    assert res.status_code == 200
    assert res.json() == []


def test_endpoint_lists_nothing_for_an_empty_session(client, data_dir):
    (data_dir / ".smart-cyto" / "fresh").mkdir(parents=True)
    assert client.get("/artifacts/fresh").json() == []
