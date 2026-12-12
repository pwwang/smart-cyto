"""The per-call dispatcher runs detectors and never raises."""

import pytest

from src.mcp_server import utils
from src.improvements import detect, journal


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    detect._LAST_SCAN.clear()
    return tmp_path


def test_dispatch_creates_a_proposal(root):
    for session in ("s1", "s2", "s3"):
        journal.record("alice", session, "run_r_code", code="x <- colMeans(seurat_obj$group == 'AD')\nprint(x)")
    created = detect.on_call_recorded("alice", "s3")
    assert len(created) == 1


def test_dispatch_is_throttled(root):
    assert detect.on_call_recorded("alice", "s1") == []
    assert detect._LAST_SCAN["alice"] > 0
