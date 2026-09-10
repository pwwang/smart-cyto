"""Tests for the gene-drop warning on feature-based calls.

A feature-taking Seurat function silently ignores features that are not in
the object; the result should say which. Needs R + Seurat + biopipen.utils,
like the rest of the R-backed suite.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server import main
from src.mcp_server.utils import call_rfunction, workdir

PERSIST_R = Path(__file__).parent.parent / "seurat" / "seurat_persist.R"

pytestmark = pytest.mark.asyncio

FEATURES = ["g1", "g2", "g3", "g4"]


@pytest.fixture(scope="module", autouse=True)
def seurat_available():
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")
    result = subprocess.run(
        ["Rscript", "-e",
         "library(Seurat); library(biopipen.utils); library(jsonlite)"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        pytest.skip(
            "Seurat/biopipen.utils not installed: " + result.stderr.strip()[-300:]
        )


async def _seed_object(session_id):
    """A 4-gene object named g1..g4, with the persist helper sourced."""
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    await call_rfunction(
        rfunction=".setup",
        args={"code": (
            "counts <- matrix(1:32, nrow = 4, ncol = 8, "
            "dimnames = list(paste0('g', 1:4), paste0('c', 1:8)))\n"
            "seurat_obj <- SeuratObject::CreateSeuratObject(counts)\n"
        )},
        tag="seurat_analysis",
        setup=(
            f"library(Seurat)\n"
            f"source('{PERSIST_R}')\n"
            f"smartcyto_register_qs2('{qs2_file}')\n"
        ),
        force_setup=True,
        session_id=session_id,
    )
    return qs2_file


# -- the extraction helper --------------------------------------------------


async def test_only_feature_params_are_inspected():
    """`group.by` and friends must not be mistaken for features."""
    assert main._feature_names({"group.by": "seurat_clusters"}) == []
    assert main._feature_names({"dims": "r:1:30"}) == []


async def test_feature_forms_the_agent_writes():
    assert main._feature_names({"features": ["g1", "g2"]}) == ["g1", "g2"]
    # Nested list — AddModuleScore's list(c(...)).
    assert main._feature_names({"features": [["g1", "g2"]]}) == ["g1", "g2"]
    # An R expression with quoted names.
    assert main._feature_names(
        {"features": "r:c('g1', 'g2', \"g3\")"}
    ) == ["g1", "g2", "g3"]
    assert main._feature_names({"genes": "g1"}) == ["g1"]


# -- the warning ------------------------------------------------------------


async def test_present_features_do_not_warn(session_id):
    """A successful call naming only real features gains no warning."""
    await _seed_object(session_id)

    result = await main.call_seurat_function(
        function_name="PercentageFeatureSet",
        params='{"features": "r:c(\'g1\', \'g2\')", "col.name": "pct_real"}',
        session_id=session_id,
    )

    assert result["status"] == "success", result
    assert "missing_features" not in result
    assert "not present in the object" not in result.get("note", "")


async def test_absent_feature_warns_without_failing_the_call(session_id):
    """The G-warning scenario: one real gene and one that is not there."""
    await _seed_object(session_id)

    result = await main.call_seurat_function(
        function_name="PercentageFeatureSet",
        params=(
            '{"features": "r:c(\'g1\', \'NOT_A_GENE\')", '
            '"col.name": "pct_mixed"}'
        ),
        session_id=session_id,
    )

    # The call still succeeded — PercentageFeatureSet adds a metadata column,
    # so it is a modifying call, and the warning is additive to its note.
    assert result["status"] == "success", result
    assert result["object_modified"] is True
    assert result["missing_features"] == ["NOT_A_GENE"]
    assert "ignored 1 requested feature" in result["note"]
    assert "NOT_A_GENE" in result["note"]
    # The modification's own note is kept, not replaced by the warning.
    assert "Seurat object updated" in result["note"]


async def test_all_features_absent_warns_about_each(session_id):
    """Every absent feature is named, not just the first."""
    await _seed_object(session_id)

    result = await main.call_seurat_function(
        function_name="PercentageFeatureSet",
        params=(
            '{"features": "r:c(\'NOPE_1\', \'g1\', \'NOPE_2\')", '
            '"col.name": "pct_multi"}'
        ),
        session_id=session_id,
    )

    assert result["status"] == "success", result
    assert result["missing_features"] == ["NOPE_1", "NOPE_2"]
    assert "ignored 2 requested feature" in result["note"]


async def test_warning_never_turns_an_error_into_a_success(session_id):
    """An R error is still an error — no warning, no missing_features key."""
    await _seed_object(session_id)

    result = await main.call_seurat_function(
        function_name="NoSuchSeuratFunction",
        params='{"features": ["g1"]}',
        session_id=session_id,
    )

    assert result["status"] == "error"
    assert "missing_features" not in result


async def test_no_object_means_no_warning(session_id):
    """Not loaded yet: the helper reports nothing, and the call still works."""
    # No _seed_object — the session has no seurat_obj in its R session.
    result = await main.run_r_code(code="40 + 2", session_id=session_id)
    assert result["content"] == 42  # unrelated call, just warms the daemon

    missing = await main._missing_features(
        ["g1"], "seurat_analysis", "library(Seurat)\n", session_id
    )
    assert missing == []
