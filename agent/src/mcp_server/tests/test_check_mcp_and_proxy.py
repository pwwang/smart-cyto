"""Tests for check_mcp hub health probing and remote proxy auth headers."""

from __future__ import annotations

import pytest
from starlette.requests import Request

from src import session_server, tools


class _Response:
    def __init__(self, status_code: int, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def _request(auth: str | None = None) -> Request:
    headers = []
    if auth:
        headers.append((b"authorization", auth.encode()))
    return Request(
        {"type": "http", "headers": headers, "method": "GET", "path": "/"}
    )


def test_check_mcp_reports_health_and_sends_bearer(monkeypatch):
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append({"url": url, "headers": headers, "timeout": timeout})
        return _Response(
            200,
            {
                "status": "ok",
                "hostname": "hub01",
                "pid": 123,
                "uptime_s": 42.5,
                "compute_mode": "cluster",
                "active_daemons": 3,
                "users_active": 2,
                "last_request_age_s": 0.5,
                "mounts": ["/main"],
            },
        )

    monkeypatch.setenv("SC_MCP_SERVER", "http://hub.test:9123/")
    monkeypatch.setenv("SC_MCP_TOKEN", "sc_workstation")
    monkeypatch.setattr(tools.httpx, "get", fake_get)

    result = tools.check_mcp.invoke({})

    assert len(calls) == 1
    assert calls[0]["url"] == "http://hub.test:9123/health"
    assert calls[0]["headers"] == {"Authorization": "Bearer sc_workstation"}
    assert calls[0]["timeout"] == 5
    assert "http://hub.test:9123" in result
    for part in (
        "hostname=hub01",
        "compute_mode=cluster",
        "uptime_s=42.5",
        "active_daemons=3",
    ):
        assert part in result


def test_check_mcp_falls_back_to_base_url_on_404(monkeypatch):
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append({"url": url, "headers": headers})
        if url.endswith("/health"):
            return _Response(404)
        return _Response(200)

    monkeypatch.setenv("SC_MCP_SERVER", "http://legacy.test:8000")
    monkeypatch.setenv("SC_MCP_TOKEN", "")
    monkeypatch.setattr(tools.httpx, "get", fake_get)

    result = tools.check_mcp.invoke({})

    assert [c["url"] for c in calls] == [
        "http://legacy.test:8000/health",
        "http://legacy.test:8000",
    ]
    assert "alive" in result
    assert "200" in result


@pytest.mark.parametrize("status", [401, 403])
def test_check_mcp_raises_on_auth_failure(monkeypatch, status):
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append(url)
        return _Response(status)

    monkeypatch.setenv("SC_MCP_SERVER", "http://hub.test:9123")
    monkeypatch.setenv("SC_MCP_TOKEN", "sc_bad")
    monkeypatch.setattr(tools.httpx, "get", fake_get)

    with pytest.raises(ValueError) as exc:
        tools.check_mcp.invoke({})
    message = str(exc.value)
    assert "authentication" in message.lower()
    assert "SC_MCP_TOKEN" in message
    assert calls == ["http://hub.test:9123/health"]


def test_check_mcp_without_server_keeps_local_message(monkeypatch):
    monkeypatch.setenv("SC_MCP_SERVER", "")
    message = tools.check_mcp.invoke({})
    assert "SC_MCP_SERVER is not configured" in message
    assert "stdio" in message


def test_check_mcp_honors_monkeypatched_module_mcp_server(monkeypatch):
    monkeypatch.delenv("SC_MCP_SERVER", raising=False)
    monkeypatch.setenv("SC_MCP_TOKEN", "")
    monkeypatch.setattr(tools, "MCP_SERVER", "http://patched.test:9999")
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append(url)
        return _Response(
            200,
            {
                "hostname": "h",
                "compute_mode": "local",
                "uptime_s": 1.0,
                "active_daemons": 0,
            },
        )

    monkeypatch.setattr(tools.httpx, "get", fake_get)

    result = tools.check_mcp.invoke({})

    assert calls == ["http://patched.test:9999/health"]
    assert "hostname=h" in result


def test_remote_identity_headers_uses_mcp_token_and_ignores_browser_auth(monkeypatch):
    monkeypatch.setenv("SC_MCP_TOKEN", "sc_proxy_token")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "0")

    headers = session_server._remote_identity_headers(
        _request("Bearer browser-session-token"), "alice-id"
    )

    assert headers == {"authorization": "Bearer sc_proxy_token"}


def test_remote_identity_headers_includes_user_only_when_trusted(monkeypatch):
    monkeypatch.setenv("SC_MCP_TOKEN", "sc_proxy_token")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "1")

    headers = session_server._remote_identity_headers(None, "alice-id")

    assert headers == {
        "authorization": "Bearer sc_proxy_token",
        "x-smart-cyto-user": "alice-id",
    }


def test_remote_identity_headers_legacy_when_no_token(monkeypatch):
    monkeypatch.setenv("SC_MCP_TOKEN", "")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "0")

    headers = session_server._remote_identity_headers(
        _request("Bearer browser-session-token"), "alice-id"
    )

    assert headers == {
        "authorization": "Bearer browser-session-token",
        "x-smart-cyto-user": "alice-id",
    }
