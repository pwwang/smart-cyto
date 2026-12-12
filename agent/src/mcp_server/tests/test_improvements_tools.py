"""The MCP tools that expose proposals, scoped to the caller."""

import asyncio
import json

import pytest

from src.mcp_server import identity, utils
from src.improvements import detect, journal, proposals


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    detect._LAST_SCAN.clear()
    return tmp_path


def _seed(user="alice"):
    journal.record(user, "s1", "run_r_code", code="x <- colMeans(seurat_obj$group == 'AD')\nprint(x)")
    journal.record(user, "s2", "run_r_code", code="x <- colMeans(seurat_obj$group == 'AD')\nprint(x)")
    journal.record(user, "s3", "run_r_code", code="x <- colMeans(seurat_obj$group == 'AD')\nprint(x)")
    detect.detect_function_candidates(user)


def _payload(result) -> dict:
    """FastMCP returns (content_blocks, structured) in this SDK version."""
    blocks = result[0] if isinstance(result, tuple) else result
    return json.loads(blocks[0].text)


def test_list_returns_only_the_callers_proposals(root):
    from src.mcp_server.improvement_tools import register
    from mcp.server.fastmcp import FastMCP

    _seed("alice")
    _seed("bob")
    server = FastMCP("test")
    register(server)

    with identity.as_user("alice"):
        result = asyncio.run(server.call_tool("list_improvements", {}))
    payload = _payload(result)
    assert payload["status"] == "success"
    assert len(payload["proposals"]) == 1


def test_bob_cannot_read_alices_proposal(root):
    from mcp.server.fastmcp import FastMCP
    from src.mcp_server import identity
    from src.mcp_server.improvement_tools import register

    _seed("alice")
    pid = proposals.list_for("alice")[0]["id"]
    server = FastMCP("test")
    register(server)

    with identity.as_user("bob"):
        result = asyncio.run(server.call_tool("get_improvement", {"proposal_id": pid}))
    payload = _payload(result)
    assert payload["status"] == "error"


def test_error_response_carries_guidance(root, monkeypatch):
    from src.mcp_server import main, improvement_tools

    monkeypatch.setattr(
        improvement_tools,
        "guidance_for",
        lambda user, fn: (
            "# Guidance: FindSubCluster\n\n"
            "Check names against the catalog.\n\n"
            "## Checklist\n- Check names.\n"
        ),
    )

    async def boom(**kwargs):
        raise RuntimeError("unused argument (resolution = 0.5)")

    monkeypatch.setattr(main, "call_rfunction", boom)
    result = asyncio.run(
        main.call_seurat_function(
            function_name="FindSubCluster",
            params='{"resolution": 0.5}',
            session_id="s1",
        )
    )
    assert result["status"] == "error"
    assert "Check names" in result["content"]
