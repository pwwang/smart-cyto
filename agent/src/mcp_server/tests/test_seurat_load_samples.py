"""Regression tests for numeric-looking Sample labels in load_seurat.

GSE267209's sample labels ("71", "77", ...) read back from samples.tsv as
integers in R's read.csv. With samples omitted (NULL), LoadSeuratSamples
defaults to meta$Sample and passes an integer `sam` to
CreateSeuratObject(project = sam), whose project.name slot only accepts a
character. The load wrapper must always hand LoadSeuratSamples a character
vector; ordinary string labels are unchanged.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server import seurat_qc
from src.mcp_server.utils import workdir

PERSIST_R = Path(__file__).parent.parent / "seurat" / "seurat_persist.R"


@pytest.fixture(scope="module", autouse=True)
def seurat_available():
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")
    result = subprocess.run(
        ["Rscript", "-e",
         "library(Seurat); library(biopipen.utils); library(Matrix)"],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        pytest.skip(
            "Seurat/biopipen.utils not installed: "
            + result.stderr.strip()[-300:]
        )


def _run_r(code: str) -> None:
    result = subprocess.run(
        ["Rscript", "-e", code], capture_output=True, text=True, timeout=600,
    )
    assert result.returncode == 0, result.stderr[-4000:]


def _write_sample_r(path: Path, name: str, seed: int = 1) -> str:
    """R statements creating a tiny CellRanger-style 10X triple at `path`."""
    quoted = json.dumps(str(path))
    return (
        f"set.seed({seed})\n"
        "counts <- matrix(as.numeric(rpois(20 * 10, 1)), nrow = 20, ncol = 10)\n"
        f"dir.create({quoted}, recursive = TRUE, showWarnings = FALSE)\n"
        "Matrix::writeMM(Matrix::Matrix(counts, sparse = TRUE), "
        f"file.path({quoted}, 'matrix.mtx'))\n"
        f"system2('gzip', file.path({quoted}, 'matrix.mtx'))\n"
        f"writeLines(paste0('{name}_c', seq_len(10)), "
        f"file.path({quoted}, 'barcodes.tsv.gz'))\n"
        "writeLines(paste0('g', 1:20, '\\t', 'g', 1:20, "
        f"'\\tGene Expression'), gzfile(file.path({quoted}, "
        "'features.tsv.gz')))\n"
    )


def test_sample_labels_are_coerced_to_character():
    """The helper returns character labels for explicit/omitted inputs."""
    code = f"""
suppressMessages(library(Seurat))
source({json.dumps(str(PERSIST_R))})
meta <- data.frame(Sample = c(71L, 77L), RNAData = c('/a', '/b'))
stopifnot(is.character(smartcyto_sample_labels(meta, NULL)))
stopifnot(identical(smartcyto_sample_labels(meta, NULL), c('71', '77')))
stopifnot(identical(smartcyto_sample_labels(meta, list()), c('71', '77')))
stopifnot(identical(smartcyto_sample_labels(meta, list('71', '77')), c('71', '77')))
stopifnot(identical(smartcyto_sample_labels(meta, list(71L, 77L)), c('71', '77')))
meta_chr <- data.frame(Sample = c('A', 'B'), RNAData = c('/a', '/b'))
stopifnot(identical(smartcyto_sample_labels(meta_chr, NULL), c('A', 'B')))
obj <- Seurat::CreateSeuratObject(matrix(1:8, nrow = 4, ncol = 2,
  dimnames = list(paste0('g', 1:4), paste0('c', 1:2))))
