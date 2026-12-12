"""Per-user locations for improvement artifacts."""

import pytest

from src.mcp_server import utils
from src.improvements import paths


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


def test_local_user_uses_the_legacy_tree(root):
    assert paths.improvements_dir("local") == root / ".smart-cyto" / "improvements"
    assert paths.r_lib_dir("local") == root / ".smart-cyto" / "r_lib"


def test_named_user_is_isolated_under_users(root):
    assert paths.improvements_dir("alice") == (
        root / "users" / "alice" / ".smart-cyto" / "improvements"
    )
    assert paths.r_lib_dir("bob") == root / "users" / "bob" / ".smart-cyto" / "r_lib"
