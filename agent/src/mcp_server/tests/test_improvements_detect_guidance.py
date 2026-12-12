"""Detect two identical parameter mistakes on the same R function."""

import pytest

from src.mcp_server import utils
from src.improvements import detect, journal, proposals


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    detect._LAST_SCAN.clear()
    return tmp_path


def _fail(session: str, args: str = '{"resolution": "abc"}', cls: str = "invalid_value") -> None:
    journal.record(
        "alice", session, "call_seurat_function", function_name="FindClusters",
        args=args, ok=False, error_class=cls, error_text="must be one of",
    )


def test_two_failures_make_one_guidance_proposal(root):
    _fail("s1")
    _fail("s2")
    new = detect.detect_guidance_candidates("alice")
    assert len(new) == 1
    assert new[0]["kind"] == "guidance"


def test_one_failure_is_not_enough(root):
    _fail("s1")
    assert detect.detect_guidance_candidates("alice") == []


def test_a_different_error_class_is_a_different_key(root):
    _fail("s1", cls="invalid_value")
    _fail("s2", cls="missing_argument")
    assert detect.detect_guidance_candidates("alice") == []


def test_the_guidance_document_names_the_function(root, tmp_path):
    _fail("s1")
    _fail("s2")
    proposals_ = detect.detect_guidance_candidates("alice")
    from pathlib import Path
    md = (Path(proposals_[0]["artifact_dir"]) / "guidance.md").read_text()
    assert "FindClusters" in md and "Usage:" in md
