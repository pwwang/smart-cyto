"""Tests for MCP transport selection and bearer token injection."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_mcp_adapters.interceptors import MCPToolCallRequest

import src.mcp_server as mcp_pkg


def test_empty_server_uses_stdio_even_when_compute_mode_is_cluster(monkeypatch):
    """Empty SC_MCP_SERVER always yields stdio regardless of SC_MCP_COMPUTE_MODE."""
    monkeypatch.setenv("SC_MCP_SERVER", "")
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "cluster")
    monkeypatch.setenv("SC_MCP_TOKEN", "ignored-for-stdio")

    conn = mcp_pkg._connection()
    assert conn, "expected at least one MCP server entry"
    for name, entry in conn.items():
        assert entry["transport"] == "stdio", name
        assert "headers" not in entry


def test_non_empty_server_uses_streamable_http_even_when_compute_mode_is_local(monkeypatch):
    """Non-empty SC_MCP_SERVER uses streamable-http regardless of SC_MCP_COMPUTE_MODE."""
    monkeypatch.setenv("SC_MCP_SERVER", "http://hub.test:9000")
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "local")
    monkeypatch.delenv("SC_MCP_TOKEN", raising=False)

    conn = mcp_pkg._connection()
    assert conn, "expected at least one MCP server entry"
    for mcp in mcp_pkg.mcp_servers:
        slug = mcp.settings.mount_path.lstrip("/")
        key = f"smart-cyto-{slug}"
        assert conn[key]["transport"] == "streamable-http"
        assert conn[key]["url"] == f"http://hub.test:9000/{slug}"


def test_http_entries_attach_bearer_token_when_set(monkeypatch):
    """Non-empty SC_MCP_TOKEN attaches Authorization: Bearer on every HTTP entry."""
    monkeypatch.setenv("SC_MCP_SERVER", "http://hub.test:9000")
    monkeypatch.setenv("SC_MCP_TOKEN", "sc_abc123")

    conn = mcp_pkg._connection()
    assert conn
    for name, entry in conn.items():
        assert entry["transport"] == "streamable-http", name
        assert entry.get("headers") == {"Authorization": "Bearer sc_abc123"}


def test_http_entries_omit_authorization_when_token_empty(monkeypatch):
    """Empty SC_MCP_TOKEN attaches no headers / Authorization key."""
    monkeypatch.setenv("SC_MCP_SERVER", "http://hub.test:9000")
    monkeypatch.setenv("SC_MCP_TOKEN", "")

    conn = mcp_pkg._connection()
    assert conn
    for name, entry in conn.items():
        assert entry["transport"] == "streamable-http", name
        assert "headers" not in entry
        assert "Authorization" not in (entry.get("headers") or {})


def test_monkeypatching_module_mcp_server_still_works(monkeypatch):
    """Direct monkeypatch of src.mcp_server.MCP_SERVER remains supported."""
    monkeypatch.delenv("SC_MCP_SERVER", raising=False)
    monkeypatch.delenv("SC_MCP_TOKEN", raising=False)
    monkeypatch.setattr(mcp_pkg, "MCP_SERVER", "http://patched.test:9001")

    conn = mcp_pkg._connection()
    assert conn["smart-cyto-main"]["transport"] == "streamable-http"
    assert conn["smart-cyto-main"]["url"] == "http://patched.test:9001/main"


@pytest.mark.asyncio
async def test_inject_session_id_preserves_authorization_header():
    """_inject_session_id keeps an existing Authorization header intact."""
    captured: list[MCPToolCallRequest] = []

    async def fake_handler(req: MCPToolCallRequest):
        captured.append(req)
        return "ok"

    # With user_id + existing Authorization
    rt_user = SimpleNamespace(
        config={"configurable": {"session_id": "s1", "user_id": "alice"}},
        execution_info=None,
    )
    req1 = MCPToolCallRequest(
        name="t",
        args={},
        server_name="main",
        runtime=rt_user,
        headers={"Authorization": "Bearer sc_tok"},
    )
    await mcp_pkg._inject_session_id(req1, fake_handler)
    assert captured[-1].headers == {
        "Authorization": "Bearer sc_tok",
        "x-smart-cyto-user": "alice",
    }

    # Without user_id + existing Authorization
    rt_no_user = SimpleNamespace(
        config={"configurable": {"session_id": "s2"}},
        execution_info=None,
    )
    req2 = MCPToolCallRequest(
        name="t",
        args={},
        server_name="main",
        runtime=rt_no_user,
        headers={"Authorization": "Bearer sc_tok"},
    )
    await mcp_pkg._inject_session_id(req2, fake_handler)
    assert captured[-1].headers == {"Authorization": "Bearer sc_tok"}
