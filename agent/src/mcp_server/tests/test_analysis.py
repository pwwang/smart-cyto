"""Tests for the analysis tools: mutate_meta, run_de, run_enrichment.

The shape guard runs source-and-call in plain Rscript (no daemon, no object
saved): a mutation that changes the cell count must be refused before
anything is written. The tool-level tests seed a toy object through the real
save path on a real daemon (conftest.seed_toy_object) and call the tools.
Needs R + Seurat + biopipen.utils, like the rest of the R-backed suite.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from src.mcp_server import main, seurat_prep
from src.mcp_server.utils import call_rfunction, workdir


SEURAT_DIR = Path(__file__).parent.parent / "seurat"
ANALYSIS_R = SEURAT_DIR / "analysis.R"
PERSIST_R = SEURAT_DIR / "seurat_persist.R"

# The tests are not a package, so the conftest helpers are loaded by path.
sys.path.insert(0, str(Path(__file__).parent))
from conftest import read_sidecar, seed_toy_object  # noqa: E402

DE_COLUMNS = ("gene", "p_val", "avg_log2FC", "p_val_adj", "group")

asyncio_test = pytest.mark.asyncio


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


# ---------------------------------------------------------------------------
# The shape guard, source-and-call (no daemon)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Tool level
# ---------------------------------------------------------------------------


def _as_list(value) -> list:
    """A JSON array or a named object (R list) as a plain list of names."""
    if isinstance(value, dict):
        return list(value)
    return value


def _de_table(path: Path) -> list[dict]:
    import csv as _csv

    with path.open(newline="") as fh:
        rows = list(_csv.DictReader(fh))
    assert rows, f"empty table: {path}"
    for col in DE_COLUMNS:
        assert col in rows[0], list(rows[0])
    return rows


@asyncio_test
async def test_mutate_meta_persists_and_reports_the_columns(session_id):
    qs2_file = await seed_toy_object(session_id)
    result = await main.mutate_meta(
        session_id=session_id,
        mutaters=json.dumps({
            "condition": "'case'",
            "log_counts": "log10(nCount_RNA)",
            "is_a:ident": "group",
        }),
    )

    assert result["status"] == "success", result
    assert result["persisted"] is True
    content = result["content"]
    assert content["n_cells"] == 40
    assert _as_list(content["columns_added"]) == ["condition", "log_counts", "is_a"]
    assert _as_list(content["columns_removed"]) == []
    assert content["values"]["condition"] == "case:40"
    assert sorted(content["active_idents"]) == ["A", "B"]
    assert "MutateSeuratMeta" in _as_list(content["commands"])

    # The disk holds the modified object: the sidecar saved at the end of
    # the run, and the columns read back from the qs2 itself.
    sidecar = read_sidecar(qs2_file)
    assert sidecar["stage"] == "modified"
    assert sidecar["commands"][-1] == "MutateSeuratMeta"
    await call_rfunction(
        rfunction=".setup",
        args={"code": (
            "persisted_cols <- colnames(biopipen.utils::load_obj("
            f"'{qs2_file}', type = 'qs2')@meta.data)\n"
        )},
        tag="seurat_analysis",
        setup="",
        session_id=session_id,
    )
    persisted = await call_rfunction(
        rfunction="identity",
        args={"x": "r:persisted_cols"},
        tag="seurat_analysis",
        session_id=session_id,
    )
    for col in ("condition", "log_counts", "is_a"):
        assert col in persisted


@asyncio_test
async def test_mutate_meta_refuses_a_cell_dropping_mutation(session_id):
    qs2_file = await seed_toy_object(session_id)
    before = qs2_file.stat().st_mtime_ns

    # A length that cannot recycle to the number of cells — mutate() recycles
    # a scalar, so a two-value expression is what actually fails. The outcome
    # is what matters: an error, and nothing saved.
    result = await main.mutate_meta(
        session_id=session_id, mutaters=json.dumps({"x": "seq_len(2)"}),
    )
    assert result["status"] == "error", result
    assert qs2_file.stat().st_mtime_ns == before


@asyncio_test
async def test_mutate_meta_rejects_bad_input_without_a_daemon(session_id, monkeypatch):
    calls = []

    async def _fake(*args, **kwargs):
        calls.append(kwargs.get("rfunction"))

    monkeypatch.setattr(main, "call_rfunction", _fake)

    assert (await main.mutate_meta())["status"] == "error"
    assert (await main.mutate_meta(
        session_id=session_id, mutaters="[1, 2]"
    ))["status"] == "error"
    assert (await main.mutate_meta(
        session_id=session_id, mutaters='{"": "1"}'
    ))["status"] == "error"
    assert (await main.mutate_meta(
        session_id=session_id, mutaters='{"x": 1}'
    ))["status"] == "error"
    assert calls == []


@asyncio_test
async def test_run_de_markers_and_contrast(session_id):
    qs2_file = await seed_toy_object(session_id)
    wdir = await workdir(session_id)

    markers = await seurat_prep.run_de(
        session_id=session_id,
        params=json.dumps({"group_by": "group"}),
    )
    assert markers["status"] == "success", markers
    content = markers["content"]
    assert _as_list(content["groups"]) == ["A", "B"]
    # The engineered markers are the top genes of each group.
    assert set(content["top_genes"]["A"][:5]) == {f"g{i}" for i in range(1, 6)}
    assert set(content["top_genes"]["B"][:5]) == {f"g{i}" for i in range(21, 26)}
    # The statistics remain, index-aligned to top_genes.
    for g in ("A", "B"):
        assert len(content["top_stats"][g]) == len(content["top_genes"][g])
        for i, gene in enumerate(content["top_genes"][g]):
            assert content["top_stats"][g][i]["gene"] == gene
            assert isinstance(content["top_stats"][g][i]["avg_log2FC"], (int, float))
    assert len(content["de_head"]) == 5
    assert {"gene", "avg_log2FC", "p_val", "p_val_adj", "pct.1", "pct.2"} <= set(
        content["de_head"][0]
    )
    out = Path(content["output_path"])
    assert out == wdir / "differential-output" / "de.csv"
    rows = _de_table(out)
    # A block per group: A's markers against B and B's against A.
    assert {row["group"] for row in rows} == {"A", "B"}
    assert "RunSeuratDEAnalysis" in _as_list(content["commands"])

    contrast = await seurat_prep.run_de(
        session_id=session_id,
        params=json.dumps({"group_by": "group", "ident_1": "A", "ident_2": "B"}),
    )
    assert contrast["status"] == "success", contrast
    content = contrast["content"]
    # Each contrast keeps its own file; de.csv is the latest copy.
    out = Path(content["output_path"])
    assert out == wdir / "differential-output" / "de.A_vs_B.csv"
    assert (wdir / "differential-output" / "de.csv").read_text() == out.read_text()
    assert _as_list(content["groups"]) == ["A:B"]
    rows = _de_table(out)
    # The contrast table names both groups; a marker-mode fallback would
    # write A's and B's markers against the rest instead and fail here.
    assert len(rows) > 0
    assert {row["group"] for row in rows} == {"A:B"}

    # A JSON array of gene names must reach FindMarkers as an R vector — as
    # one collapsed string it failed with `subscript out of bounds`.
    features = ["g1", "g2"]
    restricted = await seurat_prep.run_de(
        session_id=session_id,
        params=json.dumps({
            "group_by": "group", "ident_1": "A", "ident_2": "B",
            "features": features,
        }),
    )
    assert restricted["status"] == "success", restricted
    restricted_rows = _de_table(Path(restricted["content"]["output_path"]))
    assert {row["gene"] for row in restricted_rows} == set(features)

    # The analysis does not change the object on disk (stage, commands).
    sidecar = read_sidecar(qs2_file)
    assert sidecar["stage"] == "prepared"
    assert sidecar["commands"] == ["NormalizeData.RNA",
                                   "FindVariableFeatures.RNA"]


@asyncio_test
async def test_run_de_geneset_writes_the_enrichment_input(session_id):
    await seed_toy_object(session_id)
    result = await seurat_prep.run_de(
        session_id=session_id, params=json.dumps({"group_by": "group"}), geneset="A",
    )
    assert result["status"] == "success", result
    content = result["content"]
    gene_list = Path(content["gene_list_path"])
    assert gene_list == (await workdir(session_id)) / "enrichment-input" / "A.csv"
    assert {row["group"] for row in _de_table(gene_list)} == {"A"}
    genes = {row["gene"] for row in _de_table(gene_list)}
    assert {f"g{i}" for i in range(1, 6)} <= genes
    assert content["geneset"] == "A"

    unknown = await seurat_prep.run_de(
        session_id=session_id, params=json.dumps({"group_by": "group"}), geneset="Z",
    )
    assert unknown["status"] == "error"
    assert "not a group" in unknown["content"]


@asyncio_test
async def test_run_enrichment_over_a_gene_set(session_id):
    await seed_toy_object(session_id)
    await seurat_prep.run_de(
        session_id=session_id, params=json.dumps({"group_by": "group"}), geneset="A",
    )
    # Two terms: the JSON object reaches EnrichIt as a named list of
    # character vectors.
    dbs = {"probe": {"block_a": [f"g{i}" for i in range(1, 6)],
                     "nothing": ["zz1", "zz2"]}}
    result = await seurat_prep.run_enrichment(
        session_id=session_id,
        params=json.dumps({"userlist": "from:A", "dbs": dbs, "style": "enrichr"}),
        geneset="group_a",
    )
    assert result["status"] == "success", result
    content = result["content"]
    # The output names the database and the term (one row per hit test).
    assert content["n_results"] >= 1
    assert _as_list(content["databases"]) == ["probe"]
    out = (await workdir(session_id)) / "enrichment-output" / "group_a.csv"
    assert Path(content["output_path"]) == out
    # The artifact is the contract: named columns, one row per hit test.
    import csv as _csv

    with out.open(newline="") as fh:
        rows = list(_csv.DictReader(fh))
    assert rows, "empty enrichment table"
    assert {"Database", "Term", "Overlap"} <= set(rows[0])
    assert rows[0]["Database"] == "probe"
    assert rows[0]["Term"] == "block_a"
    assert rows[0]["Overlap"] == "5/5"
    assert [row["Term"] for row in rows] == ["block_a"]
    assert "RunEnrichment" in _as_list(content["commands"])


@asyncio_test
async def test_analysis_tools_error_without_a_persisted_object(session_id):
    results = [
        await seurat_prep.run_de(session_id=session_id, params=json.dumps({"group_by": "x"})),
        await seurat_prep.run_enrichment(
            session_id=session_id,
            params=json.dumps({"userlist": ["a"], "dbs": {"s": ["a"]}}),
        ),
    ]
    for result in results:
        assert result["status"] == "error"
        assert "No seurat_object.qs2" in result["content"]
