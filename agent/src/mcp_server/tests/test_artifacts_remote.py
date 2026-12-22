"""Session files on the MCP server: the proxy, the routes, and the shared logic.

Three surfaces:

1. **The agent app with ``SC_MCP_SERVER`` set** — every artifact path, and the
   ``has_files`` flag, forwards to ``{SC_MCP_SERVER}/main/...`` and never reads
   this host's disk. A stub records the URLs it was asked for.
2. **The agent app without it** — the same shapes as before, served locally.
3. **``mcp_server.artifacts``** — the single source of truth both sides run:
   its routes answer with the statuses the old endpoints did, and its listing
   and preview are the shapes the existing tests assert (those run unchanged
   against ``session_server``, which now re-exports this module).
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.testclient import TestClient as StarletteClient

from src import session_server
from src.mcp_server import artifacts, main

# Bound before any test patches `session_server.httpx.AsyncClient`.
AsyncClient, MockTransport = httpx.AsyncClient, httpx.MockTransport

SAMPLE_TABLE = "Sample\tRNAData\ns1\t/data/s1\n"


class Stub:
    """A remote MCP server: records each URL, answers from ``routes``."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.routes: dict[str, tuple[int, dict, bytes]] = {}

    def __call__(self, request):
        self.urls.append(str(request.url))
        path = request.url.path.removeprefix("/main")
        status, headers, body = self.routes.get(
            path, (404, {"content-type": "application/json"}, b'{"detail":"Not Found"}')
        )
        return httpx.Response(status, headers=headers, content=body)


class StreamingTransport(httpx.AsyncBaseTransport):
    """Serve the stub's answers as a live, unread body — what a socket gives.

    `MockTransport` hands the client a response it has already read; a real
    one is streamed, which is the case the proxy's `aiter_raw` relies on.
    """

    def __init__(self, stub: Stub) -> None:
        self.stub = stub

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        answer = self.stub(request)
        return httpx.Response(
            answer.status_code,
            headers=answer.headers,
            content=_unread(await answer.aread()),
        )


async def _unread(chunks):
    yield chunks


@pytest.fixture
def remote(monkeypatch):
    """SC_MCP_SERVER set on the agent app, pointed at an in-process stub."""
    stub = Stub()
    monkeypatch.setattr(session_server, "REMOTE", "http://mcp.test/main")
    # The stub is the client's transport: no sockets, no second ASGI app.
    monkeypatch.setattr(
        session_server.httpx, "AsyncClient",
        lambda *_a, **_k: AsyncClient(transport=StreamingTransport(stub)),
    )
    return stub


@pytest.fixture
def local_dir(monkeypatch, tmp_path):
    """A local tree the walk *would* find — proving it is never consulted."""
    session = tmp_path / ".smart-cyto" / "sess-1"
    (session / "seurat_analysis-output").mkdir(parents=True)
    (session / "samples.tsv").write_text(SAMPLE_TABLE)
    (session / "seurat_analysis-output" / "8.png").write_bytes(b"\x89PNG8")
    monkeypatch.setattr(artifacts.utils, "MCP_WORKDIR", str(tmp_path))
    return session


@pytest.fixture
def no_local_walk(monkeypatch):
    def forbidden(session_id):
        raise AssertionError("the local session directory was read")

    monkeypatch.setattr(artifacts, "session_directory", forbidden)


@pytest.fixture
def client():
    return TestClient(session_server.app)


# -- 1. remote: every path goes to the remote base ---------------------------


def test_listing_forwards_and_never_touches_the_local_walk(
    client, remote, local_dir, no_local_walk
):
    body = [{"name": "samples.tsv", "rel_path": "samples.tsv", "kind": "table"}]
    remote.routes["/artifacts/sess-1"] = (
        200, {"content-type": "application/json"}, json.dumps(body).encode()
    )

    res = client.get("/artifacts/sess-1")

    assert res.status_code == 200
    assert res.json() == body
    assert remote.urls == ["http://mcp.test/main/artifacts/sess-1"]


def test_preview_forwards_with_the_path(client, remote, no_local_walk):
    remote.routes["/artifacts/sess-1/preview"] = (
        200, {"content-type": "application/json"}, b'{"previewable": true, "rows": [["s1", "/data/s1"]]}'
    )

    res = client.get("/artifacts/sess-1/preview", params={"path": "samples.tsv"})

    assert res.status_code == 200
    assert res.json()["rows"] == [["s1", "/data/s1"]]
    assert remote.urls == ["http://mcp.test/main/artifacts/sess-1/preview?path=samples.tsv"]


