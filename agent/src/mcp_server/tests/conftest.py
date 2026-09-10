"""Test fixtures for the MCP server R daemon tests."""

import re
import shutil
import subprocess
import uuid

import pytest

from src.config import MCP_WORKDIR


@pytest.fixture(scope="session", autouse=True)
def r_available():
    """Skip all tests if Rscript or required R packages are not available."""
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")

    result = subprocess.run(
        ["Rscript", "-e", "library(RSQLite); library(DBI); library(jsonlite)"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if result.returncode != 0:
        pytest.skip(
            f"Required R packages not installed (RSQLite, DBI, jsonlite): "
            f"{result.stderr.strip()}"
        )

    yield

    # Each daemon keeps its loaded Seurat object resident (~1 GB); one test
    # run spawns one per session, so leaving them behind OOMs the machine.
    # Their DBs live under the pytest tmp dir, which the pattern keys on —
    # a developer's own daemon (running against ./workdir) is left alone.
    subprocess.run(
        ["pkill", "-f", r"daemon\.R .*pytest-of-"], check=False
    )


@pytest.fixture(autouse=True)
def reap_test_daemons(tmp_path):
    """Kill the R daemons this test spawned, immediately after it finishes.

    A daemon holds its loaded Seurat object resident (~1 GB) and only exits
    after its idle timeout, so waiting for session end keeps every daemon of
    the run alive at once — enough of them OOM the machine. The daemon's
    command line carries its SQLite DB path, which lives under this test's
    tmp_path (``<tmp_path>/.smart-cyto/<session_id>/<tag>.db``), so matching
    on the ``.smart-cyto`` directory scopes the kill to the daemons this test
    spawned and leaves a developer's own daemon (running against ./workdir)
    alone.
    """
    yield

    subprocess.run(
        ["pkill", "-f", re.escape(str(tmp_path / ".smart-cyto"))],
        check=False,
    )


@pytest.fixture
def session_id():
    """Unique session ID for test isolation."""
    return f"test_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def test_tag(request):
    """Unique tag derived from the test function name."""
    name = request.node.name.replace("[", "_").replace("]", "_")
    return f"test_{name}"


@pytest.fixture(autouse=True)
def patch_workdir(monkeypatch, tmp_path):
    """Redirect MCP_WORKDIR to a temp directory for test isolation."""
    monkeypatch.setattr(
        "src.mcp_server.utils.MCP_WORKDIR",
        str(tmp_path),
    )
