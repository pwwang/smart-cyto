"""R-level tests for ``smartcyto_run_contam`` (stage_tools.R).

The real decontX (celda) package may not be installed, so the R script stubs
``biopipen.utils::RunContamCorrection`` to capture its ``decontXArgs`` —
fast and deterministic. Skipped when R, Seurat or biopipen.utils is missing.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STAGE_TOOLS_R = Path(__file__).parent.parent / "seurat" / "stage_tools.R"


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


STUB_HEADER = """
suppressMessages(library(Seurat))
smartcyto_save_seurat <- function(qs2_file, stage = "modified") invisible(NULL)
smartcyto_commands <- function() character()
source('__STAGE_TOOLS__')
obj <- SeuratObject::CreateSeuratObject(
  matrix(1:48, nrow = 6, ncol = 8,
         dimnames = list(paste0('g', 1:6), paste0('c', 1:8)))
)
assignInNamespace(
  "RunContamCorrection",
  function(object, method = "decontx", decontXArgs = list(),
           scCDCArgs = list(), keep_contam_assay = FALSE, ...) {
    assign(".last_contam_args", decontXArgs, envir = .GlobalEnv)
    object@misc$contamination <- list(tool = tolower(method))
    object$decontX_contamination <- rep(0.1, ncol(object))
    object
  },
  ns = "biopipen.utils"
)
"""


def _run_r(body: str) -> dict:
    script = STUB_HEADER.replace("__STAGE_TOOLS__", str(STAGE_TOOLS_R)) + body
    result = subprocess.run(
        ["Rscript", "-e", script], capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_decontx_defaults_batch_to_sample_for_multi_sample_object():
    out = _run_r("""
obj$Sample <- rep(c("S1", "S2"), each = 4)

smartcyto_run_contam(obj, "/tmp/does-not-exist.qs2", method = "decontx")
default_has_batch <- !is.null(.last_contam_args$batch)
default_batch <- as.character(.last_contam_args$batch)

smartcyto_run_contam(
  obj, "/tmp/does-not-exist.qs2", method = "decontx",
  decontXArgs = list(batch = "Sample")
)
explicit_str_has <- !is.null(.last_contam_args$batch)
explicit_str <- as.character(.last_contam_args$batch)

user_vec <- c("x", "x", "x", "x", "y", "y", "y", "y")
smartcyto_run_contam(
  obj, "/tmp/does-not-exist.qs2", method = "decontx",
  decontXArgs = list(batch = user_vec)
)
explicit_vec <- as.character(.last_contam_args$batch)

obj_single <- obj
obj_single$Sample <- rep("S1", ncol(obj_single))
smartcyto_run_contam(obj_single, "/tmp/does-not-exist.qs2", method = "decontx")
single_has_batch <- !is.null(.last_contam_args$batch)

jsonlite::write_json(
  list(
    default_has_batch = default_has_batch, default_batch = default_batch,
    explicit_str_has = explicit_str_has, explicit_str = explicit_str,
    explicit_vec = explicit_vec, single_has_batch = single_has_batch
  ),
  stdout(), auto_unbox = TRUE, null = "null"
)
""")

    assert out["default_has_batch"] is True
    assert out["default_batch"] == ["S1"] * 4 + ["S2"] * 4
    assert out["explicit_str_has"] is True
    assert out["explicit_str"] == "Sample"
    assert out["explicit_vec"] == ["x"] * 4 + ["y"] * 4
    assert out["single_has_batch"] is False
