"""Proposal artifacts are readable and follow the catalog layout."""

import json

import pytest

from src.mcp_server import utils
from src.improvements import writers


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


def test_function_artifacts_are_written(root):
    d = writers.write_function_proposal(
        "alice",
        "abc123",
        occurrences=[
            {"id": 1, "session_id": "s1", "ts": "2026-12-01T10:00:00+00:00",
             "code": "x <- colMeans(seurat_obj$group == 'AD')\nprint(x)"},
            {"id": 2, "session_id": "s2", "ts": "2026-12-02T10:00:00+00:00",
             "code": "x <- colMeans(seurat_obj$group == 'AD')\nprint(x)"},
            {"id": 3, "session_id": "s3", "ts": "2026-12-03T10:00:00+00:00",
             "code": "x <- colMeans(seurat_obj$group == 'AD')\nprint(x)"},
        ],
        signature=("colMeans", "print"),
    )
    assert (d / "candidate.R").exists()
    md = (d / "candidate.md").read_text()
    assert "Description:" in md and "Usage:" in md and "Value:" in md
    assert "smartcyto_ufn_abc123" in (d / "candidate.R").read_text()
    evidence = json.loads((d / "evidence.json").read_text())
    assert len(evidence["occurrences"]) == 3
    assert evidence["sessions"] == ["s1", "s2", "s3"]


def test_guidance_artifact_quotes_the_catalog_usage(root):
    d = writers.write_guidance_proposal(
        "alice",
        "findclusters__invalid_value",
        "FindClusters",
        "invalid_value",
        [
            {"id": 1, "session_id": "s1", "ts": "2026-12-01T10:00:00+00:00",
             "args_json": '{"resolution": "abc"}', "error_text": "must be one of"},
            {"id": 2, "session_id": "s2", "ts": "2026-12-02T10:00:00+00:00",
             "args_json": '{"resolution": "abc"}', "error_text": "must be one of"},
        ],
    )
    md = (d / "guidance.md").read_text()
    assert "FindClusters" in md
    assert "Usage:" in md
    assert "resolution" in md


def test_skill_artifact_lists_the_steps(root):
    d = writers.write_skill_proposal(
        "alice",
        "load_seurat--run_seurat_clustering--deadbeef",
        ["load_seurat", "run_qc", "run_seurat_prep", "run_seurat_clustering"],
        ["s1", "s2", "s3"],
    )
    md = (d / "SKILL.md").read_text()
    assert md.startswith("---")
    assert "1. `load_seurat`" in md
    assert "s1" in md