def test_resource_forwards_and_streams_the_bytes(client, remote, no_local_walk):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 1000
    remote.routes["/resource/tmp/x/8.png"] = (
        200, {"content-type": "image/png", "content-length": str(len(png))}, png
    )

    res = client.get("/resource/tmp/x/8.png")

    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.content == png  # streamed through unchanged
    assert remote.urls == ["http://mcp.test/main/resource/tmp/x/8.png"]


def test_resource_passes_range_through_as_206(client, remote, no_local_walk):
    remote.routes["/resource/x/8.png"] = (
        206, {"content-type": "image/png", "content-range": "bytes 1-3/7"}, b"PNG"
    )

    res = client.get("/resource/x/8.png", headers={"range": "bytes=1-3"})

    assert res.status_code == 206
    assert res.headers["content-range"] == "bytes 1-3/7"
    assert res.content == b"PNG"


def test_resource_hub_user_tree_is_proxied_when_remote(
    client, remote, no_local_walk, monkeypatch
):
    monkeypatch.setattr(session_server, "get_session", lambda *_a, **_k: None)
    png = b"\x89PNG\r\n\x1a\n"
    hub_path = (
        "/resource/abs/workdir/users/other-uid/.smart-cyto/"
        "sess-1/seurat_analysis-output/17.png"
    )
    remote.routes[hub_path] = (200, {"content-type": "image/png"}, png)

    res = client.get(hub_path)

    assert res.status_code == 200
    assert res.content == png
    assert remote.urls == ["http://mcp.test/main" + hub_path]


def test_resource_hub_path_still_checks_session_owner(
    client, remote, no_local_walk, monkeypatch
):
    monkeypatch.setattr(
        session_server, "get_session",
        lambda *_a, **_k: {"thread_id": "sess-1", "user_id": "someone-else"},
    )

    res = client.get(
        "/resource/abs/workdir/users/other-uid/.smart-cyto/"
        "sess-1/seurat_analysis-output/17.png"
    )

    assert res.status_code == 404
    assert res.json() == {"detail": "Session not found"}
    assert remote.urls == []


def test_resource_local_mode_rejects_users_tree(client, monkeypatch):
    monkeypatch.setattr(session_server, "REMOTE", None)

    res = client.get("/resource/users/other/8.png")

    assert res.status_code == 403


def test_head_answers_headers_only_with_the_remote_length(client, remote, no_local_walk):
    remote.routes["/resource/x/big.qs2"] = (
        200, {"content-type": "application/octet-stream", "content-length": "401000000"}, b""
    )

    res = client.head("/resource/x/big.qs2")

    assert res.status_code == 200
    assert res.headers["content-length"] == "401000000"
    assert res.headers["content-type"] == "application/octet-stream"


# -- 2. remote: status codes and bodies pass through -------------------------


def test_the_agent_never_buffers_the_remote_file(monkeypatch):
    """A real transport's stream is handed on unconsumed — not read into memory.

    `MockTransport` hands back pre-read responses (so every body asserts above
    still goes through the proxy), but it cannot show a live body being
    streamed; this fake does.
    """
    events = []

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "image/png", "content-length": "3"}
        has_redirect_location = False

        async def aiter_raw(self):
            events.append("raw")
            yield b"PNG"

        async def aclose(self):
            events.append("upstream closed")

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def build_request(self, *_args, **_kwargs):
            return None

        async def send(self, _request, stream=False, follow_redirects=True):
            events.append(("send", stream, follow_redirects))
            return FakeResponse()

        async def aclose(self):
            events.append("client closed")

    monkeypatch.setattr(session_server, "REMOTE", "http://mcp.test/main")
    monkeypatch.setattr(session_server.httpx, "AsyncClient", FakeClient)

    res = TestClient(session_server.app).get("/resource/x/8.png")

    assert res.status_code == 200
    assert res.content == b"PNG"
    # Streamed (not read whole), never followed, and closed on both ends.
    assert events[0] == ("send", True, False)
    assert events[1] == "raw"
    assert events[-2:] == ["upstream closed", "client closed"]


