"""Test fixtures for the MCP server R daemon tests."""

import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from src.config import MCP_WORKDIR
from src.mcp_server.utils import call_rfunction, workdir

PERSIST_R = Path(__file__).parent.parent / "seurat" / "seurat_persist.R"

# A two-group toy object: block A is marked by g1-g5, block B by g21-g25.
TOY_OBJECT_R = """
set.seed(1)
counts <- matrix(
  rpois(30 * 40, 1), nrow = 30, ncol = 40,
  dimnames = list(paste0('g', 1:30), paste0('c', 1:40))
)
grp <- rep(c('A', 'B'), each = 20)
for (k in c('A', 'B')) {
  cells <- which(grp == k)
  genes <- if (k == 'A') 1:5 else 21:25
  counts[genes, cells] <- counts[genes, cells] + 30
}
seurat_obj <- Seurat::CreateSeuratObject(counts)
seurat_obj <- Seurat::NormalizeData(seurat_obj, verbose = FALSE)
seurat_obj <- Seurat::FindVariableFeatures(seurat_obj, verbose = FALSE)
seurat_obj$group <- factor(grp)
"""


async def seed_toy_object(session_id, extra_r: str = "") -> Path:
    """Persist the toy object (plus ``extra_r``) through the real save path —
    ``smartcyto_save_seurat``, which writes the sidecar — and return qs2 path."""
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    setup = (
        f"library(Seurat)\n"
        f"source('{PERSIST_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
        f"{TOY_OBJECT_R}"
        f"{extra_r}"
        f"smartcyto_save_seurat('{qs2_file}', stage = 'prepared')\n"
    )
    await call_rfunction(
        rfunction=".setup",
        args={"code": ""},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    )
    return qs2_file


def read_sidecar(qs2_file: Path) -> dict:
    return json.loads(qs2_file.with_suffix(".json").read_text())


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


@pytest.fixture(autouse=True)
def _deterministic_auth(monkeypatch):
    """Tests must not inherit the developer's `.env` auth settings.

    `agent/../.env` sets SC_AUTH_MODE=required, which makes every unauthenticated
    test client answer 401. The mode is read per request via `src.users.auth_mode`,
    so pinning it here is enough. Tests that need a specific mode (test_isolation)
    still override it with their own `monkeypatch.setenv`.
    """
    monkeypatch.setenv("SC_AUTH_MODE", "off")
    monkeypatch.setenv("SC_TRUST_AGENT_HEADER", "false")
    monkeypatch.setenv("SC_INTERNAL_TOKEN", "test-internal-token")
