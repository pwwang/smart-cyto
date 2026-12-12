"""Detect one staged sequence repeated across sessions."""

import pytest

from src.mcp_server import utils
from src.improvements import detect, journal, proposals


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    detect._LAST_SCAN.clear()
    return tmp_path


SEQ = ["load_seurat", "run_qc", "run_seurat_prep", "run_seurat_clustering"]


def _session(name: str, tools: list[str]) -> None:
    for tool in tools:
        journal.record("alice", name, tool)


def test_three_sessions_make_one_skill(root):
    for name in ("s1", "s2", "s3"):
        _session(name, SEQ)
    new = detect.detect_skill_candidates("alice")
    assert len(new) == 1
    assert new[0]["kind"] == "skill"
    assert "load_seurat" in new[0]["key"]


def test_two_sessions_are_not_enough(root):
    for name in ("s1", "s2"):
        _session(name, SEQ)
    assert detect.detect_skill_candidates("alice") == []


def test_the_skill_document_lists_steps(root):
    for name in ("s1", "s2", "s3"):
        _session(name, SEQ)
    from pathlib import Path
    p = detect.detect_skill_candidates("alice")[0]
    md = (Path(p["artifact_dir"]) / "SKILL.md").read_text()
    assert "1. `load_seurat`" in md and "s3" in md
