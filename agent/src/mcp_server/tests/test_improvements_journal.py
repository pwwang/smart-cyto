"""The per-user journal of instrumented tool calls."""

import pytest

from src.mcp_server import utils
from src.improvements import journal


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


def test_records_a_call_with_a_normalised_snippet(root):
    rid = journal.record(
        "alice", "s1", "run_r_code", code="ncol(seurat_obj)  # cells", ok=True
    )
    rows = journal.calls("alice")
    assert rid == rows[0]["id"] == 1
    assert rows[0]["tool"] == "run_r_code"
    assert rows[0]["code"] == "ncol(seurat_obj)  # cells"
    assert rows[0]["code_norm"] == "ncol(seurat_obj)"
    assert rows[0]["ok"] == 1


def test_reads_newest_calls_in_ascending_order(root):
    for i in range(3):
        journal.record("alice", "s1", "run_r_code", code=f"x <- {i}", ok=True)
    rows = journal.calls("alice", limit=2)
    assert [r["code"] for r in rows] == ["x <- 1", "x <- 2"]


def test_two_users_get_two_databases(root):
    journal.record("alice", "s1", "run_r_code", code="ncol(seurat_obj)")
    journal.record("bob", "s2", "run_r_code", code="ncol(seurat_obj)")

    assert journal.db_path("alice") != journal.db_path("bob")
    assert str(journal.db_path("bob")).endswith(
        "users/bob/.smart-cyto/improvements/improvements.db"
    )
    assert len(journal.calls("alice")) == 1
    assert len(journal.calls("bob")) == 1
