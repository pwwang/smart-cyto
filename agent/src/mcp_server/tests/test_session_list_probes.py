"""The ``/sessions`` listing's remote ``has_files`` probes: fan-out, fail-fast.

With ``SC_MCP_SERVER`` set every row costs one HTTP round trip to the hub. These
tests pin the three properties that keep a 30-row listing fast when the hub is
healthy and fast when it is not:

- probes run concurrently (bounded), not one row at a time;
- a transport-level failure on the first probe short-circuits the rest, and
  the next request probes again;
- each probe has a short timeout, so a silent hub cannot cost N × 10 s.
"""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from src import session_server

# Bound before any test patches `session_server.httpx.AsyncClient`.
AsyncClient = httpx.AsyncClient


def _rows(n: int) -> list[dict]:
    return [{"thread_id": f"s{i}"} for i in range(n)]


class RecordingTransport(httpx.AsyncBaseTransport):
    """Records max in-flight requests; optionally answers slowly or refuses."""

    def __init__(self, delay: float = 0.0, fail: bool = False) -> None:
        self.delay = delay
        self.fail = fail
        self.urls: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.fail:
                raise httpx.ConnectError("connection refused", request=request)
            await asyncio.sleep(self.delay)
            if request.url.path.endswith("/exists"):
                return httpx.Response(200, json={"has_files": False})
            return httpx.Response(200, json=[])
        finally:
            self.in_flight -= 1


class FallbackFailureTransport(httpx.AsyncBaseTransport):
    """Returns 404 on /exists, then fails or hangs on the listing fallback."""

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.urls: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        if request.url.path.endswith("/exists"):
            return httpx.Response(404, json={"detail": "Not Found"})
        if self.mode == "error":
            raise httpx.ConnectError("connection refused", request=request)
        timeouts = [v for v in (request.extensions.get("timeout") or {}).values() if v]
        await asyncio.sleep((max(timeouts) if timeouts else 10) + 0.5)
        return httpx.Response(200, json=[])


class HangingTransport(httpx.AsyncBaseTransport):
    """Never answers within the client's timeout, like a hung hub socket."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        timeouts = [v for v in (request.extensions.get("timeout") or {}).values() if v]
        await asyncio.sleep((max(timeouts) if timeouts else 10) + 0.5)
        return httpx.Response(200, json=[])


@pytest.fixture
def client():
    return TestClient(session_server.app)


def _point_at(monkeypatch, transport):
    monkeypatch.setattr(session_server, "REMOTE", "http://mcp.test/main")
    monkeypatch.setattr(
        session_server.httpx,
        "AsyncClient",
        lambda *_a, **_k: AsyncClient(transport=transport),
    )


def test_remote_probes_run_concurrently(client, monkeypatch):
    monkeypatch.setattr(
        session_server, "list_sessions", lambda limit, offset: _rows(8)
    )
    transport = RecordingTransport(delay=0.1)
    _point_at(monkeypatch, transport)

    start = time.monotonic()
    rows = client.get("/sessions").json()
    elapsed = time.monotonic() - start

    assert len(rows) == 8
    assert all(r["has_files"] is False for r in rows)
    assert transport.max_in_flight > 1
    # Well under the serial estimate (8 × 0.1 s = 0.8 s).
    assert elapsed < 0.5 * 8 * 0.1


def test_unreachable_hub_fails_fast_and_probes_again_next_request(
    client, monkeypatch
):
    monkeypatch.setattr(
        session_server, "list_sessions", lambda limit, offset: _rows(8)
    )
    transport = RecordingTransport(fail=True)
    _point_at(monkeypatch, transport)

    start = time.monotonic()
    rows = client.get("/sessions").json()
    elapsed = time.monotonic() - start

    assert elapsed < 2.5
    assert len(rows) == 8
    assert all(r["has_files"] is False for r in rows)
    assert len(transport.urls) == 1

    # No permanent negative memo: the next listing probes once more.
    client.get("/sessions")
    assert len(transport.urls) == 2


def test_a_hanging_probe_times_out_shortly(client, monkeypatch):
    monkeypatch.setattr(
        session_server, "list_sessions", lambda limit, offset: _rows(3)
    )
    transport = HangingTransport()
    _point_at(monkeypatch, transport)

    start = time.monotonic()
    rows = client.get("/sessions").json()
    elapsed = time.monotonic() - start

    assert elapsed < 5.0
    assert len(rows) == 3
    assert all(r["has_files"] is False for r in rows)
    assert len(transport.urls) == 1


def test_remote_probes_allow_more_than_ten_in_flight(client, monkeypatch):
    monkeypatch.setattr(
        session_server, "list_sessions", lambda limit, offset: _rows(20)
    )
    transport = RecordingTransport(delay=0.1)
    _point_at(monkeypatch, transport)

    rows = client.get("/sessions").json()

    assert len(rows) == 20
    assert all(r["has_files"] is False for r in rows)
    assert transport.max_in_flight > 10


@pytest.mark.parametrize("mode", ["error", "hang"])
def test_fallback_failure_marks_hub_unreachable_and_short_circuits(
    client, monkeypatch, mode
):
    monkeypatch.setattr(
        session_server, "list_sessions", lambda limit, offset: _rows(3)
    )
    transport = FallbackFailureTransport(mode=mode)
    _point_at(monkeypatch, transport)

    start = time.monotonic()
    rows = client.get("/sessions").json()
    elapsed = time.monotonic() - start

    assert elapsed < 5.0
    assert len(rows) == 3
    assert all(r["has_files"] is False for r in rows)
    assert transport.urls == [
        "http://mcp.test/main/artifacts/s0/exists",
        "http://mcp.test/main/artifacts/s0",
    ]
