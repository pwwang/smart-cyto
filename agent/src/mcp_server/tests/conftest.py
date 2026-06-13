"""Test fixtures for the MCP server R daemon tests."""

import os
import shutil
import tempfile
import uuid

import pytest

from src.config import MCP_WORKDIR


@pytest.fixture(scope="session")
def r_available():
    """Skip all tests if Rscript or required R packages are not available."""
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")

    import subprocess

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


@pytest.fixture
def session_id():
    """Unique session ID for test isolation."""
    return f"test_{uuid.uuid4().hex[:12]}"


@pytest.fixture
def test_tag(request):
    """Unique tag derived from the test function name."""
    name = request.node.name.replace("[", "_").replace("]", "_")
    return f"test_{name}"


@pytest.fixture
def db_path(tmp_path, test_tag):
    """Path to the test SQLite database."""
    return str(tmp_path / f"{test_tag}.db")


@pytest.fixture(autouse=True)
def patch_workdir(monkeypatch, tmp_path):
    """Redirect MCP_WORKDIR to a temp directory for test isolation."""
    workdir_root = tmp_path / ".smart-cyto-test"
    workdir_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "src.mcp_server.utils.MCP_WORKDIR",
        str(tmp_path),
    )
    # Also patch the module-level MCP_WORKDIR import in utils
    monkeypatch.setattr(
        "src.mcp_server.utils.MCP_WORKDIR",
        str(tmp_path),
    )
