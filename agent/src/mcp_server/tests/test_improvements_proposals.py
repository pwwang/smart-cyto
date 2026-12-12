"""Proposal rows: create once per key, read, transition."""

import pytest

from src.mcp_server import utils
from src.improvements import proposals


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


def test_create_is_idempotent_per_user_and_key(root):
    first = proposals.create("alice", "function", "k1", {"n": 3}, "/tmp/x")
    second = proposals.create("alice", "function", "k1", {"n": 9}, "/tmp/y")
    assert first["id"] == second["id"]
    assert second["reason_json"] == first["reason_json"]
    assert len(proposals.list_for("alice")) == 1


def test_the_same_key_belongs_to_each_user_separately(root):
    proposals.create("alice", "skill", "seq", {}, "/tmp/a")
    proposals.create("bob", "skill", "seq", {}, "/tmp/b")
    assert len(proposals.list_for("alice")) == 1
    assert len(proposals.list_for("bob")) == 1


def test_status_transitions_are_scoped_to_the_owner(root):
    p = proposals.create("alice", "guidance", "g", {}, "/tmp/g")
    assert proposals.set_status("bob", p["id"], "approved") is None
    row = proposals.set_status("alice", p["id"], "approved")
    assert row["status"] == "approved"
    assert row["decided_by"] == "alice"
    assert row["decided_at"]
