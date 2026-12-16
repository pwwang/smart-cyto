"""R-level tests for ``smartcyto_run_doublets`` (stage_tools.R).

The real doublet packages (DoubletFinder, scDblFinder) may not be installed,
so the R script stubs ``biopipen.utils::RunSeuratDoubletDetection`` to mark
some cells as doublets (and drop them when filtering) — fast and
deterministic. Skipped when R, Seurat or biopipen.utils is missing.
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
obj[["pca"]] <- SeuratObject::CreateDimReducObject(
  embeddings = matrix(
    0, nrow = ncol(obj), ncol = 2,
    dimnames = list(colnames(obj), c("PC_1", "PC_2"))
  ),
  key = "PC_",
  assay = "RNA"
)
assignInNamespace(
  "RunSeuratDoubletDetection",
  function(object, tool = "DoubletFinder", DoubletFinderArgs = list(),
           scDblFinderArgs = list(), filter = TRUE, ...) {
    assign(".last_scdbl_args", scDblFinderArgs, envir = .GlobalEnv)
    flags <- rep("singlet", ncol(object))
    flags[1:3] <- "doublet"
    object$DoubletFinder_DropletType <- factor(
      flags, levels = c("singlet", "doublet")
    )
    object@misc$doublets$tool <- "DoubletFinder"
    object@misc$doublets$filtered <- filter
    if (isTRUE(filter)) {
      object <- subset(object, subset = DoubletFinder_DropletType != "doublet")
    }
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


def test_run_doublets_reports_detected_count_before_filtering():
    out = _run_r("""
with_filter <- smartcyto_run_doublets(obj, "/tmp/does-not-exist.qs2", filter = TRUE)
without_filter <- smartcyto_run_doublets(obj, "/tmp/does-not-exist.qs2", filter = FALSE)
jsonlite::write_json(
  list(filtered = with_filter, unfiltered = without_filter),
  stdout(), auto_unbox = TRUE
)
""")

    filtered = out["filtered"]
    assert filtered["n_cells_before"] == 8
    assert filtered["n_cells"] == 5
    assert filtered["n_removed"] == 3
    assert filtered["n_doublets"] == 3
    assert filtered["filtered"] is True

    unfiltered = out["unfiltered"]
    assert unfiltered["n_cells"] == 8
    assert unfiltered["n_removed"] == 0
    assert unfiltered["n_doublets"] == 3
    assert unfiltered["filtered"] is False


def test_doubletfinder_without_pca_gives_clear_error():
    out = _run_r("""
obj_no_pca <- obj
obj_no_pca[["pca"]] <- NULL
no_pca <- tryCatch(
  {
    smartcyto_run_doublets(obj_no_pca, "/tmp/does-not-exist.qs2", tool = "DoubletFinder")
    NULL
  },
  error = function(e) conditionMessage(e)
)
with_pca <- smartcyto_run_doublets(
  obj, "/tmp/does-not-exist.qs2", tool = "DoubletFinder"
)
jsonlite::write_json(
  list(no_pca = no_pca, with_pca = with_pca),
  stdout(), auto_unbox = TRUE
)
""")

    message = out["no_pca"]
    assert isinstance(message, str)
    assert "DoubletFinder requires a PCA reduction" in message
    assert "scDblFinder" in message
    assert out["with_pca"]["tool"] == "DoubletFinder"
    assert out["with_pca"]["n_cells_before"] == 8


def test_scdblfinder_samples_and_clusters_resolve_metadata_columns():
    out = _run_r("""
obj$Sample <- rep(c("A", "B"), each = 4)
obj$Cluster <- rep(c("c1", "c2"), times = 4)

smartcyto_run_doublets(
  obj, "/tmp/does-not-exist.qs2", tool = "scDblFinder",
  scDblFinderArgs = list(samples = "Sample", clusters = "Cluster")
)
col_samples <- as.character(.last_scdbl_args$samples)
col_clusters <- as.character(.last_scdbl_args$clusters)

labels <- c("a", "a", "b", "b", "a", "a", "b", "b")
smartcyto_run_doublets(
  obj, "/tmp/does-not-exist.qs2", tool = "scDblFinder",
  scDblFinderArgs = list(samples = labels)
)
vec_samples <- as.character(.last_scdbl_args$samples)

smartcyto_run_doublets(
  obj, "/tmp/does-not-exist.qs2", tool = "scDblFinder",
  scDblFinderArgs = list(samples = "not_a_column")
)
unknown_samples <- as.character(.last_scdbl_args$samples)

jsonlite::write_json(
  list(
    col_samples = col_samples, col_clusters = col_clusters,
    vec_samples = vec_samples, unknown_samples = unknown_samples
  ),
  stdout(), auto_unbox = TRUE
)
""")

    assert out["col_samples"] == ["A"] * 4 + ["B"] * 4
    assert out["col_clusters"] == ["c1", "c2"] * 4
    assert out["vec_samples"] == ["a", "a", "b", "b", "a", "a", "b", "b"]
    assert out["unknown_samples"] == "not_a_column"
