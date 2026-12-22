"""Tests for P0 pseudobulk MCP tools: pseudobulk_counts, pseudobulk_de, pseudobulk_support.

Covers:
1. FastMCP registration, parameter schemas, differential_agent tuple and prompt wiring.
2. Input validation, path containment, and mocked daemon call shape.
3. Real R execution (through daemon + seed_toy_object) for pseudobulk_counts on a
   synthetic multi-donor, multi-celltype Seurat object (donor sums, default keep-all,
   explicit min_cells, single-cell donor, multi-group donor error, missing col/layer).
4. Real R execution for pseudobulk_de when edgeR is absent on the daemon (returns
   ``not_computed`` without substituting another test or writing edgeR CSVs).
5. Isolated R contract-plumbing test for pseudobulk_de with a minimal stub ``edgeR``
   package in a temp library (verifies the audited DGEList -> filterByExpr -> TMM ->
   model.matrix -> estimateDisp -> glmQLFit -> glmQLFTest(coef=group_term) -> topTags
   pipeline, covariate design, CSV columns, tested genes, donor/cell counts, min_cells,
   zero-donor/rank-deficient/empty-filter guards). NOTE: the stub verifies Smart-Cyto's
   plumbing only, not real Bioconductor edgeR statistics.
6. Real execution of pseudobulk_support on a synthetic 18-row (3 x 6) fixture,
   including celltype_map, direction concordance, zero-hit edgeR and DE contrasts
   (flagged instead of false 0%), genuine 0% overlap, and missing DE CSV handling.
"""

from __future__ import annotations

import ast
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from src.mcp_server import seurat_prep
from src.mcp_server.utils import workdir

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TOY_OBJECT_R, seed_toy_object  # noqa: E402

SEURAT_DIR = Path(__file__).parent.parent / "seurat"
PSEUDOBULK_R = SEURAT_DIR / "pseudobulk.R"
SUBAGENT_FILE = Path(__file__).parent.parent.parent / "subagents" / "differential.py"
PROMPT_FILE = Path(__file__).parent.parent.parent / "prompts" / "differential_sys.md"
MAIN_PROMPT_FILE = Path(__file__).parent.parent.parent / "prompts" / "main_sys.md"

PB_TOOLS = ("pseudobulk_counts", "pseudobulk_de", "pseudobulk_support")
EDGER_COLUMNS = ["gene", "logFC", "logCPM", "F", "PValue", "FDR"]