def test_a_remote_404_stays_a_404_with_its_body(client, remote):
    remote.routes["/artifacts/sess-1/preview"] = (
        404, {"content-type": "application/json"}, b'{"detail":"Artifact not found"}'
    )
    remote.routes["/artifacts/.."] = (
        404, {"content-type": "application/json"}, b'{"detail":"Session not found"}'
    )

    for url in ("/artifacts/sess-1/preview?path=nope.csv", "/artifacts/%2E%2E"):
        res = client.get(url)
        assert res.status_code == 404
        assert res.headers["content-type"] == "application/json"
        assert "detail" in res.json()


def test_every_status_is_forwarded_verbatim(client, remote, no_local_walk):
    for status in (400, 403, 500):
        remote.routes["/resource/x/f"] = (
            status, {"content-type": "text/plain"}, b"from the remote"
        )
        res = client.get("/resource/x/f")
        assert res.status_code == status
        assert res.content == b"from the remote"


def test_has_files_comes_from_the_remote_exists_probe(client, remote, monkeypatch, no_local_walk):
    monkeypatch.setattr(
        session_server, "list_sessions",
        lambda limit, offset: [{"thread_id": "with"}, {"thread_id": "empty"}],
    )
    remote.routes["/artifacts/with/exists"] = (
        200, {"content-type": "application/json"}, b'{"has_files": true}'
    )
    remote.routes["/artifacts/empty/exists"] = (
        200, {"content-type": "application/json"}, b'{"has_files": false}'
    )

    rows = client.get("/sessions").json()

    assert [r["has_files"] for r in rows] == [True, False], remote.urls
    assert remote.urls == [
        "http://mcp.test/main/artifacts/with/exists",
        "http://mcp.test/main/artifacts/empty/exists",
    ]


@pytest.mark.parametrize("status", [404, 405])
def test_has_files_falls_back_to_listing_on_missing_exists_route(
    client, remote, monkeypatch, no_local_walk, status
):
    monkeypatch.setattr(
        session_server, "list_sessions",
        lambda limit, offset: [{"thread_id": "with"}, {"thread_id": "empty"}],
    )
    remote.routes["/artifacts/with/exists"] = (
        status, {"content-type": "application/json"}, b'{"detail": "unavailable"}'
    )
    remote.routes["/artifacts/empty/exists"] = (
        status, {"content-type": "application/json"}, b'{"detail": "unavailable"}'
    )
    remote.routes["/artifacts/with"] = (
        200, {"content-type": "application/json"}, b'[{"name": "samples.tsv"}]'
    )
    remote.routes["/artifacts/empty"] = (
        200, {"content-type": "application/json"}, b"[]"
    )

    rows = client.get("/sessions").json()

    assert [r["has_files"] for r in rows] == [True, False], remote.urls
    assert remote.urls == [
        "http://mcp.test/main/artifacts/with/exists",
        "http://mcp.test/main/artifacts/with",
        "http://mcp.test/main/artifacts/empty/exists",
        "http://mcp.test/main/artifacts/empty",
    ]


def test_an_unreachable_remote_is_a_502(client, monkeypatch):
    monkeypatch.setattr(session_server, "REMOTE", "http://mcp.test/main")

    def refuse(*_args, **_kwargs):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(
        session_server.httpx, "AsyncClient",
        lambda *_a, **_k: AsyncClient(transport=MockTransport(refuse)),
    )
    assert client.get("/artifacts/sess-1").status_code == 502


# -- 3. local: no SC_MCP_SERVER, the same shapes as before --------------------


@pytest.fixture
def local(client, local_dir, monkeypatch):
    monkeypatch.setattr(session_server, "REMOTE", None)
    return client


def test_locally_the_listing_is_the_same_list(local):
    res = local.get("/artifacts/sess-1")

    assert res.status_code == 200
    body = res.json()
    assert [a["rel_path"] for a in body] == ["seurat_analysis-output/8.png", "samples.tsv"]
    assert {a["kind"] for a in body} == {"table", "plot"}
    assert body[0]["url"].startswith("/resource/")
    assert set(body[0]) == {"name", "rel_path", "url", "kind", "ext", "size", "mtime"}


def test_locally_the_preview_is_a_header_and_rows(local):
    body = local.get("/artifacts/sess-1/preview", params={"path": "samples.tsv"}).json()

    assert body["columns"] == ["Sample", "RNAData"]
    assert body["rows"] == [["s1", "/data/s1"]]
    assert body["previewable"] is True


def test_locally_the_resource_is_a_file_stream(local, local_dir):
    res = local.get("/resource" + str(local_dir / "seurat_analysis-output" / "8.png"))

    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.content == b"\x89PNG8"


