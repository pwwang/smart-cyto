"""Tests for the atomic load → QC → contamination → doublets stage tools.

The stages run on a real daemon against a toy grouped 10X dataset — the
same one the load test uses — so load_seurat is exercised end to end and
the later stages build on what it persisted. Needs R + Seurat +
biopipen.utils, like the rest of the R-backed suite.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server import seurat_qc
from src.mcp_server.utils import call_rfunction, workdir, write_samples_table

# LoadSeuratSamples reads 10X/ParseBio directories or .h5 files (not RDS),
# so each sample is a CellRanger-style triple: matrix, barcodes, features.
def _has_celda() -> bool:
    """decontX needs celda; it is optional in this R environment."""
    if shutil.which("Rscript") is None:
        return False
    try:
        return subprocess.run(
            ["Rscript", "-e",
             'quit(status=if (requireNamespace("celda", quietly=TRUE)) 0 else 1)'],
            capture_output=True, timeout=60,
        ).returncode == 0
    except Exception:
        return False


needs_celda = pytest.mark.skipif(not _has_celda(), reason="celda is required by decontX")


WRITE_SAMPLE_R = """
set.seed({seed})
n_genes <- 50
n_cells <- 30
counts <- matrix(rpois(n_genes * n_cells, 1), nrow = n_genes, ncol = n_cells)
marker <- as.integer(strsplit('{markers}', ',')[[1]]) + 1
counts[marker, 1:10] <- counts[marker, 1:10] + 40
genes <- c(paste0('g', 1:46), 'MT-1', 'MT-2', 'MT-3', 'RPL1')
dir.create('{path}')
Matrix::writeMM(Matrix::Matrix(counts, sparse = TRUE),
                file.path('{path}', 'matrix.mtx'))
system2('gzip', file.path('{path}', 'matrix.mtx'))
writeLines(paste0('{name}_c', seq_len(n_cells)),
           file.path('{path}', 'barcodes.tsv.gz'))
writeLines(paste0(genes, '\\t', genes, '\\tGene Expression'),
           gzfile(file.path('{path}', 'features.tsv.gz')))
"""


@pytest.fixture(scope="module", autouse=True)
def seurat_available():
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")
    result = subprocess.run(
        ["Rscript", "-e", "library(Seurat); library(biopipen.utils)"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        pytest.skip(
            "Seurat/biopipen.utils not installed: " + result.stderr.strip()[-300:]
        )


async def _write_samples(session_id, tmp_path) -> None:
    import pandas as pd

    samples = []
    for seed, (name, markers) in enumerate((("A", "0,1,2"), ("B", "10,11,12"))):
        path = tmp_path / name
        code = WRITE_SAMPLE_R.format(
            seed=seed, markers=markers, path=path, name=name
        )
        result = subprocess.run(
            ["Rscript", "-e", f"suppressMessages(library(Matrix))\n{code}"],
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert result.returncode == 0, result.stderr[-2000:]
        samples.append(name)
    table = pd.DataFrame({
        "Sample": samples,
        "RNAData": [str(tmp_path / s) for s in samples],
        "Format": ["10X", "10X"],
    })
    await write_samples_table(table, session_id)


def _sidecar(qs2_file: Path) -> dict:
    return json.loads(qs2_file.with_suffix(".json").read_text())


# ---------------------------------------------------------------------------
# Argument handling (pure Python — fails before any daemon call)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_every_stage_requires_a_session():
    results = [
        await seurat_qc.load_seurat(),
        await seurat_qc.run_qc(),
        await seurat_qc.run_contam_correction(),
        await seurat_qc.run_doublet_detection(),
    ]
    for result in results:
        assert result["status"] == "error"
        assert "session_id" in result["content"]


@pytest.mark.asyncio
async def test_stages_reject_bad_params(session_id):
    for tool in (
        seurat_qc.load_seurat,
        seurat_qc.run_qc,
        seurat_qc.run_contam_correction,
        seurat_qc.run_doublet_detection,
    ):
        assert (await tool(session_id=session_id, params="[1]"))["status"] == "error"
        result = await tool(session_id=session_id, params='{"not_an_arg": 1}')
        assert result["status"] == "error"


@pytest.mark.asyncio
async def test_load_rejects_samples_in_params(session_id):
    result = await seurat_qc.load_seurat(
        session_id=session_id, params='{"samples": ["A"]}',
    )
    assert result["status"] == "error"
    assert "`samples`" in result["content"]


# ---------------------------------------------------------------------------
# The stage flow (real daemon)
# ---------------------------------------------------------------------------


@needs_celda
@pytest.mark.asyncio
async def test_load_then_qc_then_contam(session_id, tmp_path):
    await _write_samples(session_id, tmp_path)
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"

    # Later stages refuse until an object exists.
    early = await seurat_qc.run_qc(session_id=session_id)
    assert early["status"] == "error"
    assert "No seurat_object.qs2" in early["content"]

    # Load only (one sample); nothing QC'd yet.
    loaded = await seurat_qc.load_seurat(session_id=session_id, samples='["A"]')
    assert loaded["status"] == "success", loaded
    assert loaded["content"]["n_samples"] == 1
    assert loaded["content"]["n_cells"] == 30
    assert loaded["persisted"] is True
    assert _sidecar(qs2_file)["stage"] == "loaded"
    probe = (await _probe(qs2_file))[0]
    assert probe["n_cells"] == 30
    # Loaded, not QC'd: no QC metrics or `.QC` column yet.
    assert probe["has_percent_mt"] is False and probe["has_QC"] is False

    # QC adds metrics and `.QC`, does not drop cells.
    qc = await seurat_qc.run_qc(
        session_id=session_id,
        params=json.dumps({"cell_qc": "nFeature_RNA > 10"}),
    )
    assert qc["status"] == "success", qc
    assert qc["content"]["n_cells"] == 30
    assert qc["content"]["n_cells_failing"] == 0
    assert "PerformSeuratQC" in qc["content"]["commands"]
    assert _sidecar(qs2_file)["stage"] == "modified"

    # Contamination.
    contam = await seurat_qc.run_contam_correction(
        session_id=session_id, params=json.dumps({"method": "decontx"}),
    )
    assert contam["status"] == "success", contam
    assert contam["content"]["method"] == "decontx"
    assert contam["content"]["n_cells"] == 30

    # The stages recorded themselves, in order, in the object's commands.
    assert "PerformSeuratQC" in contam["content"]["commands"]


async def _probe(qs2_file: Path) -> list[dict]:
    """Reload the persisted object in a one-shot Rscript: its shape and the
    QC columns it does or does not have."""
    script = (
        "suppressMessages(library(Seurat))\n"
        f"obj <- biopipen.utils::load_obj('{qs2_file}', type = 'qs2')\n"
        "cols <- colnames(obj@meta.data)\n"
        "cat(sprintf('{\"n_cells\": %d, \"has_percent_mt\": %s, "
        "\"has_QC\": %s}', ncol(obj), tolower('percent.mt' %in% cols), "
        "tolower('.QC' %in% cols)))\n"
    )
    result = subprocess.run(
        ["Rscript", "-e", script], capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return [json.loads(result.stdout.strip().splitlines()[-1])]
