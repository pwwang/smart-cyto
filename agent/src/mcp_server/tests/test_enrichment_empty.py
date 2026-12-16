"""R-level tests for ``smartcyto_enrichment`` (analysis.R) on an empty gene list.

A ``de:`` selection with no significant genes yields an empty ``userlist``;
the function must return a zero-result summary instead of erroring. Skipped
when R, Seurat or biopipen.utils is missing.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ANALYSIS_R = Path(__file__).parent.parent / "seurat" / "analysis.R"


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


def test_enrichment_with_empty_userlist_returns_zero_results():
    script = f"""
suppressMessages(library(Seurat))
smartcyto_commands <- function() character()
source('{ANALYSIS_R}')
dbs <- list(probe = list(block_a = c("g1", "g2")))
out_csv <- tempfile(fileext = ".csv")
res <- tryCatch(
  smartcyto_enrichment(
    NULL, "/tmp/does-not-exist.qs2", out_csv,
    userlist = character(0), dbs = dbs
  ),
  error = function(e) list(error = conditionMessage(e))
)
res_null <- tryCatch(
  smartcyto_enrichment(
    NULL, "/tmp/does-not-exist.qs2", out_csv,
    userlist = NULL, dbs = dbs
  ),
  error = function(e) list(error = conditionMessage(e))
)
jsonlite::write_json(
  list(result = res, result_null = res_null,
       csv_written = file.exists(out_csv)),
  stdout(), auto_unbox = TRUE, null = "null"
)
"""
    result = subprocess.run(
        ["Rscript", "-e", script], capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    out = json.loads(result.stdout.strip().splitlines()[-1])

    for key in ("result", "result_null"):
        res = out[key]
        assert "error" not in res, res
        assert res["n_results"] == 0
        assert res["databases"] == []
        assert res["top"] == []
        assert "empty" in str(res.get("message", "")).lower()
    assert out["csv_written"] is False
