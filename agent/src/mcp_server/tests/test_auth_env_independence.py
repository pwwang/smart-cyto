"""The test suite must not inherit the developer's `.env` auth settings.

`agent/../.env` sets SC_AUTH_MODE=required. Before `_deterministic_auth` in
conftest.py, that made every unauthenticated test client answer 401 and took out
50 unrelated tests.
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from src import session_server, users
from src.mcp_server import artifacts
from starlette.testclient import TestClient


@pytest.fixture(autouse=True)
def data_dir(monkeypatch, tmp_path):
    """Point the server's data dir at a temp tree."""
    monkeypatch.setattr(artifacts.utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def client():
    return TestClient(session_server.app)


def test_the_suite_runs_with_auth_off_even_when_env_asks_for_required():
    # `_deterministic_auth` in conftest.py pins the mode for the whole session. The
    # developer's `agent/../.env` sets SC_AUTH_MODE=required; without the pin this
    # returns "required" and every unauthenticated client gets a 401.
    # Do not set the variable here: a test-local override would beat the fixture and
    # prove nothing.
    assert users.auth_mode() == "off"


def test_an_unauthenticated_artifacts_request_is_not_refused(client, data_dir):
    (data_dir / ".smart-cyto" / "fresh").mkdir(parents=True)
    response = client.get("/artifacts/fresh")
    assert response.status_code == 200
    assert response.json() == []
