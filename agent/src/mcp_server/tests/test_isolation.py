"""Tests for strict per-user isolation across session_server, artifacts, and MCP."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_mcp_adapters.interceptors import MCPToolCallRequest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient as StarletteClient

from src import session_server, sqlite_checkpointer, users
from src.mcp_server import _inject_session_id, artifacts, discover_dataset as dd, identity, utils


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """Redirect users DB, sessions DB, and MCP_WORKDIR into tmp_path."""
    users_db = tmp_path / "users.db"
    sessions_db = tmp_path / "sessions" / "checkpoints.db"
    mcp_root = tmp_path / "mcp_work"
    mcp_root.mkdir()

    monkeypatch.setenv("SC_USERS_DB", str(users_db))
    monkeypatch.setenv("SC_AUTH_MODE", "optional")
    monkeypatch.setenv("SC_ALLOW_SIGNUP", "true")
    monkeypatch.setattr(sqlite_checkpointer, "_db_path", lambda: str(sessions_db))
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(mcp_root))
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(mcp_root))
    monkeypatch.setattr(session_server, "REMOTE", None)
    return {"users_db": users_db, "sessions_db": sessions_db, "mcp_root": mcp_root}


@pytest.fixture
def client():
    return TestClient(session_server.app)


def _register(client: TestClient, username: str, password: str = "password123") -> tuple[dict, str]:
    res = client.post("/auth/register", json={"username": username, "password": password})
    assert res.status_code == 201, res.text
    data = res.json()
    return data["user"], data["token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# -- 1. Auth mode & auth endpoints -------------------------------------------


def test_required_mode_rejects_unauthenticated_requests(client, monkeypatch):
    monkeypatch.setenv("SC_AUTH_MODE", "required")
    assert client.get("/sessions").status_code == 401
    assert client.get("/auth/me").status_code == 401
    assert client.get("/artifacts/any-sess").status_code == 401
    assert client.get("/resource/tmp/file.png").status_code == 401

    # Register & login still work in required mode.
    alice, tok = _register(client, "alice")
    me = client.get("/auth/me", headers=_bearer(tok))
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    assert me.json()["id"] == alice["id"]

    # Invalid bearer token is always 401.
    assert client.get("/sessions", headers=_bearer("sc_invalid")).status_code == 401


def test_login_cookie_and_logout(client, monkeypatch):
    monkeypatch.setenv("SC_AUTH_MODE", "required")
    _register(client, "alice", "password123")

    # Fresh client (no cookie yet) logs in and receives HttpOnly cookie.
    c = TestClient(session_server.app)
    res = c.post("/auth/login", json={"username": "alice", "password": "password123"})
    assert res.status_code == 200
    assert users.SESSION_COOKIE in res.cookies

    # Cookie authenticates /auth/me without Authorization header.
    assert c.get("/auth/me").json()["username"] == "alice"

    # Logout revokes the token and clears the cookie.
    tok = res.json()["token"]
    assert c.post("/auth/logout").status_code == 200
    assert users.resolve_token(tok) is None
    assert c.get("/auth/me").status_code == 401


def test_signup_disabled(client, monkeypatch):
    monkeypatch.setenv("SC_ALLOW_SIGNUP", "false")
    res = client.post("/auth/register", json={"username": "alice", "password": "password123"})
    assert res.status_code == 403


def test_off_mode_always_scopes_to_local(client, monkeypatch):
    monkeypatch.setenv("SC_AUTH_MODE", "off")
    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["id"] == "local"


# -- 2. Cross-user session & filesystem isolation ----------------------------


def test_two_users_sessions_and_files_strictly_isolated(client, isolated_env):
    alice, tok_a = _register(client, "alice")
    bob, tok_b = _register(client, "bob")

    # Alice creates a session and writes an artifact under her isolated root.
    res_a = client.post("/sessions", json={"name": "Alice Run"}, headers=_bearer(tok_a))
    assert res_a.status_code == 201
    sess_a = res_a.json()["thread_id"]

    res_b = client.post("/sessions", json={"name": "Bob Run"}, headers=_bearer(tok_b))
    assert res_b.status_code == 201
    sess_b = res_b.json()["thread_id"]

    # list_sessions never leaks across users.
    list_a = client.get("/sessions", headers=_bearer(tok_a)).json()
    list_b = client.get("/sessions", headers=_bearer(tok_b)).json()
    assert [s["thread_id"] for s in list_a] == [sess_a]
    assert [s["thread_id"] for s in list_b] == [sess_b]

    # Cross-user GET / PATCH / DELETE / threads state are 404 (never 403).
    assert client.get(f"/sessions/{sess_b}", headers=_bearer(tok_a)).status_code == 404
    assert (
        client.patch(f"/sessions/{sess_b}", json={"name": "hijack"}, headers=_bearer(tok_a)).status_code
        == 404
    )
    assert client.delete(f"/sessions/{sess_b}", headers=_bearer(tok_a)).status_code == 404
    assert client.get(f"/threads/{sess_b}/state", headers=_bearer(tok_a)).status_code == 404
    # Re-POSTing B's thread_id as A cannot hijack ownership.
    assert (
        client.post("/sessions", json={"thread_id": sess_b}, headers=_bearer(tok_a)).status_code
        == 404
    )

    # Seed files under Alice's and Bob's isolated roots.
    with identity.as_user(alice["id"]):
        dir_a = utils.session_dir(sess_a)
        dir_a.mkdir(parents=True)
        file_a = dir_a / "secret_a.txt"
        file_a.write_text("alice-only")

    with identity.as_user(bob["id"]):
        dir_b = utils.session_dir(sess_b)
        dir_b.mkdir(parents=True)
        file_b = dir_b / "secret_b.txt"
        file_b.write_text("bob-only")

    # session_directory refuses B's id when called as A.
    with identity.as_user(alice["id"]):
        with pytest.raises(artifacts.ArtifactError) as exc:
            artifacts.session_directory(sess_b)
        assert exc.value.status_code == 404

    # Alice can read her own artifacts & resource, never Bob's.
    assert client.get(f"/artifacts/{sess_a}", headers=_bearer(tok_a)).status_code == 200
    assert (
        client.get(f"/artifacts/{sess_a}/preview", params={"path": "secret_a.txt"}, headers=_bearer(tok_a)).status_code
        == 200
    )
    own_res = client.get(f"/resource{file_a}", headers=_bearer(tok_a))
    assert own_res.status_code == 200
    assert own_res.text == "alice-only"

    # Cross-user artifact listing, preview, and /resource are refused (403/404).
    assert client.get(f"/artifacts/{sess_b}", headers=_bearer(tok_a)).status_code == 404
    assert (
        client.get(f"/artifacts/{sess_b}/preview", params={"path": "secret_b.txt"}, headers=_bearer(tok_a)).status_code
        == 404
    )
    assert client.get(f"/resource{file_b}", headers=_bearer(tok_a)).status_code in (403, 404)
    # Even anonymous/local (fresh client with no session cookie) cannot read Alice's or Bob's /resource files.
    anon = TestClient(session_server.app)
    assert anon.get(f"/resource{file_a}").status_code in (403, 404)
    assert anon.get(f"/resource{file_b}").status_code in (403, 404)


def test_migrated_session_legacy_resource_link_resolves_only_for_owner(client, isolated_env):
    mcp_root = isolated_env["mcp_root"]
    alice, tok_a = _register(client, "alice")
    bob, tok_b = _register(client, "bob")

    # Alice's session, moved from `local`'s root into her isolated root.
    res = client.post("/sessions", json={"name": "Migrated"}, headers=_bearer(tok_a))
    assert res.status_code == 201
    sess_a = res.json()["thread_id"]
    report = (
        mcp_root
        / "users"
        / alice["id"]
        / ".smart-cyto"
        / sess_a
        / "seurat_analysis-output"
        / "report.html"
    )
    report.parent.mkdir(parents=True)
    report.write_text("alice-report")

    # A file that only exists under `local`'s legacy root.
    legacy_secret = mcp_root / ".smart-cyto" / "local-only" / "secret.txt"
    legacy_secret.parent.mkdir(parents=True)
    legacy_secret.write_text("local-secret")

    legacy_report = (
        mcp_root / ".smart-cyto" / sess_a / "seurat_analysis-output" / "report.html"
    )

    ok = client.get(f"/resource{legacy_report}", headers=_bearer(tok_a))
    assert ok.status_code == 200
    assert ok.text == "alice-report"

    # Bob neither resolves Alice's migrated link nor learns the file exists.
    assert client.get(f"/resource{legacy_report}", headers=_bearer(tok_b)).status_code in (403, 404)
    # A named user never reaches `local`'s own tree.
    assert client.get(f"/resource{legacy_secret}", headers=_bearer(tok_a)).status_code == 403
    # Traversal cannot address a sibling directory.
    traversal = mcp_root / ".smart-cyto" / sess_a / ".." / "other" / "x.txt"
    assert client.get(f"/resource{traversal}", headers=_bearer(tok_a)).status_code == 403


# -- 3. MCP workdir, identity middleware, admin routes, interceptor ----------


def test_stdio_resolves_session_owner_when_trusted(isolated_env, monkeypatch):
    """No user header in stdio mode: the session row supplies the owner."""
    alice = users.create_user("alice", "password123")
    sqlite_checkpointer.upsert_session("sess-a", "Alice", user_id=alice["id"])
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", True)

    with identity.as_user("local"):
        assert utils.session_dir("sess-a") == (
            isolated_env["mcp_root"] / "users" / alice["id"] / ".smart-cyto" / "sess-a"
        )


def test_stdio_owner_resolution_off_keeps_http_isolation(isolated_env, monkeypatch):
    """Flag off (default): the local caller keeps the local root."""
    alice = users.create_user("alice", "password123")
    sqlite_checkpointer.upsert_session("sess-a", "Alice", user_id=alice["id"])
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", False)

    with identity.as_user("local"):
        assert utils.session_dir("sess-a") == (
            isolated_env["mcp_root"] / ".smart-cyto" / "sess-a"
        )


def test_stdio_owner_falls_back_to_local_when_unknown_or_local(isolated_env, monkeypatch):
    sqlite_checkpointer.upsert_session("sess-local", "Local", user_id="local")
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", True)

    local_root = isolated_env["mcp_root"] / ".smart-cyto"
    with identity.as_user("local"):
        assert utils.session_dir("missing") == local_root / "missing"
        assert utils.session_dir("sess-local") == local_root / "sess-local"


def test_stdio_owner_rejects_path_traversal(isolated_env, monkeypatch):
    sqlite_checkpointer.upsert_session("sess-evil", "Evil", user_id="../x")
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", True)

    with identity.as_user("local"):
        resolved = utils.session_dir("sess-evil")
    assert resolved == isolated_env["mcp_root"] / ".smart-cyto" / "sess-evil"
    assert "users" not in resolved.parts


def test_stdio_artifact_tools_resolve_session_owner(isolated_env, monkeypatch):
    """Artifact reads follow the same owner resolution as the write path."""
    alice = users.create_user("alice", "password123")
    sqlite_checkpointer.upsert_session("sess-a", "Alice", user_id=alice["id"])
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", True)

    owner_dir = isolated_env["mcp_root"] / "users" / alice["id"] / ".smart-cyto" / "sess-a"
    owner_dir.mkdir(parents=True)
    (owner_dir / "plot.png").write_bytes(b"PNG")
    (owner_dir / "samples.tsv").write_text("Sample\tRNAData\ns1\t/x\n")

    with identity.as_user("local"):
        assert artifacts.session_directory("sess-a") == owner_dir
        listing = artifacts.list_artifacts("sess-a")

    assert {a["name"] for a in listing} == {"plot.png", "samples.tsv"}


def test_stdio_artifact_tools_keep_isolation_when_flag_off(isolated_env, monkeypatch):
    alice = users.create_user("alice", "password123")
    sqlite_checkpointer.upsert_session("sess-a", "Alice", user_id=alice["id"])
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", False)

    with identity.as_user("local"):
        with pytest.raises(artifacts.ArtifactError) as exc:
            artifacts.session_directory("sess-a")
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_mcp_workdir_lands_under_user_root_vs_legacy_local(isolated_env):
    mcp_root = isolated_env["mcp_root"]

    with identity.as_user("local"):
        local_wd = await utils.workdir("sess-local")
        assert local_wd == mcp_root / ".smart-cyto" / "sess-local"

    with identity.as_user("user-alice-123"):
        alice_wd = await utils.workdir("sess-alice")
        assert alice_wd == mcp_root / "users" / "user-alice-123" / ".smart-cyto" / "sess-alice"


def test_mcp_identity_middleware_and_admin_routes(isolated_env, monkeypatch):
    monkeypatch.setenv("SC_AUTH_MODE", "required")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "1")
    monkeypatch.setenv("SC_INTERNAL_TOKEN", "top-secret-admin")

    alice = users.create_user("alice", "password123")
    bob = users.create_user("bob", "password456")
    tok_a = users.issue_token(alice["id"])

    with identity.as_user(alice["id"]):
        f_a = utils.session_dir("s1") / "plot.png"
        f_a.parent.mkdir(parents=True)
        f_a.write_bytes(b"PNG-A")

    with identity.as_user(bob["id"]):
        f_b = utils.session_dir("s2") / "plot.png"
        f_b.parent.mkdir(parents=True)
        f_b.write_bytes(b"PNG-B")

    mcp = FastMCP("isolation-test", mount_path="/main")
    artifacts.register(mcp)
    identity.register_admin_routes(mcp)

    with StarletteClient(mcp.streamable_http_app()) as mc:
        # Unauthenticated request rejected in required mode.
        assert mc.get(f"/main/resource{f_a}").status_code == 401

        # Bearer token works for own file, 403 for Bob's.
        assert mc.get(f"/main/resource{f_a}", headers=_bearer(tok_a)).status_code == 200
        assert mc.get(f"/main/resource{f_b}", headers=_bearer(tok_a)).status_code == 403

        # Trusted agent header works when SC_TRUST_AGENT_HEADER=1.
        assert (
            mc.get(f"/main/resource{f_b}", headers={"x-smart-cyto-user": bob["id"]}).status_code
            == 200
        )
        assert (
            mc.get(f"/main/resource{f_a}", headers={"x-smart-cyto-user": bob["id"]}).status_code
            == 403
        )

        # Admin routes guarded by SC_INTERNAL_TOKEN.
        assert mc.get("/main/admin/users").status_code == 403
        assert mc.get("/main/admin/users", headers={"x-sc-admin-token": "wrong"}).status_code == 403
        admin_list = mc.get("/main/admin/users", headers={"x-sc-admin-token": "top-secret-admin"})
        assert admin_list.status_code == 200
        assert {u["username"] for u in admin_list.json()} >= {"alice", "bob"}

        # Admin delete purges user and their filesystem root.
        del_res = mc.delete(
            f"/main/admin/users/{bob['id']}",
            headers={"x-sc-admin-token": "top-secret-admin"},
        )
        assert del_res.status_code == 200
        assert users.get_user(bob["id"]) is None
        assert not identity.user_root(bob["id"]).exists()


@pytest.mark.asyncio
async def test_mcp_interceptor_forwards_user_header_only_when_non_empty():
    captured: list[MCPToolCallRequest] = []

    async def fake_handler(req: MCPToolCallRequest):
        captured.append(req)
        return "ok"

    # With user_id set in configurable.
    rt_with_user = SimpleNamespace(
        config={"configurable": {"session_id": "s1", "user_id": "alice-id"}},
        execution_info=None,
    )
    req1 = MCPToolCallRequest(name="t", args={}, server_name="main", runtime=rt_with_user)
    await _inject_session_id(req1, fake_handler)
    assert captured[-1].args["session_id"] == "s1"
    assert captured[-1].headers == {"x-smart-cyto-user": "alice-id"}

    # Without user_id, no header is added.
    rt_no_user = SimpleNamespace(
        config={"configurable": {"session_id": "s2"}},
        execution_info=None,
    )
    req2 = MCPToolCallRequest(name="t", args={}, server_name="main", runtime=rt_no_user)
    await _inject_session_id(req2, fake_handler)
    assert captured[-1].args["session_id"] == "s2"
    assert not captured[-1].headers


@pytest.mark.asyncio
async def test_discover_dataset_blocks_foreign_user_root_and_uses_prepared_data(isolated_env):
    mcp_root = isolated_env["mcp_root"]

    # Create a sample under shared prepared-data.
    sample = mcp_root / "prepared-data" / "pbmc"
    sample.mkdir(parents=True)
    (sample / "matrix.mtx").write_text("%%MatrixMarket matrix coordinate integer general\n")
    (sample / "barcodes.tsv").write_text("ACGT-1\n")
    (sample / "features.tsv").write_text("G1\tCD3D\tGene Expression\n")

    # Create a private sample under Bob's root.
    bob_sample = mcp_root / "users" / "bob-id" / "private_sample"
    bob_sample.mkdir(parents=True)
    (bob_sample / "matrix.mtx").write_text("%%MatrixMarket matrix coordinate integer general\n")
    (bob_sample / "barcodes.tsv").write_text("ACGT-1\n")
    (bob_sample / "features.tsv").write_text("G1\tCD3D\tGene Expression\n")

    with identity.as_user("alice-id"):
        # Relative path resolves under shared prepared-data.
        ok = await dd.discover_dataset(path="pbmc", session_id="s-alice")
        assert "error" not in ok
        assert ok["samples"] == ["pbmc"]
        assert ok["workdir"] == str(sample)

        # Scanning Bob's root directly is denied.
        denied = await dd.discover_dataset(path=str(bob_sample), session_id="s-alice")
        assert "error" in denied
        assert "Access denied" in denied["error"]