def test_locally_the_refusals_keep_their_status_and_detail(local):
    assert local.get("/artifacts/%2E%2E").json() == {"detail": "Session not found"}
    assert local.get("/artifacts/sess-1/preview", params={"path": "../x"}).json() == {
        "detail": "Invalid path"
    }
    assert local.get("/resource/etc/passwd").status_code == 403
    assert local.get(f"/resource{local_dir}/nowhere.png").status_code == 404


# -- 4. the moved module: the MCP routes mirror the old endpoints -------------


@pytest.fixture
def mcp_client(local_dir):
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("artifacts-test", mount_path="/main")
    artifacts.register(mcp)
    with StarletteClient(mcp.streamable_http_app()) as client:
        yield client


def test_routes_sit_under_the_mount_path(mcp_client):
    paths = {route.path for route in main.mcp.streamable_http_app().routes}
    assert {
        "/main/resource/{path:path}",
        "/main/artifacts/{session_id}",
        "/main/artifacts/{session_id}/exists",
        "/main/artifacts/{session_id}/preview",
    } <= paths


def test_route_exists_checks_populated_empty_and_missing_sessions(mcp_client, local_dir):
    (local_dir.parent / "empty").mkdir()

    populated = mcp_client.get("/main/artifacts/sess-1/exists")
    assert (populated.status_code, populated.json()) == (200, {"has_files": True})

    empty = mcp_client.get("/main/artifacts/empty/exists")
    assert (empty.status_code, empty.json()) == (200, {"has_files": False})

    missing = mcp_client.get("/main/artifacts/nope/exists")
    assert (missing.status_code, missing.json()) == (200, {"has_files": False})


def test_route_listing_is_the_local_listing(mcp_client, local):
    remote_body = mcp_client.get("/main/artifacts/sess-1").json()
    local_body = local.get("/artifacts/sess-1").json()
    assert remote_body == local_body


def test_route_preview_matches_the_local_preview(mcp_client, local):
    url = "/artifacts/sess-1/preview?path=samples.tsv"
    assert mcp_client.get("/main" + url).json() == local.get(url).json()


def test_route_resource_streams_with_range_and_head(mcp_client, local_dir):
    url = "/main/resource" + str(local_dir / "seurat_analysis-output" / "8.png")
    assert mcp_client.get(url).status_code == 200

    full = mcp_client.get(url)
    assert (full.status_code, full.content, full.headers["content-type"]) == (
        200, b"\x89PNG8", "image/png"
    )
    part = mcp_client.get(url, headers={"range": "bytes=1-3"})
    assert part.status_code == 206
    assert part.content == b"PNG"
    head = mcp_client.head(url)
    assert head.status_code == 200
    assert head.headers["content-length"] == "5"
    assert head.content == b""


def test_route_refusals_use_the_old_statuses(mcp_client, local_dir):
    assert mcp_client.get("/main/resource/etc/passwd").status_code == 403
    # Containment runs before the existence check, so a missing file only
    # reaches 404 from inside the allowed tree.
    assert mcp_client.get(f"/main/resource{local_dir}/nowhere.png").status_code == 404
    assert mcp_client.get("/main/artifacts/nope").json() == []
    preview = mcp_client.get("/main/artifacts/sess-1/preview?path=../x")
    assert (preview.status_code, preview.json()) == (400, {"detail": "Invalid path"})
    assert mcp_client.get("/main/artifacts/nope/preview?path=x").status_code == 404


def test_the_mcp_tools_return_the_same_shapes(local):
    listing = artifacts.list_artifacts("sess-1")
    preview = artifacts.read_preview("sess-1", "samples.tsv")
    assert listing == local.get("/artifacts/sess-1").json()
    assert preview == local.get("/artifacts/sess-1/preview", params={"path": "samples.tsv"}).json()


def test_the_server_reexports_are_the_module_itself():
    for server_name, module_name in (
        ("session_directory", "session_directory"),
        ("collect_artifacts", "collect_artifacts"),
        ("classify_artifact", "classify_artifact"),
        ("preview_artifact", "_preview"),
        ("_preview_path", "_preview_path"),
    ):
        assert getattr(session_server, server_name) is getattr(artifacts, module_name)
    assert session_server.MAX_ARTIFACT_DEPTH == artifacts.MAX_ARTIFACT_DEPTH
    assert session_server.PREVIEW_MAX_BYTES == artifacts.PREVIEW_MAX_BYTES
    assert session_server.PREVIEW_MAX_ROWS == artifacts.PREVIEW_MAX_ROWS
