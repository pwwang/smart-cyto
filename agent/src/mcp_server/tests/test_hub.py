"""Tests for the single-origin MCP hub (src.mcp_server.hub)."""

from __future__ import annotations

import asyncio
import os
import socket
import threading

import httpx
import pytest
import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient as StarletteClient

from src import users
from src.mcp_server import hub, identity

SIX_MOUNTS = [
    "/main",
    "/discover_dataset",
    "/prepare_dataset",
    "/visualize_sampletable",
    "/seurat_qc",
    "/seurat_prep",
]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def hub_client(monkeypatch, tmp_path):
    monkeypatch.setenv("SC_AUTH_MODE", "off")
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "local")
    monkeypatch.setenv("SC_USERS_DB", str(tmp_path / "users.db"))
    app = hub.build_hub_app(bind_host="127.0.0.1")
    with StarletteClient(app) as client:
        yield client


def test_main_fails_fast_without_host_or_port(monkeypatch, capsys):
    monkeypatch.delenv("SC_MCP_BIND_HOST", raising=False)
    monkeypatch.delenv("SC_MCP_BIND_PORT", raising=False)

    with pytest.raises(SystemExit) as exc:
        hub.main([])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "SC_MCP_BIND_HOST" in err
    assert "SC_MCP_BIND_PORT" in err

    monkeypatch.setenv("SC_MCP_BIND_HOST", "127.0.0.1")
    with pytest.raises(SystemExit) as exc:
        hub.main([])
    assert exc.value.code == 2
    assert "SC_MCP_BIND_PORT" in capsys.readouterr().err

    monkeypatch.delenv("SC_MCP_BIND_HOST", raising=False)
    monkeypatch.setenv("SC_MCP_BIND_PORT", "9123")
    with pytest.raises(SystemExit) as exc:
        hub.main([])
    assert exc.value.code == 2
    assert "SC_MCP_BIND_HOST" in capsys.readouterr().err


def test_main_uses_cli_overrides(monkeypatch):
    captured = {}

    def fake_run(app, host, port):
        captured.update(app=app, host=host, port=port)

    monkeypatch.setattr(hub.uvicorn, "run", fake_run)
    hub.main(["--host", "127.0.0.1", "--port", "9123"])

    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 9123
    assert hasattr(captured["app"], "routes")


def test_health_reports_hub_state(hub_client, monkeypatch):
    monkeypatch.setenv("SC_MCP_COMPUTE_MODE", "cluster")
    res = hub_client.get("/health")

    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert data["hostname"] == socket.gethostname()
    assert data["pid"] == os.getpid()
    assert data["uptime_s"] >= 0
    assert data["compute_mode"] == "cluster"
    assert isinstance(data["active_daemons"], int)
    assert isinstance(data["users_active"], int)
    assert data["last_request_age_s"] >= 0
    assert data["mounts"] == SIX_MOUNTS


def test_health_auth_required(monkeypatch, tmp_path):
    monkeypatch.setenv("SC_AUTH_MODE", "required")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "0")
    monkeypatch.setenv("SC_INTERNAL_TOKEN", "admin-secret")
    monkeypatch.setenv("SC_USERS_DB", str(tmp_path / "users.db"))
    alice = users.create_user("alice", "password123")
    token = users.issue_token(alice["id"])

    with StarletteClient(hub.build_hub_app(bind_host="127.0.0.1")) as client:
        assert client.get("/health").status_code == 401
        assert (
            client.get("/health", headers={"x-sc-admin-token": "wrong"}).status_code
            == 401
        )
        assert client.get("/health", headers=_bearer("sc_invalid")).status_code == 401

        ok_bearer = client.get("/health", headers=_bearer(token))
        assert ok_bearer.status_code == 200
        assert ok_bearer.json()["status"] == "ok"

        ok_admin = client.get("/health", headers={"x-sc-admin-token": "admin-secret"})
        assert ok_admin.status_code == 200

        assert (
            client.get("/health", headers={"x-smart-cyto-user": "alice"}).status_code
            == 401
        )
        monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "1")
        assert (
            client.get("/health", headers={"x-smart-cyto-user": "alice"}).status_code
            == 200
        )


def test_unknown_prefix_returns_json_404(hub_client):
    res = hub_client.get("/nope")
    assert res.status_code == 404
    assert res.json() == {"detail": "Not Found"}


def test_main_mcp_endpoint_exists_without_session(hub_client):
    res = hub_client.get("/main")
    assert 400 <= res.status_code < 500
    assert res.status_code != 404


def test_artifact_routes_dispatch_without_stripping_mount_prefix(hub_client):
    missing = hub_client.get("/main/resource/.smart-cyto/missing-session/nope.png")
    assert missing.status_code == 404
    assert missing.text == "Resource not found"

    forbidden = hub_client.get("/main/resource/nonexistent.png")
    assert forbidden.status_code == 403
    assert forbidden.text == "Forbidden"

    listing = hub_client.get("/main/artifacts/missing-session")
    assert listing.status_code == 200
    assert listing.json() == []