def _extract_differential_tools() -> tuple[str, ...]:
    tree = ast.parse(SUBAGENT_FILE.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "_DIFFERENTIAL_TOOLS":
                    return tuple(ast.literal_eval(node.value))
    raise AssertionError("_DIFFERENTIAL_TOOLS tuple not found in differential.py")


def _has_r_seurat() -> bool:
    if shutil.which("Rscript") is None:
        return False
    res = subprocess.run(
        ["Rscript", "-e", "library(Seurat); library(Matrix); library(biopipen.utils); library(jsonlite)"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return res.returncode == 0


def _has_real_edger() -> bool:
    if shutil.which("Rscript") is None:
        return False
    res = subprocess.run(
        ["Rscript", "-e", "cat(requireNamespace('edgeR', quietly=TRUE))"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return res.returncode == 0 and res.stdout.strip() == "TRUE"


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _read_csv(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def _build_stub_edger_lib(lib_dir: Path, trace_file: Path) -> Path:
    """Create a tiny stub ``edgeR`` package in ``lib_dir`` to exercise R plumbing."""
    lib_dir.mkdir(parents=True, exist_ok=True)
    src_root = lib_dir.parent / "_stub_edger_src"
    pkg = src_root / "edgeR"
    (pkg / "R").mkdir(parents=True, exist_ok=True)
    (pkg / "DESCRIPTION").write_text(
        "Package: edgeR\n"
        "Type: Package\n"
        "Title: Stub edgeR for plumbing tests\n"
        "Version: 0.0.1\n"
        "Description: Test-only stub recording Smart-Cyto edgeR call sequence.\n"
        "License: MIT\n"
    )
    (pkg / "NAMESPACE").write_text(
        "export(DGEList, filterByExpr, calcNormFactors, estimateDisp, "
        "glmQLFit, glmQLFTest, topTags)\n"
        "S3method(\"[\", DGEList)\n"
    )
    trace_r = json.dumps(str(trace_file))
    (pkg / "R" / "stub.R").write_text(
        f"""
.trace_call <- function(name, detail = list()) {{
  path <- {trace_r}
  line <- jsonlite::toJSON(c(list(fn = name), detail), auto_unbox = TRUE)
  cat(line, "\\n", sep = "", file = path, append = TRUE)
}}

DGEList <- function(counts, group = NULL, samples = NULL, ...) {{
  counts <- as.matrix(counts)
  s <- if (is.null(samples)) data.frame(row.names = colnames(counts)) else as.data.frame(samples)
  if (!is.null(group)) s$group <- group
  s$lib.size <- colSums(counts)
  s$norm.factors <- rep(1, ncol(counts))
  .trace_call("DGEList", list(nrow = nrow(counts), ncol = ncol(counts),
                              levels = if (!is.null(group)) as.list(levels(group)) else list()))
  structure(list(counts = counts, samples = s), class = "DGEList")
}}

filterByExpr <- function(y, design = NULL, group = NULL, ...) {{
  .trace_call("filterByExpr", list(has_design = !is.null(design),
                                   has_group = !is.null(group),
                                   nrow = nrow(y$counts)))
  if (isTRUE(get0(".stub_edger_all_false", envir = .GlobalEnv, ifnotfound = FALSE))) {{
    return(rep(FALSE, nrow(y$counts)))
  }}
  rowSums(y$counts) >= 1
}}

`[.DGEList` <- function(x, i, j, keep.lib.sizes = TRUE) {{
  counts <- x$counts[i, j, drop = FALSE]
  samples <- x$samples[j, , drop = FALSE]
  if (!keep.lib.sizes) samples$lib.size <- colSums(counts)
  structure(list(counts = counts, samples = samples), class = "DGEList")
}}

calcNormFactors <- function(object, method = "TMM", ...) {{
  .trace_call("calcNormFactors", list(method = method))
  object$samples$norm.factors <- rep(1, ncol(object$counts))
  object
}}

estimateDisp <- function(y, design = NULL, ...) {{
  .trace_call("estimateDisp", list(ncol_design = if (!is.null(design)) ncol(design) else 0L,
                                   colnames_design = if (!is.null(design)) as.list(colnames(design)) else list()))
  y$common.dispersion <- 0.1
  y
}}

glmQLFit <- function(y, design = NULL, ...) {{
  .trace_call("glmQLFit", list(ncol_design = if (!is.null(design)) ncol(design) else 0L))
  fail_lvl <- get0(".stub_edger_fail_if_level", envir = .GlobalEnv, ifnotfound = NULL)
  if (!is.null(fail_lvl) && !is.null(y$samples$group) && (fail_lvl %in% levels(y$samples$group))) {{
    stop(paste0("Simulated glmQLFit failure for group ", fail_lvl))
  }}
  structure(list(counts = y$counts, design = design, samples = y$samples), class = "DGEGLM")
}}

glmQLFTest <- function(glmfit, coef = ncol(glmfit$design), ...) {{
  cname <- colnames(glmfit$design)[[coef]]
  .trace_call("glmQLFTest", list(coef = as.integer(coef), coef_name = cname))
  grp <- glmfit$samples$group
  lv <- levels(grp)
  g_ref <- lv[[1L]]
  g_trt <- lv[[2L]]
  m_ref <- rowMeans(glmfit$counts[, grp == g_ref, drop = FALSE])
  m_trt <- rowMeans(glmfit$counts[, grp == g_trt, drop = FALSE])
  lfc <- log2((m_trt + 1) / (m_ref + 1))
  tab <- data.frame(
    logFC = lfc,
    logCPM = log2(rowMeans(glmfit$counts) + 1),
    F = abs(lfc) * 10,
    PValue = ifelse(abs(lfc) > 1, 0.001, 0.5),
    row.names = rownames(glmfit$counts)
  )
  structure(list(table = tab), class = "DGELRT")
}}

topTags <- function(object, n = 10, ...) {{
  .trace_call("topTags", list(n = if (is.infinite(n)) "Inf" else n))
  tab <- object$table
  tab$FDR <- stats::p.adjust(tab$PValue, method = "BH")
  tab <- tab[order(tab$FDR, -abs(tab$logFC)), , drop = FALSE]
  if (is.finite(n)) tab <- utils::head(tab, n)
  list(table = tab)
}}
"""
    )
    res = subprocess.run(
        ["R", "CMD", "INSTALL", "-l", str(lib_dir), str(pkg)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, f"Stub edgeR install failed:\n{res.stdout}\n{res.stderr}"
    return lib_dir


# ---------------------------------------------------------------------------
# 1. Registration, schema, differential_agent wiring
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pseudobulk_tools_registered_with_typed_schemas():
    tools = await seurat_prep.mcp.list_tools()
    by_name = {t.name: t for t in tools}
    for name in PB_TOOLS:
        assert name in by_name, f"missing MCP tool {name}"
    assert {
        "session_id", "celltype_col", "sample_col", "group_col", "layer", "min_cells"
    } <= set(by_name["pseudobulk_counts"].inputSchema["properties"])
    assert {
        "session_id", "contrasts", "design", "covariates", "test", "min_cells"
    } <= set(by_name["pseudobulk_de"].inputSchema["properties"])
    assert {
        "session_id", "de_dir", "pseudobulk_dir", "padj", "lfc"
    } <= set(by_name["pseudobulk_support"].inputSchema["properties"])


@pytest.mark.asyncio
async def test_differential_agent_exposes_pseudobulk_tools_and_prompt():
    diff_tools = _extract_differential_tools()
    mcp_tool_names = {t.name for t in await seurat_prep.mcp.list_tools()}
    missing_from_mcp = set(diff_tools) - mcp_tool_names
    assert not missing_from_mcp, f"_DIFFERENTIAL_TOOLS not registered on FastMCP: {missing_from_mcp}"
    for name in PB_TOOLS:
        assert name in diff_tools, f"{name} missing from _DIFFERENTIAL_TOOLS"

    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    for name in PB_TOOLS:
        assert name in prompt, f"{name} missing from differential_sys.md"
    assert "pseudobulk-output/" in prompt
    assert "not computed" in prompt.lower() or "not_computed" in prompt.lower()
    assert "does NOT require `seurat_object.qs2`" in prompt
    assert "get_pseudobulk_" in prompt
    assert "sanitized" in prompt.lower()

    main_prompt = MAIN_PROMPT_FILE.read_text(encoding="utf-8")
    for name in PB_TOOLS:
        assert name in main_prompt, f"{name} missing from main_sys.md"
    assert "pseudobulk_agent" not in main_prompt
    # P0 rule: do NOT add a pseudobulk_agent subagent file.
    assert not (SUBAGENT_FILE.parent / "pseudobulk.py").exists()


# ---------------------------------------------------------------------------
# 2. Pure-Python validation and mocked call contracts
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pseudobulk_counts_validation_rejects_bad_inputs(session_id, monkeypatch):
    calls = []

    async def fake_call(*args, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call)

    assert (await seurat_prep.pseudobulk_counts())["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, min_cells=0))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, min_cells=True))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, min_cells=2.5))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, min_cells="3"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, celltypes="{bad"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, celltypes='{"a": 1}'))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, celltype_col=""))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, sample_col=" "))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, group_col=""))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, layer=""))["status"] == "error"
    assert (await seurat_prep.pseudobulk_counts(session_id=session_id, assay=""))["status"] == "error"
    assert calls == []


@pytest.mark.asyncio
async def test_pseudobulk_de_validation_rejects_bad_inputs(session_id, monkeypatch):
    calls = []

    async def fake_call(*args, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call)

    valid_c = '[["A", "B"]]'
    assert (await seurat_prep.pseudobulk_de())["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts="[]"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts="{bad"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts='[["A", "A"]]'))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, test="DESeq2"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, design="group"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, design="~ sex"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, covariates='{"a": 1}'))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, celltype_col=""))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, sample_col=" "))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, group_col=""))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, layer=""))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, assay=""))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, min_cells=0))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, min_cells=True))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, min_cells=1.5))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, min_cells="2"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, padj=0.0))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, padj=1.5))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, padj=math.nan))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, padj=math.inf))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, padj=True))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, padj="0.05"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, lfc=-0.1))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, lfc=math.nan))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, lfc=math.inf))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, lfc=True))["status"] == "error"
    assert (await seurat_prep.pseudobulk_de(session_id=session_id, contrasts=valid_c, lfc="0.5"))["status"] == "error"
    assert calls == []


@pytest.mark.asyncio
async def test_pseudobulk_de_and_counts_require_seurat_object(session_id):
    res_counts = await seurat_prep.pseudobulk_counts(session_id=session_id)
    assert res_counts["status"] == "error"
    assert "No seurat_object.qs2" in res_counts["content"]

    res_de = await seurat_prep.pseudobulk_de(
        session_id=session_id,
        contrasts=json.dumps([["A", "B"]]),
    )
    assert res_de["status"] == "error"
    assert "No seurat_object.qs2" in res_de["content"]


@pytest.mark.asyncio
async def test_pseudobulk_counts_uses_unique_scratch_var(tmp_path, monkeypatch):
    (tmp_path / "seurat_object.qs2").write_bytes(b"")
    recorded = []

    async def fake_workdir(_sid):
        return tmp_path

    async def fake_call(rfunction, args, **kwargs):
        recorded.append((rfunction, args, kwargs))
        if rfunction == ".setup":
            return None
        return {
            "output_dir": "pseudobulk-output",
            "output_paths": ["pseudobulk-output/pseudobulk_counts.T.csv"],
            "celltypes": [],
        }

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)
    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call)

    vars_seen = []
    for _ in range(2):
        recorded.clear()
        res = await seurat_prep.pseudobulk_counts(session_id="s")
        assert res["status"] == "success"
        assert res["object_modified"] is False
        code = recorded[0][1]["code"]
        m = re.search(r"(\S+) <- smartcyto_pseudobulk_counts\(", code)
        assert m, code
        vars_seen.append(m.group(1))
        assert "rm(" in recorded[1][1]["x"]
    assert vars_seen[0] != vars_seen[1]


@pytest.mark.asyncio
async def test_pseudobulk_support_rejects_traversal_and_bad_thresholds(session_id):
    assert (await seurat_prep.pseudobulk_support())["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, de_dir="/abs/path"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, pseudobulk_dir="../escape"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, padj=0))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, padj=1.5))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, padj=math.nan))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, padj=math.inf))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, padj=True))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, padj="0.05"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, lfc=-0.1))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, lfc=math.nan))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, lfc=math.inf))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, lfc=True))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, lfc="0.5"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, celltype_map="[]"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, celltype_map='{"T_cells": "x/../../outside"}'))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, celltype_map='{"T_cells": "x\\\\..\\\\outside"}'))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, celltype_map='{"T_cells": ".."}'))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, celltype_map='{"T_cells": "!!!"}'))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id=session_id, celltype_map='{"T cells": "A", "T_cells": "B"}'))["status"] == "error"


# ---------------------------------------------------------------------------
# 3. Real R daemon tests: pseudobulk_counts + missing edgeR pseudobulk_de
# ---------------------------------------------------------------------------


_PB_META_R = """
# 40 cells: c1..c20 are group A, c21..c40 are group B.
# Donors: D1 (c1..c9, A, 9 Exc), D2 (c10..c19, A, 10 Exc), D3 (c20, A, 1 Exc — sparse donor!),
#         D4 (c21..c30, B, 10 Exc), D5 (c31..c35, B, 5 Exc; c36..c40, B, 5 Oligo).
seurat_obj$Sample <- c(
  rep("D1", 9), rep("D2", 10), "D3",
  rep("D4", 10), rep("D5", 10)
)
seurat_obj$Group <- as.character(seurat_obj$group)
seurat_obj$celltype <- c(rep("Excitatory neurons", 35), rep("Oligodendrocytes", 5))
seurat_obj$sex <- ifelse(seurat_obj$Sample %in% c("D1", "D4"), "F", "M")
"""


def _expected_toy_donor_sums() -> dict[str, dict[str, dict[str, int]]]:
    """Compute exact expected donor sums independently from TOY_OBJECT_R + _PB_META_R."""
    script = f"""
library(Seurat)
{TOY_OBJECT_R}
{_PB_META_R}
cnts <- as.matrix(SeuratObject::LayerData(seurat_obj[['RNA']], layer = 'counts'))
meta <- seurat_obj@meta.data
out <- list()
for (ct in sort(unique(meta$celltype))) {{
  ct_cells <- rownames(meta)[meta$celltype == ct]
  donors <- sort(unique(meta[ct_cells, 'Sample']))
  ct_map <- list()
  for (g in rownames(cnts)) {{
    row_map <- list()
    for (d in donors) {{
      dc <- ct_cells[meta[ct_cells, 'Sample'] == d]
      row_map[[d]] <- as.integer(sum(cnts[g, dc]))
    }}
    ct_map[[g]] <- row_map
  }}
  out[[ct]] <- ct_map
}}
cat(jsonlite::toJSON(out, auto_unbox = TRUE))
"""
    proc = subprocess.run(
        ["Rscript", "-e", script],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"Expected sum script failed:\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.asyncio
async def test_pseudobulk_counts_real_object_sums_and_min_cells(session_id):
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    expected = _expected_toy_donor_sums()
    qs2_file = await seed_toy_object(session_id, extra_r=_PB_META_R)
    before_mtime = qs2_file.stat().st_mtime_ns
    wdir = await workdir(session_id)

    # Default min_cells=None keeps ALL donors, including 1-cell donor D3.
    res_all = await seurat_prep.pseudobulk_counts(
        session_id=session_id,
        celltype_col="celltype",
        sample_col="Sample",
        group_col="Group",
        layer="counts",
    )
    assert res_all["status"] == "success", res_all
    assert res_all["object_modified"] is False
    content = res_all["content"]
    assert content["output_dir"] == "pseudobulk-output"
    assert content["min_cells"] is None
    assert content["n_total_donors"] == 5

    by_ct = {row["celltype"]: row for row in content["celltypes"]}
    assert set(by_ct) == {"Excitatory neurons", "Oligodendrocytes"}

    exc = by_ct["Excitatory neurons"]
    assert exc["status"] == "done"
    assert exc["written"] is True
    assert exc["output_path"] == "pseudobulk-output/pseudobulk_counts.Excitatory_neurons.csv"
    assert exc["n_cells_total"] == 35
    assert exc["n_cells_valid_sample"] == 35
    assert exc["n_cells_na_sample"] == 0
    assert exc["n_cells_total"] == exc["n_cells_valid_sample"] + exc["n_cells_na_sample"]
    assert exc["n_donors_total"] == 5
    assert exc["n_donors_kept"] == 5
    assert exc["n_donors_dropped"] == 0
    assert exc["dropped_donors"] == []
    assert exc["cells_per_donor"] == {"D1": 9, "D2": 10, "D3": 1, "D4": 10, "D5": 5}

    exc_csv = wdir / exc["output_path"]
    assert exc_csv.exists()
    rows = _read_csv(exc_csv)
    assert list(rows[0].keys()) == ["gene", "D1", "D2", "D3", "D4", "D5"]
    assert len(rows) == 30
    for row in rows:
        gene = row["gene"]
        for donor, exp_val in expected["Excitatory neurons"][gene].items():
            assert int(row[donor]) == exp_val, f"{gene}/{donor}: {row[donor]} != {exp_val}"

    oligo = by_ct["Oligodendrocytes"]
    oligo_rows = _read_csv(wdir / oligo["output_path"])
    assert list(oligo_rows[0].keys()) == ["gene", "D5"]
    for row in oligo_rows:
        gene = row["gene"]
        assert int(row["D5"]) == expected["Oligodendrocytes"][gene]["D5"]

    # Explicit min_cells=3 drops D3 only, keeps D1/D2/D4/D5 for Excitatory neurons.
    res_min = await seurat_prep.pseudobulk_counts(
        session_id=session_id,
        celltype_col="celltype",
        sample_col="Sample",
        group_col="Group",
        layer="counts",
        celltypes=json.dumps(["Excitatory neurons"]),
        min_cells=3,
    )
    assert res_min["status"] == "success", res_min
    exc_min = res_min["content"]["celltypes"][0]
    assert exc_min["status"] == "done"
    assert exc_min["written"] is True
    assert exc_min["n_donors_total"] == 5
    assert exc_min["n_donors_kept"] == 4
    assert exc_min["n_donors_dropped"] == 1
    assert exc_min["dropped_donors"] == ["D3"]
    assert exc_min["cells_per_donor"] == {"D1": 9, "D2": 10, "D3": 1, "D4": 10, "D5": 5}
    rows_min = _read_csv(wdir / exc_min["output_path"])
    assert list(rows_min[0].keys()) == ["gene", "D1", "D2", "D4", "D5"]
    for row in rows_min:
        gene = row["gene"]
        for donor in ("D1", "D2", "D4", "D5"):
            assert int(row[donor]) == expected["Excitatory neurons"][gene][donor]

    # Explicit min_cells=100 drops ALL donors for Oligodendrocytes.
    oligo_csv = wdir / oligo["output_path"]
    oligo_csv.unlink()
    res_drop_all = await seurat_prep.pseudobulk_counts(
        session_id=session_id,
        celltype_col="celltype",
        sample_col="Sample",
        group_col="Group",
        layer="counts",
        celltypes=json.dumps(["Oligodendrocytes"]),
        min_cells=100,
    )
    assert res_drop_all["status"] == "success", res_drop_all
    oligo_drop = res_drop_all["content"]["celltypes"][0]
    assert oligo_drop["written"] is False
    assert oligo_drop["status"] == "not_computed"
    assert "min_cells" in oligo_drop["reason"]
    assert oligo_drop["n_donors_total"] == 1
    assert oligo_drop["n_donors_kept"] == 0
    assert oligo_drop["n_donors_dropped"] == 1
    assert oligo_drop["groups"] == {}
    assert not oligo_csv.exists()

    # Object on disk must remain untouched.
    assert qs2_file.stat().st_mtime_ns == before_mtime


@pytest.mark.asyncio
async def test_pseudobulk_counts_errors_on_donor_spanning_two_groups(session_id):
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    extra = _PB_META_R + '\nseurat_obj$Group[1] <- "B"\n'
    await seed_toy_object(session_id, extra_r=extra)
    res = await seurat_prep.pseudobulk_counts(
        session_id=session_id,
        celltype_col="celltype",
        sample_col="Sample",
        group_col="Group",
    )
    assert res["status"] == "error"
    assert "multiple" in res["content"].lower()


@pytest.mark.asyncio
async def test_pseudobulk_counts_errors_on_missing_column_or_layer(session_id):
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    await seed_toy_object(session_id, extra_r=_PB_META_R)
    res_col = await seurat_prep.pseudobulk_counts(
        session_id=session_id,
        celltype_col="no_such_col",
        sample_col="Sample",
        group_col="Group",
    )
    assert res_col["status"] == "error"
    assert "no_such_col" in res_col["content"]

    res_layer = await seurat_prep.pseudobulk_counts(
        session_id=session_id,
        celltype_col="celltype",
        sample_col="Sample",
        group_col="Group",
        layer="no_such_layer",
    )
    assert res_layer["status"] == "error"
    assert "no_such_layer" in res_layer["content"]


@pytest.mark.asyncio
async def test_pseudobulk_de_returns_not_computed_when_edger_missing(session_id):
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")
    if _has_real_edger():
        pytest.skip("edgeR is installed on this host; missing-edgeR path cannot be exercised directly")

    await seed_toy_object(session_id, extra_r=_PB_META_R)
    wdir = await workdir(session_id)

    res = await seurat_prep.pseudobulk_de(
        session_id=session_id,
        contrasts=json.dumps([["A", "B"]]),
        celltype_col="celltype",
        sample_col="Sample",
        group_col="Group",
    )
    assert res["status"] == "not_computed", res
    assert res["object_modified"] is False
    content = res["content"]
    assert content["computed"] is False
    assert "edgeR" in content["missing_packages"]
    assert "no substitute" in content["reason"].lower()
    assert content["n_contrasts_requested"] == 2
    assert content["n_contrasts_computed"] == 0
    assert content["n_contrasts_not_computed"] == 2
    assert content["edgeR_version"] is None
    assert content["design"] == "~group"
    assert content["covariates"] == []
    assert content["min_cells"] is None
    pb_dir = wdir / "pseudobulk-output"
    assert not pb_dir.exists() or not list(pb_dir.glob("edgeR@*.csv"))


# ---------------------------------------------------------------------------
# 4. Isolated R contract-plumbing tests (deterministic, stub edgeR + Assay5)
# ---------------------------------------------------------------------------


def test_pseudobulk_de_missing_edger_deterministic_and_preprobe_validation(tmp_path):
    """Verify normalized missing-edgeR payload and validation BEFORE edgeR probe."""
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    out_dir = tmp_path / "pb_missing_edger"
    script = f"""
source({json.dumps(str(PSEUDOBULK_R))})
.edger_probe_calls <- 0L
requireNamespace <- function(pkg, quietly = FALSE, ...) {{
  if (identical(pkg, 'edgeR')) {{
    .edger_probe_calls <<- .edger_probe_calls + 1L
    return(FALSE)
  }}
  base::requireNamespace(pkg, quietly = quietly, ...)
}}

set.seed(1)
counts <- matrix(rpois(30 * 40, 1), nrow = 30, ncol = 40,
                 dimnames = list(paste0('g', 1:30), paste0('c', 1:40)))
obj <- Seurat::CreateSeuratObject(counts)
obj$Sample <- c(rep('D1', 9), rep('D2', 10), 'D3', rep('D4', 10), rep('D5', 10))
obj$Group <- rep(c('A', 'B'), each = 20)
obj$celltype <- c(rep('Excitatory neurons', 35), rep('Oligodendrocytes', 5))
obj$sex <- ifelse(obj$Sample %in% c('D1', 'D4'), 'F', 'M')

expect_err_no_probe <- function(label, fn) {{
  before <- .edger_probe_calls
  msg <- tryCatch({{ fn(); NULL }}, error = function(e) conditionMessage(e))
  if (is.null(msg)) stop(paste('Expected error for:', label))
  if (.edger_probe_calls != before) stop(paste('edgeR probed too early for:', label))
  msg
}}

errs <- list(
  missing_col = expect_err_no_probe('missing_col', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), celltype_col = 'nope')),
  missing_layer = expect_err_no_probe('missing_layer', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), layer = 'nope')),
  bad_design = expect_err_no_probe('interaction', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), design = '~ group * sex')),
  reserved_cov = expect_err_no_probe('reserved_cov', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), covariates = c('group'))),
  unlisted_cov = expect_err_no_probe('unlisted_cov', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), design = '~ group + sex', covariates = c('sex', 'missing_cov'))),
  bad_padj = expect_err_no_probe('bad_padj', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), padj = NaN)),
  bad_lfc = expect_err_no_probe('bad_lfc', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), lfc = -1)),
  bad_min_cells = expect_err_no_probe('bad_min_cells', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'B')), min_cells = 1.5)),
  bad_contrast = expect_err_no_probe('bad_contrast', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A', 'A')))),
  contrast_collision = expect_err_no_probe('contrast_collision', function()
    smartcyto_pseudobulk_de(obj, {json.dumps(str(out_dir))}, list(c('A/B', 'C'), c('A_B', 'C'))))
)

obj_col <- obj
obj_col$celltype <- c(rep('T cells', 20), rep('T_cells', 20))
errs$ct_collision <- expect_err_no_probe('ct_collision', function()
  smartcyto_pseudobulk_de(obj_col, {json.dumps(str(out_dir))}, list(c('A', 'B'))))

# Now a valid call probes edgeR once and returns normalized not_computed shape.
res <- smartcyto_pseudobulk_de(
  object = obj,
  out_dir = {json.dumps(str(out_dir))},
  contrasts = list(c('A', 'B')),
  celltype_col = 'celltype',
  sample_col = 'Sample',
  group_col = 'Group',
  design = '~ group',
  covariates = c('sex'),
  min_cells = 2L
)
cat(jsonlite::toJSON(list(errs = errs, probes = .edger_probe_calls, res = res), auto_unbox = TRUE, null = 'null'))
"""
    proc = subprocess.run(["Rscript", "-e", script], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["probes"] == 1
    assert "interaction" in payload["errs"]["bad_design"].lower()
    assert "reserved" in payload["errs"]["reserved_cov"].lower()
    assert "collision" in payload["errs"]["contrast_collision"].lower()
    assert "collision" in payload["errs"]["ct_collision"].lower()

    res = payload["res"]
    assert res["computed"] is False
    assert res["missing_packages"] == ["edgeR"]
    assert res["edgeR_version"] is None
    assert res["design"] == "~group + sex"
    assert res["covariates"] == ["sex"]
    assert res["min_cells"] == 2
    assert res["n_contrasts_requested"] == 2
    assert res["n_contrasts_computed"] == 0
    assert res["n_contrasts_not_computed"] == 2
    assert res["output_paths"] == []
    assert res["results"] == []
    assert not out_dir.exists()


@pytest.mark.asyncio
async def test_pseudobulk_de_python_wrapper_end_to_end_with_stub_edger(tmp_path, monkeypatch):
    """Exercise pseudobulk_de Python wrapper -> R script -> response normalization with stub edgeR."""
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    lib_dir = tmp_path / "rlib"
    trace_file = tmp_path / "edger_wrapper_trace.jsonl"
    _build_stub_edger_lib(lib_dir, trace_file)
    wdir = tmp_path / "session"
    wdir.mkdir()
    (wdir / "seurat_object.qs2").write_bytes(b"placeholder")

    last_code = ""
    last_var = ""

    async def fake_workdir(_sid):
        return wdir

    async def fake_call(rfunction, args, **kwargs):
        nonlocal last_code, last_var
        if rfunction == ".setup":
            last_code = args["code"]
            m = re.search(r"(\S+) <- smartcyto_pseudobulk_de\(", last_code)
            assert m, last_code
            last_var = m.group(1)
            return None
        script = f"""
.libPaths(c({json.dumps(str(lib_dir))}, .libPaths()))
source({json.dumps(str(PSEUDOBULK_R))})
library(Seurat)
{TOY_OBJECT_R}
{_PB_META_R}
{last_code}
cat(jsonlite::toJSON({last_var}, auto_unbox = TRUE, null = 'null'))
"""
        env = {**os.environ, "R_LIBS_USER": str(lib_dir)}
        proc = subprocess.run(["Rscript", "-e", script], capture_output=True, text=True, timeout=120, env=env)
        assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
        return json.loads(proc.stdout.strip().splitlines()[-1])

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)
    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call)

    # Success path via default "~ group" + covariates auto-append.
    res_ok = await seurat_prep.pseudobulk_de(
        session_id="s1",
        contrasts=json.dumps([["A", "B"]]),
        celltypes=json.dumps(["Excitatory neurons"]),
        design="~ group",
        covariates=json.dumps(["sex"]),
        min_cells=3,
    )
    assert res_ok["status"] == "success", res_ok
    assert res_ok["object_modified"] is False
    c_ok = res_ok["content"]
    assert c_ok["computed"] is True
    assert c_ok["edgeR_version"] == "0.0.1"
    assert c_ok["design"] == "~group + sex"
    assert c_ok["covariates"] == ["sex"]
    assert c_ok["missing_packages"] == []
    assert c_ok["n_contrasts_computed"] == 1
    assert (wdir / c_ok["output_paths"][0]).exists()

    # All-uncomputable path when edgeR IS installed: top-level reason summarizes cause.
    res_nc = await seurat_prep.pseudobulk_de(
        session_id="s1",
        contrasts=json.dumps([["A", "B"]]),
        celltypes=json.dumps(["Oligodendrocytes"]),
        design="~ group",
    )
    assert res_nc["status"] == "not_computed", res_nc
    assert res_nc["object_modified"] is False
    c_nc = res_nc["content"]
    assert c_nc["computed"] is False
    assert c_nc["missing_packages"] == []
    assert c_nc["n_contrasts_computed"] == 0
    assert c_nc["n_contrasts_not_computed"] == 1
    assert "at least 1 donor" in c_nc["reason"].lower()
    row_nc = c_nc["results"][0]
    assert row_nc["coef_index"] is None
    assert row_nc["coef_name"] is None


def test_pseudobulk_de_edger_plumbing_contract(tmp_path):
    """Verify exact edgeR call sequence, coef matching, covariates, and CSV schema."""
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    lib_dir = tmp_path / "rlib"
    trace_file = tmp_path / "edger_trace.jsonl"
    out_dir = tmp_path / "pseudobulk-output"
    _build_stub_edger_lib(lib_dir, trace_file)

    script = f"""
.libPaths(c({json.dumps(str(lib_dir))}, .libPaths()))
source({json.dumps(str(PSEUDOBULK_R))})
set.seed(1)
counts <- matrix(rpois(30 * 40, 1), nrow = 30, ncol = 40,
                 dimnames = list(paste0('g', 1:30), paste0('c', 1:40)))
grp <- rep(c('A', 'B'), each = 20)
counts[1:5, 1:20] <- counts[1:5, 1:20] + 30
counts[21:25, 21:40] <- counts[21:25, 21:40] + 30
obj <- Seurat::CreateSeuratObject(counts)
obj$Sample <- c(rep('D1', 9), rep('D2', 10), 'D3', rep('D4', 10), rep('D5', 10))
obj$Group <- grp
obj$celltype <- c(rep('Excitatory neurons', 35), rep('Oligodendrocytes', 5))
obj$sex <- ifelse(obj$Sample %in% c('D1', 'D4'), 'F', 'M')

res1 <- smartcyto_pseudobulk_de(
  object = obj,
  out_dir = {json.dumps(str(out_dir))},
  contrasts = list(c('A', 'B')),
  celltype_col = 'celltype',
  sample_col = 'Sample',
  group_col = 'Group',
  design = '~ group',
  celltypes = c('Excitatory neurons', 'Oligodendrocytes'),
  min_cells = 3L
)

# Design with covariate listed BEFORE group: coef must match group term (index 3, not 2).
res2 <- smartcyto_pseudobulk_de(
  object = obj,
  out_dir = {json.dumps(str(tmp_path / "pb_cov"))},
  contrasts = list(c('A', 'B')),
  celltype_col = 'celltype',
  sample_col = 'Sample',
  group_col = 'Group',
  design = '~ sex + group',
  covariates = c('sex'),
  celltypes = c('Excitatory neurons'),
  min_cells = NULL
)

# All-FALSE filterByExpr must mark contrast not_computed without crashing.
assign('.stub_edger_all_false', TRUE, envir = .GlobalEnv)
res3 <- smartcyto_pseudobulk_de(
  object = obj,
  out_dir = {json.dumps(str(tmp_path / "pb_empty"))},
  contrasts = list(c('A', 'B')),
  celltype_col = 'celltype',
  sample_col = 'Sample',
  group_col = 'Group',
  celltypes = c('Excitatory neurons')
)

cat(jsonlite::toJSON(list(res1 = res1, res2 = res2, res3 = res3), auto_unbox = TRUE, null = 'null'))
"""
    env = {**os.environ, "R_LIBS_USER": str(lib_dir)}
    proc = subprocess.run(
        ["Rscript", "-e", script],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])

    # res1: Excitatory neurons runs with 4 kept donors (D3 dropped by min_cells=3);
    # Oligodendrocytes has only group B donor (D5) so contrast is not_computed.
    res1 = payload["res1"]
    assert res1["computed"] is True
    assert res1["n_contrasts_requested"] == 2
    assert res1["n_contrasts_computed"] == 1
    assert res1["n_contrasts_not_computed"] == 1

    by_ct = {r["celltype"]: r for r in res1["results"]}
    exc = by_ct["Excitatory neurons"]
    assert exc["status"] == "done"
    assert exc["output_path"] == "pseudobulk-output/edgeR@Excitatory_neurons@A_vs_B.csv"
    assert exc["coef_index"] == 2
    assert exc["coef_name"] == "groupA"
    assert exc["n_genes_input"] == 30
    assert exc["n_genes_tested"] == 30
    assert exc["n_donors_kept"] == 4
    assert exc["n_donors_dropped_min_cells"] == 1
    assert exc["n_donors_by_group"] == {"A": 2, "B": 2}
    assert exc["n_cells_by_group"] == {"A": 19, "B": 15}
    assert exc["cells_per_donor"] == {"D1": 9, "D2": 10, "D4": 10, "D5": 5}

    csv_path = out_dir / "edgeR@Excitatory_neurons@A_vs_B.csv"
    assert csv_path.exists()
    rows = _read_csv(csv_path)
    assert list(rows[0].keys()) == EDGER_COLUMNS
    assert len(rows) == 30
    g1 = next(r for r in rows if r["gene"] == "g1")
    g21 = next(r for r in rows if r["gene"] == "g21")
    assert float(g1["logFC"]) > 0  # higher in ident_1 ('A')
    assert float(g21["logFC"]) < 0  # higher in ident_2 ('B')

    oligo = by_ct["Oligodendrocytes"]
    assert oligo["status"] == "not_computed"
    assert oligo["coef_index"] is None
    assert oligo["coef_name"] is None
    assert not (out_dir / "edgeR@Oligodendrocytes@A_vs_B.csv").exists()

    # res2: ~ sex + group puts group term at coef=3, NOT coef=2.
    exc_cov = payload["res2"]["results"][0]
    assert exc_cov["status"] == "done"
    assert exc_cov["coef_index"] == 3
    assert exc_cov["coef_name"] == "groupA"
    assert exc_cov["n_donors_kept"] == 5  # min_cells=NULL keeps D3

    # res3: all-FALSE filterByExpr produces not_computed with 0 tested genes.
    exc_empty = payload["res3"]["results"][0]
    assert exc_empty["status"] == "not_computed"
    assert exc_empty["coef_index"] is None
    assert exc_empty["coef_name"] is None
    assert exc_empty["n_genes_tested"] == 0
    assert "filterByExpr" in exc_empty["reason"]

    # Check recorded edgeR call sequence order for res1 & res2.
    calls = [json.loads(line) for line in trace_file.read_text().splitlines() if line.strip()]
    fns = [c["fn"] for c in calls[:7]]
    assert fns == [
        "DGEList",
        "filterByExpr",
        "calcNormFactors",
        "estimateDisp",
        "glmQLFit",
        "glmQLFTest",
        "topTags",
    ]
    assert calls[0]["levels"] == ["B", "A"]
    assert calls[1]["has_group"] is True and calls[1]["has_design"] is False
    assert calls[2]["method"] == "TMM"
    assert calls[5]["coef"] == 2
    assert calls[6]["n"] == "Inf"
    # Second run (with covariate) used design matrix in filterByExpr and coef=3.
    assert calls[8]["has_design"] is True
    assert calls[12]["coef"] == 3


def test_pseudobulk_de_design_guards_trycatch_and_collisions(tmp_path):
    """Verify NA covariate, rank-deficiency, low df, coef mismatch, tryCatch, atomic write, and collisions."""
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    lib_dir = tmp_path / "rlib"
    trace_file = tmp_path / "edger_guards_trace.jsonl"
    out_tc = tmp_path / "pb_trycatch"
    _build_stub_edger_lib(lib_dir, trace_file)

    script = f"""
.libPaths(c({json.dumps(str(lib_dir))}, .libPaths()))
source({json.dumps(str(PSEUDOBULK_R))})
set.seed(2)
counts <- matrix(rpois(12 * 30, 5), nrow = 12, ncol = 30,
                 dimnames = list(paste0('g', 1:12), paste0('c', 1:30)))
obj <- Seurat::CreateSeuratObject(counts)
obj$Sample <- rep(c('D1', 'D2', 'D3', 'D4', 'D5', 'D6'), each = 5)
obj$Group <- rep(c('A', 'B', 'C'), each = 10)
obj$celltype <- 'Exc'
obj$sex <- c(rep('F', 5), rep('M', 5), rep('F', 5), rep('M', 5), rep('F', 5), rep('M', 5))
obj$sex_na <- obj$sex
obj$sex_na[1:5] <- NA_character_
# Collinear with Group A vs B:
obj$batch_collinear <- ifelse(obj$Group == 'A', 'b1', 'b2')

res_na <- smartcyto_pseudobulk_de(
  obj, {json.dumps(str(tmp_path / "pb_na"))}, list(c('A', 'B')),
  design = '~ group', covariates = c('sex_na')
)
res_rank <- smartcyto_pseudobulk_de(
  obj, {json.dumps(str(tmp_path / "pb_rank"))}, list(c('A', 'B')),
  design = '~ group + batch_collinear'
)
# Only 2 donors in A vs C (D1/D2 vs D5/D6 -> keep 1 per group via a subset obj)
obj_df <- subset(obj, cells = colnames(obj)[obj$Sample %in% c('D1', 'D5')])
res_df <- smartcyto_pseudobulk_de(
  obj_df, {json.dumps(str(tmp_path / "pb_df"))}, list(c('A', 'C')),
  design = '~ group'
)
# No-intercept formula yields 2 coefs for 'group' term -> coef_count mismatch guard.
res_coef <- smartcyto_pseudobulk_de(
  obj, {json.dumps(str(tmp_path / "pb_coef"))}, list(c('A', 'B')),
  design = '~ 0 + group'
)

# Per-contrast tryCatch: fail contrast containing group 'B', let 'A vs C' succeed.
assign('.stub_edger_fail_if_level', 'B', envir = .GlobalEnv)
res_tc <- smartcyto_pseudobulk_de(
  obj, {json.dumps(str(out_tc))}, list(c('A', 'B'), c('A', 'C')),
  design = '~ group'
)
rm('.stub_edger_fail_if_level', envir = .GlobalEnv)

# Atomic write failure must leave no .tmp file behind (target is an existing directory).
atomic_dir <- {json.dumps(str(tmp_path / "atomic_fail"))}
dir.create(file.path(atomic_dir, "target.csv"), recursive = TRUE)
atomic_err <- tryCatch({{
  .smartcyto_pb_write_table_atomic(data.frame(gene = 'g1', logFC = 1), file.path(atomic_dir, "target.csv"))
  NULL
}}, error = function(e) conditionMessage(e))
atomic_tmps <- list.files(atomic_dir, all.files = TRUE, pattern = "[.]tmp$")

# pseudobulk_counts collision detection & NA-sample accounting with empty maps.
obj_col <- obj
obj_col$celltype <- c(rep('T cells', 15), rep('T_cells', 15))
counts_col_err <- tryCatch({{
  smartcyto_pseudobulk_counts(obj_col, {json.dumps(str(tmp_path / "pb_col"))})
  NULL
}}, error = function(e) conditionMessage(e))

obj_na_ct <- obj
obj_na_ct$Sample[1:5] <- NA_character_
obj_na_ct$celltype <- c(rep('OnlyNA', 5), rep('Mixed', 25))
obj_na_ct$Sample[6] <- ''
res_na_counts <- smartcyto_pseudobulk_counts(obj_na_ct, {json.dumps(str(tmp_path / "pb_na_counts"))})

# Design error checks (also directly with edgeR installed/stubbed).
err_custom_unlisted <- tryCatch({{
  smartcyto_pseudobulk_de(obj, {json.dumps(str(tmp_path / "pb_e1"))}, list(c('A', 'B')),
                          design = '~ group + sex', covariates = c('sex', 'batch_collinear'))
  NULL
}}, error = function(e) conditionMessage(e))
err_interact_star <- tryCatch({{
  smartcyto_pseudobulk_de(obj, {json.dumps(str(tmp_path / "pb_e2"))}, list(c('A', 'B')),
                          design = '~ group * sex')
  NULL
}}, error = function(e) conditionMessage(e))
err_interact_colon <- tryCatch({{
  smartcyto_pseudobulk_de(obj, {json.dumps(str(tmp_path / "pb_e3"))}, list(c('A', 'B')),
                          design = '~ group + group:sex')
  NULL
}}, error = function(e) conditionMessage(e))
err_reserved_group <- tryCatch({{
  smartcyto_pseudobulk_de(obj, {json.dumps(str(tmp_path / "pb_e4"))}, list(c('A', 'B')),
                          covariates = c('group'))
  NULL
}}, error = function(e) conditionMessage(e))

cat(jsonlite::toJSON(list(
  res_na = res_na,
  res_rank = res_rank,
  res_df = res_df,
  res_coef = res_coef,
  res_tc = res_tc,
  atomic_err = atomic_err,
  atomic_tmps = as.list(atomic_tmps),
  counts_col_err = counts_col_err,
  res_na_counts = res_na_counts,
  err_custom_unlisted = err_custom_unlisted,
  err_interact_star = err_interact_star,
  err_interact_colon = err_interact_colon,
  err_reserved_group = err_reserved_group
), auto_unbox = TRUE, null = 'null'))
"""
    env = {**os.environ, "R_LIBS_USER": str(lib_dir)}
    proc = subprocess.run(["Rscript", "-e", script], capture_output=True, text=True, timeout=120, env=env)
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    p = json.loads(proc.stdout.strip().splitlines()[-1])

    for key, substr in (
        ("res_na", "missing values"),
        ("res_rank", "rank-deficient"),
        ("res_df", "residual degrees of freedom"),
        ("res_coef", "expected exactly 1 coefficient"),
    ):
        r = p[key]
        assert r["computed"] is False
        assert r["missing_packages"] == []
        assert r["n_contrasts_computed"] == 0
        assert r["n_contrasts_not_computed"] == 1
        assert substr in r["reason"].lower()
        row = r["results"][0]
        assert row["status"] == "not_computed"
        assert row["coef_index"] is None
        assert row["coef_name"] is None

    res_tc = p["res_tc"]
    assert res_tc["computed"] is True
    assert res_tc["n_contrasts_computed"] == 1
    assert res_tc["n_contrasts_not_computed"] == 1
    by_cc = {r["contrast"]: r for r in res_tc["results"]}
    assert by_cc["A vs B"]["status"] == "not_computed"
    assert "Simulated glmQLFit failure" in by_cc["A vs B"]["reason"]
    assert by_cc["A vs B"]["coef_index"] is None
    assert by_cc["A vs B"]["coef_name"] is None
    assert not (out_tc / "edgeR@Exc@A_vs_B.csv").exists()
    assert not list(out_tc.glob("*.tmp"))
    assert by_cc["A vs C"]["status"] == "done"
    assert (out_tc / "edgeR@Exc@A_vs_C.csv").exists()

    assert p["atomic_err"] is not None
    assert p["atomic_tmps"] == []
    assert "collision" in p["counts_col_err"].lower()

    na_by_ct = {r["celltype"]: r for r in p["res_na_counts"]["celltypes"]}
    only_na = na_by_ct["OnlyNA"]
    assert only_na["status"] == "not_computed"
    assert only_na["written"] is False
    assert only_na["n_cells_total"] == 5
    assert only_na["n_cells_valid_sample"] == 0
    assert only_na["n_cells_na_sample"] == 5
    assert only_na["cells_per_donor"] == {}
    assert only_na["groups"] == {}

    mixed = na_by_ct["Mixed"]
    assert mixed["n_cells_total"] == 25
    assert mixed["n_cells_valid_sample"] == 24
    assert mixed["n_cells_na_sample"] == 1
    assert mixed["n_cells_total"] == mixed["n_cells_valid_sample"] + mixed["n_cells_na_sample"]

    assert "not referenced" in p["err_custom_unlisted"].lower()
    assert "interaction" in p["err_interact_star"].lower()
    assert "interaction" in p["err_interact_colon"].lower()
    assert "reserved" in p["err_reserved_group"].lower()


def test_pseudobulk_split_assay5_layers_literal_match_and_scoped_join(tmp_path):
    """Verify Assay5 JoinLayers(layers = layer) leaves other split layers untouched and matches literally."""
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    out_dir = tmp_path / "pb_split"
    script = f"""
source({json.dumps(str(PSEUDOBULK_R))})
library(Seurat)
set.seed(3)
m1 <- matrix(rpois(10 * 6, 3), nrow = 10, ncol = 6,
             dimnames = list(paste0('g', 1:10), paste0('c', 1:6)))
m2 <- matrix(rpois(10 * 6, 4), nrow = 10, ncol = 6,
             dimnames = list(paste0('g', 1:10), paste0('c', 7:12)))
obj1 <- CreateSeuratObject(m1)
obj1 <- NormalizeData(obj1, verbose = FALSE)
obj2 <- CreateSeuratObject(m2)
obj2 <- NormalizeData(obj2, verbose = FALSE)
obj <- merge(obj1, obj2)
obj$Sample <- rep(c('D1', 'D2'), each = 6)
obj$Group <- rep(c('A', 'B'), each = 6)
obj$celltype <- 'Exc'

layers_before <- SeuratObject::Layers(obj[['RNA']])

# Capture exact JoinLayers call arguments and verify data.* layers stay split on joined copy.
join_log <- list()
orig_join <- SeuratObject::JoinLayers
joined_layers_after <- NULL
trace_env <- new.env(parent = globalenv())
SeuratObject_ns <- asNamespace('SeuratObject')
local_join <- function(object, layers = NULL, ...) {{
  join_log[[length(join_log) + 1L]] <<- if (is.null(layers)) '__NULL__' else as.character(layers)
  out <- orig_join(object, layers = layers, ...)
  joined_layers_after <<- SeuratObject::Layers(out)
  out
}}
unlockBinding('JoinLayers', SeuratObject_ns)
assign('JoinLayers', local_join, envir = SeuratObject_ns)
on.exit({{
  assign('JoinLayers', orig_join, envir = SeuratObject_ns)
  lockBinding('JoinLayers', SeuratObject_ns)
}}, add = TRUE)

res <- smartcyto_pseudobulk_counts(obj, {json.dumps(str(out_dir))})
layers_caller_after <- SeuratObject::Layers(obj[['RNA']])

# Expected exact sums across m1 and m2.
exp_d1 <- as.integer(rowSums(m1))
exp_d2 <- as.integer(rowSums(m2))

# Add layer 'countsXv1.1' and verify requesting 'counts.v1' does NOT regex-overmatch it.
obj_dot <- obj
SeuratObject::LayerData(obj_dot[['RNA']], layer = 'countsXv1.1') <- m1
dot_err <- tryCatch({{
  .smartcyto_pb_counts_matrix(obj_dot, assay = 'RNA', layer = 'counts.v1', join = FALSE)
  NULL
}}, error = function(e) conditionMessage(e))

cat(jsonlite::toJSON(list(
  res = res,
  layers_before = as.list(layers_before),
  layers_caller_after = as.list(layers_caller_after),
  joined_layers_after = as.list(joined_layers_after),
  join_log = join_log,
  exp_d1 = as.list(exp_d1),
  exp_d2 = as.list(exp_d2),
  genes = as.list(rownames(m1)),
  dot_err = dot_err
), auto_unbox = TRUE, null = 'null'))
"""
    proc = subprocess.run(["Rscript", "-e", script], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    p = json.loads(proc.stdout.strip().splitlines()[-1])

    assert any(layer.startswith("counts.") for layer in p["layers_before"])
    assert p["join_log"] == ["counts"]
    assert "counts" in p["joined_layers_after"]
    assert any(layer.startswith("data.") for layer in p["joined_layers_after"])
    # Caller's object remains unjoined.
    assert p["layers_caller_after"] == p["layers_before"]
    assert p["dot_err"] is not None
    assert "counts.v1" in p["dot_err"]

    csv_rows = _read_csv(out_dir / "pseudobulk_counts.Exc.csv")
    by_g = {r["gene"]: r for r in csv_rows}
    for g, d1, d2 in zip(p["genes"], p["exp_d1"], p["exp_d2"]):
        assert int(by_g[g]["D1"]) == d1
        assert int(by_g[g]["D2"]) == d2


# ---------------------------------------------------------------------------
# 5. Real execution of pseudobulk_support (18-row fixture + zero-hit flags)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pseudobulk_support_18_row_fixture_and_zero_hits(session_id):
    wdir = await workdir(session_id)
    de_dir = wdir / "differential-output"
    pb_dir = wdir / "pseudobulk-output"

    pb_cts = ["Excitatory_neurons", "Oligodendrocytes", "Astrocytes"]
    de_map = {
        "Excitatory_neurons": "Excitatory_neuron",
        "Oligodendrocytes": "Oligodendrocyte",
        "Astrocytes": "Astrocyte",
    }
    contrasts = [
        "AD_A152T_vs_Sporadic_AD",
        "AD_A152T_vs_Control",
        "Sporadic_AD_vs_Control",
        "PSP_A152T_vs_Sporadic_PSP",
        "PSP_A152T_vs_Control",
        "Sporadic_PSP_vs_Control",
    ]

    for pb_ct in pb_cts:
        de_ct = de_map[pb_ct]
        for contrast in contrasts:
            if pb_ct == "Excitatory_neurons" and contrast == "AD_A152T_vs_Control":
                # 4 SC DEGs (G1, G2, G3 up; G4 down), G5 fails lfc filter.
                # 3 PB hits (G1 up -> concordant, G2 down -> DISCORDANT, G6 up -> PB-only).
                sc_rows = [
                    {"gene": "G1", "avg_log2FC": 1.2, "p_val_adj": 0.001},
                    {"gene": "G2", "avg_log2FC": 0.8, "p_val_adj": 0.01},
                    {"gene": "G3", "avg_log2FC": 0.9, "p_val_adj": 0.02},
                    {"gene": "G4", "avg_log2FC": -1.1, "p_val_adj": 0.005},
                    {"gene": "G5", "avg_log2FC": 0.3, "p_val_adj": 0.001},
                ]
                pb_rows = [
                    {"gene": "G1", "logFC": 0.7, "logCPM": 5.0, "F": 12.0, "PValue": 0.001, "FDR": 0.01},
                    {"gene": "G2", "logFC": -0.6, "logCPM": 5.0, "F": 10.0, "PValue": 0.002, "FDR": 0.02},
                    {"gene": "G6", "logFC": 0.5, "logCPM": 4.0, "F": 9.0, "PValue": 0.004, "FDR": 0.03},
                    {"gene": "G3", "logFC": 0.4, "logCPM": 4.0, "F": 1.0, "PValue": 0.4, "FDR": 0.6},
                ]
            elif pb_ct == "Oligodendrocytes" and contrast == "AD_A152T_vs_Control":
                # Both non-zero hits, ZERO overlap -> genuine 0.0%, zero_hit=False.
                sc_rows = [{"gene": "S1", "avg_log2FC": 1.0, "p_val_adj": 0.01}]
                pb_rows = [{"gene": "P1", "logFC": 1.0, "logCPM": 5.0, "F": 10.0, "PValue": 0.001, "FDR": 0.01}]
            elif pb_ct == "Astrocytes" and contrast == "Sporadic_PSP_vs_Control":
                # Zero single-cell hits, non-zero PB hits -> zero_sc_hits, support_pct=None.
                sc_rows = [{"gene": "G1", "avg_log2FC": 0.2, "p_val_adj": 0.2}]
                pb_rows = [{"gene": "G1", "logFC": 0.8, "logCPM": 5.0, "F": 11.0, "PValue": 0.001, "FDR": 0.01}]
            else:
                # Zero edgeR hits -> zero_pb_hits, support_pct must be None (NOT 0.0%).
                sc_rows = [{"gene": "G1", "avg_log2FC": 1.0, "p_val_adj": 0.01}]
                pb_rows = [{"gene": "G1", "logFC": 0.2, "logCPM": 4.0, "F": 0.5, "PValue": 0.5, "FDR": 0.8}]

            _write_csv(
                de_dir / f"de.{de_ct}@{contrast}.csv",
                ["gene", "avg_log2FC", "p_val_adj"],
                sc_rows,
            )
            _write_csv(
                pb_dir / f"edgeR@{pb_ct}@{contrast}.csv",
                EDGER_COLUMNS,
                pb_rows,
            )

    res = await seurat_prep.pseudobulk_support(
        session_id=session_id,
        de_dir="differential-output",
        pseudobulk_dir="pseudobulk-output",
        padj=0.05,
        lfc=0.5,
        celltype_map=json.dumps(de_map),
    )
    assert res["status"] == "success", res
    assert res["object_modified"] is False
    content = res["content"]
    assert content["n_rows"] == 18
    assert content["n_matched"] == 18
    assert content["n_missing_de"] == 0
    assert content["n_zero_pb_hits"] == 15
    assert content["n_zero_sc_hits"] == 1
    assert content["n_zero_hit"] == 16
    assert content["output_path"] == "pseudobulk-output/pseudobulk_support.csv"

    by_key = {(r["celltype"], r["contrast"]): r for r in content["rows"]}
    exc_ad = by_key[("Excitatory_neurons", "AD_A152T_vs_Control")]
    assert exc_ad["status"] == "ok"
    assert exc_ad["zero_hit"] is False
    assert exc_ad["tested_genes"] == 4
    assert exc_ad["pb_hits"] == 3
    assert exc_ad["sc_hits"] == 4
    assert exc_ad["supported"] == 2
    assert exc_ad["concordant"] == 1
    assert exc_ad["support_pct"] == 50.0
    assert exc_ad["pb_in_sc_pct"] == 66.7
    assert exc_ad["concordance_pct"] == 50.0

    # Genuine non-overlap when both tests had hits.
    oligo_ad = by_key[("Oligodendrocytes", "AD_A152T_vs_Control")]
    assert oligo_ad["status"] == "ok"
    assert oligo_ad["zero_hit"] is False
    assert oligo_ad["support_pct"] == 0.0

    # Zero SC hits flagged, not reported as 0.0%.
    astro_psp = by_key[("Astrocytes", "Sporadic_PSP_vs_Control")]
    assert astro_psp["status"] == "zero_sc_hits"
    assert astro_psp["zero_hit"] is True
    assert astro_psp["support_pct"] is None

    # Zero PB hits flagged, not reported as 0.0%.
    astro_ad = by_key[("Astrocytes", "AD_A152T_vs_Control")]
    assert astro_ad["status"] == "zero_pb_hits"
    assert astro_ad["zero_hit"] is True
    assert astro_ad["support_pct"] is None
    assert astro_ad["pb_in_sc_pct"] is None

    totals = content["totals"]
    assert totals["pb_hits"] == 5
    assert totals["sc_hits"] == 20
    assert totals["supported"] == 2
    assert totals["concordant"] == 1
    assert totals["support_pct"] == 10.0
    assert totals["concordance_pct"] == 50.0

    # CSV artifact has 18 rows and blank (not 0.0) support_pct for zero-hit rows.
    csv_rows = _read_csv(wdir / content["output_path"])
    assert len(csv_rows) == 18
    zero_row = next(
        r for r in csv_rows
        if r["celltype"] == "Astrocytes" and r["contrast"] == "AD_A152T_vs_Control"
    )
    assert zero_row["support_pct"] == ""
    assert zero_row["zero_hit"] == "true"

    totals_file = wdir / content["totals_path"]
    assert totals_file.exists()
    assert json.loads(totals_file.read_text())["totals"] == totals


@pytest.mark.asyncio
async def test_pseudobulk_support_handles_missing_de_and_empty_dir(session_id):
    wdir = await workdir(session_id)
    assert (await seurat_prep.pseudobulk_support(session_id=session_id))["status"] == "error"

    _write_csv(
        wdir / "pseudobulk-output" / "edgeR@T_cells@A_vs_B.csv",
        EDGER_COLUMNS,
        [{"gene": "G1", "logFC": 1.0, "logCPM": 4.0, "F": 9.0, "PValue": 0.001, "FDR": 0.01}],
    )
    # Missing de_dir itself is now an explicit error.
    res_no_de_dir = await seurat_prep.pseudobulk_support(session_id=session_id)
    assert res_no_de_dir["status"] == "error"
    assert "differential-output" in res_no_de_dir["content"]

    # Existing de_dir with missing per-contrast file yields missing_de row.
    (wdir / "differential-output").mkdir(parents=True, exist_ok=True)
    res = await seurat_prep.pseudobulk_support(session_id=session_id)
    assert res["status"] == "success"
    assert res["content"]["n_rows"] == 1
    assert res["content"]["n_matched"] == 0
    assert res["content"]["n_missing_de"] == 1
    assert res["content"]["rows"][0]["status"] == "missing_de"


@pytest.mark.asyncio
async def test_pseudobulk_support_security_and_error_handling(tmp_path, monkeypatch):
    """Cover space-normalized celltype_map, POSIX rel dirs, symlink escapes, dir/CSV errors."""
    wdir = tmp_path / "sess"
    outside = tmp_path / "outside"
    outside.mkdir(parents=True)
    (wdir / "differential-output").mkdir(parents=True)
    (wdir / "pseudobulk-output").mkdir(parents=True)
    assert not (wdir / "seurat_object.qs2").exists()

    async def fake_workdir(_sid):
        return wdir

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)

    # Space-normalized celltype_map ("Excitatory neuron" -> "Excitatory_neuron") + rel-dir normalization.
    _write_csv(
        wdir / "pseudobulk-output" / "edgeR@T_cells@A_vs_B.csv",
        EDGER_COLUMNS,
        [{"gene": "G1", "logFC": 1.0, "logCPM": 4.0, "F": 9.0, "PValue": 0.001, "FDR": 0.01}],
    )
    _write_csv(
        wdir / "differential-output" / "de.Excitatory_neuron@A_vs_B.csv",
        ["gene", "avg_log2FC", "p_val_adj"],
        [{"gene": "G1", "avg_log2FC": 1.2, "p_val_adj": 0.01}],
    )
    res_ok = await seurat_prep.pseudobulk_support(
        session_id="s",
        de_dir="./differential-output//",
        pseudobulk_dir="./pseudobulk-output//",
        celltype_map=json.dumps({"T_cells": "Excitatory neuron"}),
    )
    assert res_ok["status"] == "success", res_ok
    assert res_ok["content"]["de_dir"] == "differential-output"
    assert res_ok["content"]["pseudobulk_dir"] == "pseudobulk-output"
    assert res_ok["content"]["n_matched"] == 1
    assert res_ok["content"]["rows"][0]["de_celltype"] == "Excitatory_neuron"
    assert res_ok["content"]["rows"][0]["support_pct"] == 100.0

    # Traversal in celltype_map rejected explicitly instead of silently mangled.
    res_trav = await seurat_prep.pseudobulk_support(
        session_id="s",
        celltype_map=json.dumps({"T_cells": "x/../../outside"}),
    )
    assert res_trav["status"] == "error"

    # Malformed DE CSV missing required columns -> explicit error naming file.
    bad_de = wdir / "differential-output" / "de.T_cells@A_vs_B.csv"
    _write_csv(bad_de, ["gene", "wrong_col"], [{"gene": "G1", "wrong_col": 1}])
    res_bad_de = await seurat_prep.pseudobulk_support(session_id="s")
    assert res_bad_de["status"] == "error"
    assert "de.T_cells@A_vs_B.csv" in res_bad_de["content"]
    bad_de.unlink()

    # Directory at de_file path -> explicit error.
    bad_de.mkdir()
    res_dir_de = await seurat_prep.pseudobulk_support(session_id="s")
    assert res_dir_de["status"] == "error"
    assert "not a regular file" in res_dir_de["content"].lower()
    bad_de.rmdir()

    # Symlink escaping de_dir -> explicit error.
    secret_de = outside / "secret_de.csv"
    _write_csv(secret_de, ["gene", "avg_log2FC", "p_val_adj"], [{"gene": "G1", "avg_log2FC": 1.0, "p_val_adj": 0.01}])
    bad_de.symlink_to(secret_de)
    res_sym_de = await seurat_prep.pseudobulk_support(session_id="s")
    assert res_sym_de["status"] == "error"
    assert "outside" in res_sym_de["content"].lower()
    bad_de.unlink()

    # Malformed PB CSV missing required columns -> explicit error naming file.
    pb_file = wdir / "pseudobulk-output" / "edgeR@T_cells@A_vs_B.csv"
    _write_csv(pb_file, ["gene", "logFC"], [{"gene": "G1", "logFC": 1.0}])
    res_bad_pb = await seurat_prep.pseudobulk_support(session_id="s")
    assert res_bad_pb["status"] == "error"
    assert "edgeR@T_cells@A_vs_B.csv" in res_bad_pb["content"]
    pb_file.unlink()

    # Symlink escaping pseudobulk_dir -> explicit error.
    secret_pb = outside / "secret_pb.csv"
    _write_csv(secret_pb, EDGER_COLUMNS, [{"gene": "G1", "logFC": 1.0, "logCPM": 4.0, "F": 9.0, "PValue": 0.001, "FDR": 0.01}])
    pb_file.symlink_to(secret_pb)
    res_sym_pb = await seurat_prep.pseudobulk_support(session_id="s")
    assert res_sym_pb["status"] == "error"
    assert "outside" in res_sym_pb["content"].lower()
    pb_file.unlink()

    # pseudobulk_dir is a file / de_dir is a file -> explicit error.
    plain_file = wdir / "not_a_dir"
    plain_file.write_text("x", encoding="utf-8")
    assert (await seurat_prep.pseudobulk_support(session_id="s", pseudobulk_dir="not_a_dir"))["status"] == "error"
    assert (await seurat_prep.pseudobulk_support(session_id="s", de_dir="not_a_dir"))["status"] == "error"

    # pseudobulk-output symlink escaping session dir -> explicit error.
    wdir2 = tmp_path / "sess2"
    (wdir2 / "differential-output").mkdir(parents=True)
    (wdir2 / "pb_in").mkdir(parents=True)
    _write_csv(
        wdir2 / "pb_in" / "edgeR@T_cells@A_vs_B.csv",
        EDGER_COLUMNS,
        [{"gene": "G1", "logFC": 1.0, "logCPM": 4.0, "F": 9.0, "PValue": 0.001, "FDR": 0.01}],
    )
    (wdir2 / "pseudobulk-output").symlink_to(outside)

    async def fake_workdir2(_sid):
        return wdir2

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir2)
    res_out_esc = await seurat_prep.pseudobulk_support(session_id="s", pseudobulk_dir="pb_in")
    assert res_out_esc["status"] == "error"
    assert "outside" in res_out_esc["content"].lower()
