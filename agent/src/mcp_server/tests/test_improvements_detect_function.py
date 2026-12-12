"""Detect three near-identical run_r_code snippets."""

import pytest

from src.mcp_server import utils
from src.improvements import detect, journal, proposals


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    detect._LAST_SCAN.clear()
    return tmp_path


BASE = "x <- colMeans(seurat_obj$group == 'AD')\nprint(x)"
VARIANT = "x <- colMeans(seurat_obj$group == 'AD')\nprint(x)\nsummary(x)"


def _record(session: str, code: str) -> None:
    journal.record("alice", session, "run_r_code", code=code, ok=True)


def test_three_sessions_make_one_proposal(root):
    _record("s1", BASE)
    _record("s2", BASE)
    _record("s3", VARIANT)

    new = detect.detect_function_candidates("alice")

    assert len(new) == 1
    assert new[0]["kind"] == "function"
    assert len(proposals.list_for("alice")) == 1


def test_two_occurrences_are_not_enough(root):
    _record("s1", BASE)
    _record("s2", BASE)
    assert detect.detect_function_candidates("alice") == []


def test_retries_in_one_session_count_once(root):
    for _ in range(3):
        _record("s1", BASE)
    assert detect.detect_function_candidates("alice") == []