def test_per_user_isolation_and_revocation_on_shared_hub(monkeypatch, tmp_path):
    monkeypatch.setenv("SC_AUTH_MODE", "required")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "0")
    monkeypatch.setenv("SC_INTERNAL_TOKEN", "hub-admin")
    monkeypatch.setenv("SC_USERS_DB", str(tmp_path / "users.db"))

    alice = users.create_user("alice", "password123")
    bob = users.create_user("bob", "password456")
    tok_a = users.issue_token(alice["id"])
    tok_b = users.issue_token(bob["id"])

    f_a = identity.user_root(alice["id"]) / ".smart-cyto" / "sess-a" / "plot.png"
    f_b = identity.user_root(bob["id"]) / ".smart-cyto" / "sess-b" / "plot.png"
    for path, payload in ((f_a, b"ALICE"), (f_b, b"BOB")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    with StarletteClient(hub.build_hub_app(bind_host="127.0.0.1")) as client:
        assert client.get(f"/main/resource{f_a}").status_code == 401

        res = client.get(f"/main/resource{f_a}", headers=_bearer(tok_a))
        assert (res.status_code, res.content) == (200, b"ALICE")
        assert (
            client.get(f"/main/resource{f_b}", headers=_bearer(tok_a)).status_code
            == 403
        )

        res = client.get(f"/main/resource{f_b}", headers=_bearer(tok_b))
        assert (res.status_code, res.content) == (200, b"BOB")
        assert (
            client.get(f"/main/resource{f_a}", headers=_bearer(tok_b)).status_code
            == 403
        )

        spoof = client.get(
            f"/main/resource{f_a}",
            headers={"x-smart-cyto-user": alice["id"]},
        )
        assert spoof.status_code == 401

        assert users.revoke_user_tokens(alice["id"]) >= 1
        assert (
            client.get(f"/main/resource{f_a}", headers=_bearer(tok_a)).status_code
            == 401
        )
        assert (
            client.get(f"/main/resource{f_b}", headers=_bearer(tok_b)).status_code
            == 200
        )


def test_transport_security_for_non_loopback_and_allowed_hosts(monkeypatch):
    monkeypatch.delenv("SC_MCP_ALLOWED_HOSTS", raising=False)
    non_loopback = FastMCP("security-test", mount_path="/t")
    hub.build_hub_app(bind_host="0.0.0.0", servers=[non_loopback])
    sec = non_loopback.settings.transport_security
    assert sec.enable_dns_rebinding_protection is False

    monkeypatch.setenv("SC_MCP_ALLOWED_HOSTS", "hub.example:9123, other.example")
    allowed = FastMCP("security-test-allowed", mount_path="/t")
    hub.build_hub_app(bind_host="0.0.0.0", servers=[allowed])
    sec_allowed = allowed.settings.transport_security
    assert sec_allowed.enable_dns_rebinding_protection is True
    assert sec_allowed.allowed_hosts == ["hub.example:9123", "other.example"]


@pytest.mark.asyncio
async def test_streamable_http_mcp_round_trip_for_main_and_seurat_qc(
    monkeypatch, tmp_path
):
    from langchain_mcp_adapters.client import MultiServerMCPClient

    monkeypatch.setenv("SC_AUTH_MODE", "required")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "0")
    monkeypatch.setenv("SC_USERS_DB", str(tmp_path / "users.db"))
    alice = users.create_user("alice", "password123")
    token = users.issue_token(alice["id"])

    port = _free_port()
    app = hub.build_hub_app(bind_host="127.0.0.1")
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    headers = {"Authorization": f"Bearer {token}"}
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.05)
        assert server.started, "hub server did not start"

        client = MultiServerMCPClient(
            {
                "smart-cyto-main": {
                    "transport": "streamable-http",
                    "url": f"http://127.0.0.1:{port}/main",
                    "headers": headers,
                },
                "smart-cyto-seurat_qc": {
                    "transport": "streamable-http",
                    "url": f"http://127.0.0.1:{port}/seurat_qc",
                    "headers": headers,
                },
            }
        )
        main_names = {t.name for t in await client.get_tools(server_name="smart-cyto-main")}
        qc_names = {
            t.name for t in await client.get_tools(server_name="smart-cyto-seurat_qc")
        }
        assert "get_current_time" in main_names
        assert "run_qc" in qc_names
        assert "run_qc" not in main_names

        async with httpx.AsyncClient() as http_client:
            res = await http_client.get(
                f"http://127.0.0.1:{port}/health", headers=headers
            )
        assert res.status_code == 200
        assert res.json()["status"] == "ok"
    finally:
        server.should_exit = True
        thread.join(timeout=15)