obj$Sample <- c(71L, 77L)
stopifnot(identical(smartcyto_sample_labels(obj, NULL), c('71', '77')))
cat('OK\\n')
"""
    _run_r(code)


def test_load_seurat_with_numeric_labels_omitted_and_explicit(tmp_path):
    """samples=NULL/omitted and explicit numeric labels never reach
    CreateSeuratObject as an integer project name."""
    path71 = tmp_path / "71"
    path77 = tmp_path / "77"
    table = tmp_path / "samples.tsv"
    table.write_text(
        "Sample\tRNAData\tFormat\n"
        f"71\t{path71}\t10X\n"
        f"77\t{path77}\t10X\n"
    )
    code = (
        "suppressMessages({\n"
        "  library(Seurat); library(Matrix); library(biopipen.utils)\n"
        "})\n"
        f"source({json.dumps(str(PERSIST_R))})\n"
        + _write_sample_r(path71, "71", seed=1)
        + _write_sample_r(path77, "77", seed=2)
        + "meta <- read.csv("
        + json.dumps(str(table))
        + ", sep = '\\t', check.names = FALSE)\n"
        "stopifnot(is.integer(meta$Sample))\n"
        # samples = NULL is what the MCP tool sent when samples was omitted.
        + "res_null <- smartcyto_load_seurat(meta, "
        + json.dumps(str(tmp_path / "null.qs2"))
        + ", samples = NULL)\n"
        "stopifnot(isTRUE(res_null$loaded), res_null$n_samples == 2L, "
        "res_null$n_cells == 20L)\n"
        "stopifnot(is.character(seurat_obj@meta.data$Sample))\n"
        "stopifnot(setequal(unique(seurat_obj@meta.data$Sample), "
        "c('71', '77')))\n"
        "stopifnot(is.character(seurat_obj@project.name))\n"
        # Omitting the argument entirely also derives labels from meta.
        + "res_omitted <- smartcyto_load_seurat(meta, "
        + json.dumps(str(tmp_path / "omitted.qs2"))
        + ")\n"
        "stopifnot(isTRUE(res_omitted$loaded), res_omitted$n_samples == 2L)\n"
        # Explicit labels: strings and integers both coerce to character.
        + "res_explicit <- smartcyto_load_seurat(meta, "
        + json.dumps(str(tmp_path / "explicit.qs2"))
        + ", samples = c('71', '77'))\n"
        "stopifnot(isTRUE(res_explicit$loaded), "
        "res_explicit$n_samples == 2L)\n"
        + "res_int <- smartcyto_load_seurat(meta, "
        + json.dumps(str(tmp_path / "int.qs2"))
        + ", samples = list(71L, 77L))\n"
        "stopifnot(isTRUE(res_int$loaded), res_int$n_samples == 2L)\n"
        "cat('OK\\n')\n"
    )
    _run_r(code)


@pytest.mark.asyncio
async def test_load_seurat_sends_sample_table_labels_as_strings(
    session_id, monkeypatch
):
    """The MCP tool enumerates empty samples as text instead of JSON null."""
    wdir = await workdir(session_id)
    (wdir / "samples.tsv").write_text(
        "Sample\tRNAData\tFormat\n"
        "71\t/data/71\t10X\n"
        "77\t/data/77\t10X\n"
        "02\t/data/02\t10X\n"
    )
    recorded: list[dict] = []

    async def fake_call_rfunction(rfunction, args, **kwargs):
        recorded.append({
            "rfunction": rfunction,
            "args": args,
            "setup": kwargs.get("setup", ""),
        })
        Path(args["qs2_file"]).write_bytes(b"fake qs2")
        return {"loaded": True, "n_samples": 3, "n_cells": 30, "n_features": 20}

    monkeypatch.setattr(seurat_qc, "call_rfunction", fake_call_rfunction)

    result = await seurat_qc.load_seurat(session_id=session_id)

    assert result["status"] == "success", result
    call = recorded[0]
    assert call["rfunction"] == "smartcyto_load_seurat"
    assert call["args"]["samples"] == ["71", "77", "02"]
    assert all(isinstance(s, str) for s in call["args"]["samples"])
    # R's setup must read Sample as text too, not let read.csv coerce it.
    assert "colClasses = c(Sample = 'character')" in call["setup"]

    # Explicit sample names stay strings as given.
    recorded.clear()
    result = await seurat_qc.load_seurat(session_id=session_id, samples='["77"]')
    assert result["status"] == "success", result
    assert recorded[0]["args"]["samples"] == ["77"]


@pytest.mark.asyncio
async def test_load_seurat_numeric_labels_through_daemon(session_id, tmp_path):
    """End-to-end: numeric labels with samples=[] load through the R daemon."""
    path71 = tmp_path / "71"
    path77 = tmp_path / "77"
    _run_r(
        "suppressMessages(library(Matrix))\n"
        + _write_sample_r(path71, "71", seed=1)
        + _write_sample_r(path77, "77", seed=2)
    )
    wdir = await workdir(session_id)
    (wdir / "samples.tsv").write_text(
        "Sample\tRNAData\tFormat\n"
        f"71\t{path71}\t10X\n"
        f"77\t{path77}\t10X\n"
    )

    result = await seurat_qc.load_seurat(session_id=session_id)

    assert result["status"] == "success", result
    assert result["content"]["loaded"] is True
    assert result["content"]["n_samples"] == 2
    assert result["content"]["n_cells"] == 20
    assert result["persisted"] is True

    qs2_file = wdir / "seurat_object.qs2"
    probe = subprocess.run(
        ["Rscript", "-e",
         "suppressMessages(library(Seurat))\n"
         f"obj <- biopipen.utils::load_obj({json.dumps(str(qs2_file))}, "
         "type = 'qs2')\n"
         "stopifnot(is.character(obj@meta.data$Sample))\n"
         "cat(paste(sort(unique(obj@meta.data$Sample)), collapse = ','))\n"],
        capture_output=True, text=True, timeout=300,
    )
    assert probe.returncode == 0, probe.stderr[-2000:]
    assert probe.stdout.strip().splitlines()[-1] == "71,77"
