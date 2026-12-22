"""Tests for P1 summary and marker-check tools.

Covers:
1. FastMCP registration, typed schemas, subagent tool tuples, and prompt wiring.
2. ``smartcyto_summarise_de`` threshold counts (overall + per_group_counts,
   0-row tables, NA/NaN/Inf handling, preserved fields) and ``run_de`` integration.
3. Pure-Python ``summarise_de`` CSV tool (exact counts, group filtering, top_up/
   top_down ordering, lfc=0, zero-hit, path containment, symlinks, validation).
4. Pure-Python ``compare_de_sets`` CSV tool (overlap, direction concordance,
   Jaccard, zero-hit None semantics, deduplication, atomic CSV output, traversal
   rejection on inputs and ``output_name``).
5. ``summarise_composition`` on a real synthetic Seurat daemon object (overall,
   by_group, by_sample, descriptive group_fraction_summary, exact string filter,
   missing columns, atomic CSV output, read-only qs2).
6. ``check_marker_panel`` on a real synthetic Seurat daemon object (sparse math
   vs independent reference, missing_genes, single gene, Assay5 split-layer local
   join without mutating ``seurat_obj``, missing layer/assay/col, validation,
   read-only qs2).
"""

from __future__ import annotations

import ast
import csv
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from src.mcp_server import main, seurat_prep
from src.mcp_server.utils import call_rfunction, workdir

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TOY_OBJECT_R, seed_toy_object  # noqa: E402

SEURAT_DIR = Path(__file__).parent.parent / "seurat"
ANALYSIS_R = SEURAT_DIR / "analysis.R"
PERSIST_R = SEURAT_DIR / "seurat_persist.R"
SUMMARY_R = SEURAT_DIR / "summary.R"

DIFF_SUBAGENT = Path(__file__).parent.parent.parent / "subagents" / "differential.py"
ANNO_SUBAGENT = Path(__file__).parent.parent.parent / "subagents" / "celltype_annotation.py"
DIFF_PROMPT = Path(__file__).parent.parent.parent / "prompts" / "differential_sys.md"
ANNO_PROMPT = Path(__file__).parent.parent.parent / "prompts" / "celltype_annotation_sys.md"
MAIN_PROMPT = Path(__file__).parent.parent.parent / "prompts" / "main_sys.md"


def _extract_tuple(path: Path, var_name: str) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == var_name:
                    return tuple(ast.literal_eval(node.value))
    raise AssertionError(f"{var_name} not found in {path}")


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


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# ---------------------------------------------------------------------------
# 1. Registration, schemas, subagent tuples, and prompts
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_p1_tools_registered_and_wired():
    prep_tools = {t.name: t for t in await seurat_prep.mcp.list_tools()}
    main_tools = {t.name: t for t in await main.mcp.list_tools()}

    for name in ("summarise_de", "compare_de_sets", "check_marker_panel"):
        assert name in prep_tools, f"missing {name} on smart-cyto-seurat_prep"
    assert "summarise_composition" in main_tools, "missing summarise_composition on smart-cyto-main"

    assert {
        "session_id", "de_file", "padj", "lfc", "group", "group_col", "top_n"
    } <= set(prep_tools["summarise_de"].inputSchema["properties"])
    assert {
        "session_id", "de_file_a", "de_file_b", "padj", "lfc",
        "group_a", "group_b", "group_col", "output_name", "top_n",
    } <= set(prep_tools["compare_de_sets"].inputSchema["properties"])
    assert {
        "session_id", "genes", "group_by", "assay", "layer", "min_expr"
    } <= set(prep_tools["check_marker_panel"].inputSchema["properties"])
    assert {
        "session_id", "celltype_col", "group_col", "sample_col",
        "filter_col", "filter_values", "write_csv",
    } <= set(main_tools["summarise_composition"].inputSchema["properties"])

    diff_tools = _extract_tuple(DIFF_SUBAGENT, "_DIFFERENTIAL_TOOLS")
    assert not (set(diff_tools) - set(prep_tools)), f"unknown diff tools: {set(diff_tools) - set(prep_tools)}"
    assert "summarise_de" in diff_tools
    assert "compare_de_sets" in diff_tools

    anno_tools = _extract_tuple(ANNO_SUBAGENT, "_ANNOTATION_TOOLS")
    assert not (set(anno_tools) - set(prep_tools)), f"unknown anno tools: {set(anno_tools) - set(prep_tools)}"
    assert "check_marker_panel" in anno_tools

    diff_prompt = DIFF_PROMPT.read_text(encoding="utf-8")
    assert "summarise_de" in diff_prompt
    assert "compare_de_sets" in diff_prompt
    assert "seurat_object.qs2" in diff_prompt

    anno_prompt = ANNO_PROMPT.read_text(encoding="utf-8")
    assert "check_marker_panel" in anno_prompt

    main_prompt = MAIN_PROMPT.read_text(encoding="utf-8")
    for name in ("summarise_composition", "check_marker_panel", "summarise_de", "compare_de_sets"):
        assert name in main_prompt, f"{name} missing from main_sys.md"


# ---------------------------------------------------------------------------
# 2. Part 1A: smartcyto_summarise_de threshold counts in analysis.R + run_de
# ---------------------------------------------------------------------------


def test_smartcyto_summarise_de_threshold_counts_na_and_zero_row():
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    script = f"""
source({json.dumps(str(PERSIST_R))})
source({json.dumps(str(ANALYSIS_R))})
smartcyto_commands <- function() list("RunSeuratDEAnalysis")

de <- data.frame(
  gene = c("u1", "d1", "small_up", "eq_p", "eq_lfc", "na_p", "na_lfc", "zero_lfc", "inf_lfc", "nan_p", "b_up", "b_down", "b_ns"),
  group = c(rep("A", 10), rep("B", 3)),
  avg_log2FC = c(1.2, -1.5, 0.3, 2.0, 0.5, 1.8, NA_real_, 0.0, Inf, 1.2, 0.8, -0.9, 2.0),
  p_val = c(1e-5, 1e-4, 1e-3, 0.01, 1e-3, 1e-3, 1e-3, 1e-3, 1e-3, 1e-3, 1e-4, 2e-4, 0.2),
  p_val_adj = c(0.001, 0.002, 0.01, 0.05, 0.01, NA_real_, 0.01, 0.01, 0.01, NaN, 0.01, 0.02, 0.4),
  pct.1 = rep(0.5, 13),
  pct.2 = rep(0.1, 13),
  stringsAsFactors = FALSE
)
res_full <- smartcyto_summarise_de(de, "group", "/tmp/de.csv")

de_empty <- de[0, , drop = FALSE]
res_empty <- smartcyto_summarise_de(de_empty, "group", "/tmp/de_empty.csv")

cat(jsonlite::toJSON(list(full = res_full, empty = res_empty), auto_unbox = TRUE, null = "null", na = "null"))
"""
    proc = subprocess.run(["Rscript", "-e", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])

    full = payload["full"]
    # Existing fields preserved.
    for key in (
        "group_by", "groups", "n_rows", "top_genes", "top_stats",
        "de_head", "output_path", "gene_list_path", "commands",
    ):
        assert key in full, f"missing existing key {key}"
    assert full["n_rows"] == 13
    assert full["groups"] == ["A", "B"]

    # Group A:
    # fdr05 (p_val_adj < 0.05): u1(+), d1(-), small_up(+), eq_lfc(+), na_lfc(NA), zero_lfc(0), inf_lfc(Inf) => 7 sig, 4 up (u1,small_up,eq_lfc,inf_lfc? WAIT: Inf excluded as non-finite!), 1 down (d1)
    # Wait: let's assert exact finite semantics:
    #   inf_lfc has finite p_val_adj < 0.05, non-finite avg_log2FC => counted in n_sig_fdr05 (7), NOT up/down (3 up, 1 down), NOT in lfc05!
    #   fdr05_lfc05 (p_val_adj < 0.05 & finite |lfc| > 0.5): u1(+), d1(-) => 2 sig, 1 up, 1 down
    pg_a = full["per_group_counts"]["A"]
    assert pg_a == {
        "n_rows": 10,
        "n_sig_fdr05": 7,
        "n_up_fdr05": 3,
        "n_down_fdr05": 1,
        "n_sig_fdr05_lfc05": 2,
        "n_up_fdr05_lfc05": 1,
        "n_down_fdr05_lfc05": 1,
    }
    # Group B: b_up(+), b_down(-), b_ns(p=0.4)
    pg_b = full["per_group_counts"]["B"]
    assert pg_b == {
        "n_rows": 3,
        "n_sig_fdr05": 2,
        "n_up_fdr05": 1,
        "n_down_fdr05": 1,
        "n_sig_fdr05_lfc05": 2,
        "n_up_fdr05_lfc05": 1,
        "n_down_fdr05_lfc05": 1,
    }
    # Overall = A + B.
    assert full["n_sig_fdr05"] == 9
    assert full["n_up_fdr05"] == 4
    assert full["n_down_fdr05"] == 2
    assert full["n_sig_fdr05_lfc05"] == 4
    assert full["n_up_fdr05_lfc05"] == 2
    assert full["n_down_fdr05_lfc05"] == 2

    # 0-row table.
    empty = payload["empty"]
    assert empty["n_rows"] == 0
    assert empty["n_sig_fdr05"] == 0
    assert empty["n_up_fdr05"] == 0
    assert empty["n_down_fdr05"] == 0
    assert empty["n_sig_fdr05_lfc05"] == 0
    assert empty["n_up_fdr05_lfc05"] == 0
    assert empty["n_down_fdr05_lfc05"] == 0
    assert empty["per_group_counts"] == {}
    assert empty["de_head"] == []


@pytest.mark.asyncio
async def test_run_de_returns_threshold_counts(session_id):
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")
    await seed_toy_object(session_id)
    res = await seurat_prep.run_de(
        session_id=session_id,
        params=json.dumps({"group_by": "group", "ident_1": "A", "ident_2": "B"}),
    )
    assert res["status"] == "success", res
    content = res["content"]
    for key in (
        "n_sig_fdr05", "n_up_fdr05", "n_down_fdr05",
        "n_sig_fdr05_lfc05", "n_up_fdr05_lfc05", "n_down_fdr05_lfc05",
        "per_group_counts",
    ):
        assert key in content, f"missing {key} from run_de content"
    assert "A:B" in content["per_group_counts"]
    assert content["per_group_counts"]["A:B"]["n_rows"] == content["n_rows"]
    assert content["n_sig_fdr05_lfc05"] >= 10  # engineered g1..g5 up, g21..g25 down
    assert content["n_up_fdr05_lfc05"] >= 5
    assert content["n_down_fdr05_lfc05"] >= 5


# ---------------------------------------------------------------------------
# 3. Part 1B: standalone summarise_de CSV tool (pure Python, no R / no qs2)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_summarise_de_csv_counts_ordering_group_and_zero_hit(tmp_path, monkeypatch):
    async def fake_workdir(_sid):
        return tmp_path

    async def fail_r(*args, **kwargs):
        raise AssertionError("summarise_de must not invoke the R daemon")

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)
    monkeypatch.setattr(seurat_prep, "call_rfunction", fail_r)

    de_csv = tmp_path / "differential-output" / "de.csv"
    _write_csv(
        de_csv,
        ["gene", "Group", "avg_log2FC", "p_val_adj", "p_val", "pct.1", "pct.2"],
        [
            {"gene": "U2", "Group": "Exc", "avg_log2FC": "1.0", "p_val_adj": "0.001", "p_val": "1e-5", "pct.1": "0.8", "pct.2": "0.1"},
            {"gene": "U1", "Group": "Exc", "avg_log2FC": "2.5", "p_val_adj": "0.001", "p_val": "1e-5", "pct.1": "0.9", "pct.2": "0.1"},
            {"gene": "U3", "Group": "Exc", "avg_log2FC": "3.0", "p_val_adj": "0.02", "p_val": "1e-3", "pct.1": "0.7", "pct.2": "0.2"},
            {"gene": "D1", "Group": "Exc", "avg_log2FC": "-2.0", "p_val_adj": "0.005", "p_val": "1e-4", "pct.1": "0.1", "pct.2": "0.8"},
            {"gene": "D2", "Group": "Exc", "avg_log2FC": "-1.2", "p_val_adj": "0.005", "p_val": "1e-4", "pct.1": "0.2", "pct.2": "0.7"},
            {"gene": "SMALL", "Group": "Exc", "avg_log2FC": "0.2", "p_val_adj": "0.001", "p_val": "1e-5", "pct.1": "0.5", "pct.2": "0.4"},
            {"gene": "ZERO", "Group": "Exc", "avg_log2FC": "0.0", "p_val_adj": "0.001", "p_val": "1e-5", "pct.1": "0.5", "pct.2": "0.5"},
            {"gene": "EDGE_P", "Group": "Exc", "avg_log2FC": "2.0", "p_val_adj": "0.05", "p_val": "0.01", "pct.1": "0.5", "pct.2": "0.1"},
            {"gene": "EDGE_L", "Group": "Exc", "avg_log2FC": "0.5", "p_val_adj": "0.01", "p_val": "1e-3", "pct.1": "0.5", "pct.2": "0.1"},
            {"gene": "NA_P", "Group": "Exc", "avg_log2FC": "2.0", "p_val_adj": "NA", "p_val": "1e-3", "pct.1": "0.5", "pct.2": "0.1"},
            {"gene": "INF_L", "Group": "Exc", "avg_log2FC": "Inf", "p_val_adj": "0.001", "p_val": "1e-5", "pct.1": "0.5", "pct.2": "0.1"},
            {"gene": "AST_NS", "Group": "Ast", "avg_log2FC": "0.1", "p_val_adj": "0.9", "p_val": "0.5", "pct.1": "0.2", "pct.2": "0.2"},
        ],
    )

    res = await seurat_prep.summarise_de(session_id="s", de_file="./differential-output\\de.csv", top_n=2)
    assert res["status"] == "success", res
    assert res["object_modified"] is False
    c = res["content"]
    assert c["de_file"] == "differential-output/de.csv"
    assert c["padj"] == 0.05
    assert c["lfc"] == 0.5
    assert c["group"] == ""
    assert c["n_rows"] == 12
    assert c["n_sig"] == 5
    assert c["n_up"] == 3
    assert c["n_down"] == 2
    assert c["zero_hit"] is False
    assert [r["gene"] for r in c["top_up"]] == ["U1", "U2"]  # padj asc, avg_log2FC desc, capped at 2
    assert [r["gene"] for r in c["top_down"]] == ["D1", "D2"]  # padj asc, avg_log2FC asc
    assert c["per_group_counts"] == {
        "Ast": {"n_rows": 1, "n_sig": 0, "n_up": 0, "n_down": 0},
        "Exc": {"n_rows": 11, "n_sig": 5, "n_up": 3, "n_down": 2},
    }

    # lfc=0 counts all finite p_val_adj < 0.05 (including ZERO, SMALL, EDGE_L, INF_L).
    res_lfc0 = await seurat_prep.summarise_de(session_id="s", lfc=0.0, group="Exc")
    assert res_lfc0["status"] == "success"
    c0 = res_lfc0["content"]
    assert c0["n_rows"] == 11
    assert c0["n_sig"] == 9  # U1,U2,U3,D1,D2,SMALL,ZERO,EDGE_L,INF_L
    assert c0["n_up"] == 5  # U1,U2,U3,SMALL,EDGE_L
    assert c0["n_down"] == 2  # D1,D2
    assert list(c0["per_group_counts"]) == ["Exc"]

    # Zero-hit group filter.
    res_ast = await seurat_prep.summarise_de(session_id="s", group="Ast")
    assert res_ast["status"] == "success"
    ca = res_ast["content"]
    assert ca["n_rows"] == 1
    assert ca["n_sig"] == 0
    assert ca["zero_hit"] is True
    assert ca["top_up"] == []
    assert ca["top_down"] == []

    # CSV without group_col returns per_group_counts == {}, and errors when group filter is requested.
    no_grp = tmp_path / "differential-output" / "nogrp.csv"
    _write_csv(no_grp, ["gene", "avg_log2FC", "p_val_adj"], [{"gene": "G1", "avg_log2FC": "1.0", "p_val_adj": "0.01"}])
    res_ng = await seurat_prep.summarise_de(session_id="s", de_file="differential-output/nogrp.csv")
    assert res_ng["status"] == "success"
    assert res_ng["content"]["per_group_counts"] == {}
    res_ng_err = await seurat_prep.summarise_de(session_id="s", de_file="differential-output/nogrp.csv", group="Exc")
    assert res_ng_err["status"] == "error"
    assert "Group" in res_ng_err["content"]

    # Header-only 0-row CSV.
    empty_csv = tmp_path / "differential-output" / "empty.csv"
    _write_csv(empty_csv, ["gene", "Group", "avg_log2FC", "p_val_adj"], [])
    res_empty = await seurat_prep.summarise_de(session_id="s", de_file="differential-output/empty.csv")
    assert res_empty["status"] == "success"
    assert res_empty["content"]["n_rows"] == 0
    assert res_empty["content"]["n_sig"] == 0
    assert res_empty["content"]["zero_hit"] is True
    assert res_empty["content"]["per_group_counts"] == {}


@pytest.mark.asyncio
async def test_summarise_de_rejects_bad_paths_files_and_numbers(tmp_path, monkeypatch):
    wdir = tmp_path / "sess"
    wdir.mkdir()
    outside = tmp_path / "secret.csv"
    _write_csv(outside, ["gene", "avg_log2FC", "p_val_adj"], [{"gene": "X", "avg_log2FC": "1", "p_val_adj": "0.01"}])
    link = wdir / "escape.csv"
    link.symlink_to(outside)
    subdir = wdir / "differential-output"
    subdir.mkdir()
    bad_cols = subdir / "bad_cols.csv"
    _write_csv(bad_cols, ["gene", "logFC"], [{"gene": "X", "logFC": "1"}])
    bad_utf8 = subdir / "bad_utf8.csv"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x01")
    valid = subdir / "de.csv"
    _write_csv(valid, ["gene", "avg_log2FC", "p_val_adj"], [{"gene": "X", "avg_log2FC": "1", "p_val_adj": "0.01"}])

    async def fake_workdir(_sid):
        return wdir

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)

    assert (await seurat_prep.summarise_de())["status"] == "error"
    for bad_path in (
        "",
        "/etc/passwd",
        "C:\\temp\\de.csv",
        "../secret.csv",
        "differential-output/../../secret.csv",
        "escape.csv",
        "differential-output/missing.csv",
        "differential-output",
        "differential-output/bad_cols.csv",
        "differential-output/bad_utf8.csv",
    ):
        r = await seurat_prep.summarise_de(session_id="s", de_file=bad_path)
        assert r["status"] == "error", f"expected error for de_file={bad_path!r}, got {r}"

    for kwargs in (
        {"padj": 0.0},
        {"padj": 1.1},
        {"padj": math.nan},
        {"padj": math.inf},
        {"padj": True},
        {"padj": "0.05"},
        {"lfc": -0.1},
        {"lfc": math.nan},
        {"lfc": math.inf},
        {"lfc": True},
        {"lfc": "0.5"},
        {"top_n": 0},
        {"top_n": -3},
        {"top_n": True},
        {"top_n": 2.5},
        {"top_n": "10"},
    ):
        r = await seurat_prep.summarise_de(session_id="s", **kwargs)
        assert r["status"] == "error", f"expected error for {kwargs}, got {r}"


# ---------------------------------------------------------------------------
# 4. Part 2: compare_de_sets CSV tool (pure Python, no R / no qs2)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_compare_de_sets_overlap_concordance_zero_hit_and_csv(tmp_path, monkeypatch):
    async def fake_workdir(_sid):
        return tmp_path

    async def fail_r(*args, **kwargs):
        raise AssertionError("compare_de_sets must not invoke the R daemon")

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)
    monkeypatch.setattr(seurat_prep, "call_rfunction", fail_r)

    de_dir = tmp_path / "differential-output"
    _write_csv(
        de_dir / "a.csv",
        ["gene", "Group", "avg_log2FC", "p_val_adj"],
        [
            {"gene": "G_SAME1", "Group": "Exc", "avg_log2FC": "1.5", "p_val_adj": "0.001"},
            # Duplicate row with worse padj must lose to 0.001 above.
            {"gene": "G_SAME1", "Group": "Exc", "avg_log2FC": "-9.0", "p_val_adj": "0.04"},
            {"gene": "G_SAME2", "Group": "Exc", "avg_log2FC": "-1.2", "p_val_adj": "0.01"},
            {"gene": "G_OPP", "Group": "Exc", "avg_log2FC": "2.0", "p_val_adj": "0.002"},
            {"gene": "G_A1", "Group": "Exc", "avg_log2FC": "0.9", "p_val_adj": "0.03"},
            {"gene": "G_A2", "Group": "Exc", "avg_log2FC": "1.1", "p_val_adj": "0.004"},
            {"gene": "G_NS", "Group": "Exc", "avg_log2FC": "0.2", "p_val_adj": "0.001"},
            {"gene": "G_AST", "Group": "Ast", "avg_log2FC": "1.5", "p_val_adj": "0.001"},
        ],
    )
    _write_csv(
        de_dir / "b.csv",
        ["gene", "Group", "avg_log2FC", "p_val_adj"],
        [
            {"gene": "G_SAME1", "Group": "Exc", "avg_log2FC": "2.0", "p_val_adj": "0.002"},
            {"gene": "G_SAME2", "Group": "Exc", "avg_log2FC": "-0.8", "p_val_adj": "0.02"},
            {"gene": "G_OPP", "Group": "Exc", "avg_log2FC": "-1.5", "p_val_adj": "0.003"},
            {"gene": "G_B1", "Group": "Exc", "avg_log2FC": "1.3", "p_val_adj": "0.01"},
            {"gene": "G_EMPTY", "Group": "Empty", "avg_log2FC": "0.1", "p_val_adj": "0.8"},
        ],
    )
    _write_csv(
        de_dir / "disjoint.csv",
        ["gene", "avg_log2FC", "p_val_adj"],
        [{"gene": "G_X", "avg_log2FC": "1.5", "p_val_adj": "0.01"}],
    )
    _write_csv(
        de_dir / "opp.csv",
        ["gene", "avg_log2FC", "p_val_adj"],
        [{"gene": "G_X", "avg_log2FC": "-1.5", "p_val_adj": "0.01"}],
    )

    res = await seurat_prep.compare_de_sets(
        session_id="s",
        de_file_a="differential-output/a.csv",
        de_file_b="differential-output/b.csv",
        group_a="Exc",
        group_b="Exc",
        output_name="exc_compare",
        top_n=1,
    )
    assert res["status"] == "success", res
    assert res["object_modified"] is False
    c = res["content"]
    assert c["n_sig_a"] == 5
    assert c["n_sig_b"] == 4
    assert c["n_overlap"] == 3
    assert c["n_same_direction"] == 2
    assert c["n_opposite_direction"] == 1
    assert c["n_only_a"] == 2
    assert c["n_only_b"] == 1
    assert c["jaccard"] == pytest.approx(3 / 6)
    assert c["direction_concordance_pct"] == pytest.approx(66.7, abs=0.1)
    assert c["zero_hit"] is False
    assert c["zero_hit_reason"] == ""
    assert len(c["shared_same_genes"]) == 1
    assert c["shared_same_genes"] == ["G_SAME1"]
    assert c["shared_opposite_genes"] == ["G_OPP"]
    assert c["only_a_genes"] == ["G_A2"]  # lower padj than G_A1
    assert c["only_b_genes"] == ["G_B1"]
    assert c["output_path"] == "differential-output/exc_compare.csv"

    out_rows = _read_csv(tmp_path / c["output_path"])
    assert list(out_rows[0].keys()) == ["gene", "status", "log2FC_a", "padj_a", "log2FC_b", "padj_b"]
    by_gene = {r["gene"]: r for r in out_rows}
    assert set(by_gene) == {"G_SAME1", "G_SAME2", "G_OPP", "G_A1", "G_A2", "G_B1"}
    assert by_gene["G_SAME1"]["status"] == "shared_same"
    assert float(by_gene["G_SAME1"]["log2FC_a"]) == pytest.approx(1.5)
    assert by_gene["G_OPP"]["status"] == "shared_opposite"
    assert by_gene["G_A1"]["status"] == "only_a"
    assert by_gene["G_B1"]["status"] == "only_b"

    # Zero-hit cases never report false 0% concordance.
    zb = await seurat_prep.compare_de_sets(
        session_id="s",
        de_file_a="differential-output/a.csv",
        de_file_b="differential-output/b.csv",
        group_a="Exc",
        group_b="Empty",
    )
    assert zb["status"] == "success"
    assert zb["content"]["zero_hit"] is True
    assert zb["content"]["zero_hit_reason"] == "zero_b_hits"
    assert zb["content"]["direction_concordance_pct"] is None
    assert zb["content"]["jaccard"] == 0.0
    assert zb["content"]["output_path"] == ""

    za = await seurat_prep.compare_de_sets(
        session_id="s",
        de_file_a="differential-output/b.csv",
        de_file_b="differential-output/a.csv",
        group_a="Empty",
        group_b="Exc",
    )
    assert za["content"]["zero_hit"] is True
    assert za["content"]["zero_hit_reason"] == "zero_a_hits"
    assert za["content"]["direction_concordance_pct"] is None

    zboth = await seurat_prep.compare_de_sets(
        session_id="s",
        de_file_a="differential-output/b.csv",
        de_file_b="differential-output/b.csv",
        group_a="Empty",
        group_b="Empty",
    )
    assert zboth["content"]["zero_hit"] is True
    assert zboth["content"]["zero_hit_reason"] == "zero_both_hits"
    assert zboth["content"]["direction_concordance_pct"] is None
    assert zboth["content"]["jaccard"] is None

    # Disjoint non-empty sets: zero_hit False, concordance None (not 0%!).
    disj = await seurat_prep.compare_de_sets(
        session_id="s",
        de_file_a="differential-output/disjoint.csv",
        de_file_b="differential-output/a.csv",
        group_b="Exc",
    )
    assert disj["content"]["zero_hit"] is False
    assert disj["content"]["zero_hit_reason"] == ""
    assert disj["content"]["n_overlap"] == 0
    assert disj["content"]["jaccard"] == 0.0
    assert disj["content"]["direction_concordance_pct"] is None

    # Genuine 0% concordance when overlap > 0 and all opposite direction.
    all_opp = await seurat_prep.compare_de_sets(
        session_id="s",
        de_file_a="differential-output/disjoint.csv",
        de_file_b="differential-output/opp.csv",
    )
    assert all_opp["content"]["n_overlap"] == 1
    assert all_opp["content"]["direction_concordance_pct"] == 0.0


@pytest.mark.asyncio
async def test_compare_de_sets_rejects_traversal_and_bad_output_name(tmp_path, monkeypatch):
    wdir = tmp_path / "sess"
    de_dir = wdir / "differential-output"
    _write_csv(de_dir / "a.csv", ["gene", "avg_log2FC", "p_val_adj"], [{"gene": "G1", "avg_log2FC": "1", "p_val_adj": "0.01"}])

    async def fake_workdir(_sid):
        return wdir

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)

    assert (await seurat_prep.compare_de_sets(session_id="s", de_file_a="../x.csv", de_file_b="differential-output/a.csv"))["status"] == "error"
    assert (await seurat_prep.compare_de_sets(session_id="s", de_file_a="differential-output/a.csv", de_file_b="/abs.csv"))["status"] == "error"

    for bad_name in ("a/b", "a\\b", "..", ".", "a..b", "foo.csv", "a\x00b"):
        r = await seurat_prep.compare_de_sets(
            session_id="s",
            de_file_a="differential-output/a.csv",
            de_file_b="differential-output/a.csv",
            output_name=bad_name,
        )
        assert r["status"] == "error", f"expected error for output_name={bad_name!r}, got {r}"

    # Symlinked differential-output escaping session directory.
    wdir2 = tmp_path / "sess2"
    wdir2.mkdir()
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (wdir2 / "differential-output").symlink_to(outside_dir)
    _write_csv(wdir2 / "a.csv", ["gene", "avg_log2FC", "p_val_adj"], [{"gene": "G1", "avg_log2FC": "1", "p_val_adj": "0.01"}])

    async def fake_workdir2(_sid):
        return wdir2

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir2)
    r_sym = await seurat_prep.compare_de_sets(
        session_id="s",
        de_file_a="a.csv",
        de_file_b="a.csv",
        output_name="out",
    )
    assert r_sym["status"] == "error"
    assert not (outside_dir / "out.csv").exists()


# ---------------------------------------------------------------------------
# 5. Part 3: summarise_composition on real synthetic Seurat daemon object
# ---------------------------------------------------------------------------


_COMP_META_R = """
# 40 cells: c1..c20 group A (D1: 10, D2: 10), c21..c40 group B (D3: 10, D4: 10).
seurat_obj$Sample <- c(rep("D1", 10), rep("D2", 10), rep("D3", 10), rep("D4", 10))
seurat_obj$Group <- c(rep("A", 20), rep("B", 20))
seurat_obj$celltype <- c(
  rep("T", 6), rep("B", 4),      # D1: T 60%, B 40%
  rep("T", 8), rep("B", 2),      # D2: T 80%, B 20%
  rep("T", 2), rep("B", 5), rep("NK", 3),  # D3: T 20%, B 50%, NK 30%
  rep("T", 4), rep("B", 6)       # D4: T 40%, B 60%, NK 0%
)
"""


@pytest.mark.asyncio
async def test_summarise_composition_real_object_filter_csv_and_readonly(session_id):
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    # Missing qs2 errors cleanly.
    res_missing = await main.summarise_composition(session_id=session_id)
    assert res_missing["status"] == "error"
    assert "No seurat_object.qs2" in res_missing["content"]

    qs2_file = await seed_toy_object(session_id, extra_r=_COMP_META_R)
    before_mtime = qs2_file.stat().st_mtime_ns
    wdir = await workdir(session_id)

    res = await main.summarise_composition(
        session_id=session_id,
        celltype_col="celltype",
        group_col="Group",
        sample_col="Sample",
        write_csv=True,
    )
    assert res["status"] == "success", res
    assert res["object_modified"] is False
    c = res["content"]
    assert c["n_cells_unfiltered"] == 40
    assert c["n_cells_total"] == 40

    overall_map = {r["label"]: r for r in c["overall"]}
    assert [r["label"] for r in c["overall"]] == ["T", "B", "NK"]  # 20, 17, 3
    assert overall_map["T"]["n_cells"] == 20 and overall_map["T"]["pct"] == pytest.approx(50.0)
    assert overall_map["B"]["n_cells"] == 17 and overall_map["B"]["pct"] == pytest.approx(42.5)
    assert overall_map["NK"]["n_cells"] == 3 and overall_map["NK"]["pct"] == pytest.approx(7.5)

    assert c["group_totals"] == {"A": 20, "B": 20}
    bg = {r["group"]: r for r in c["by_group"]}
    assert bg["A"]["n_cells"] == 20
    assert bg["A"]["counts"] == {"B": 6, "NK": 0, "T": 14}
    assert bg["A"]["pct"] == {"B": 30.0, "NK": 0.0, "T": 70.0}
    assert bg["B"]["counts"] == {"B": 11, "NK": 3, "T": 6}
    assert bg["B"]["pct"] == {"B": 55.0, "NK": 15.0, "T": 30.0}

    bs = {r["sample"]: r for r in c["by_sample"]}
    assert bs["D1"]["group"] == "A"
    assert bs["D1"]["pct"]["T"] == pytest.approx(60.0)
    assert bs["D3"]["group"] == "B"
    assert bs["D3"]["pct"]["NK"] == pytest.approx(30.0)
    assert bs["D4"]["pct"]["NK"] == pytest.approx(0.0)

    # Descriptive per-group summary of per-sample fractions (no fabricated p-values).
    assert c["group_fraction_summary"]
    gfs = {(r["group"], r["celltype"]): r for r in c["group_fraction_summary"]}
    assert gfs[("A", "T")]["n_samples"] == 2
    assert gfs[("A", "T")]["mean_pct"] == pytest.approx(70.0)
    assert gfs[("A", "T")]["median_pct"] == pytest.approx(70.0)
    assert gfs[("A", "T")]["sd_pct"] == pytest.approx(math.sqrt(200.0), abs=0.01)
    assert gfs[("B", "NK")]["mean_pct"] == pytest.approx(15.0)
    assert "no hypothesis test" in (c["group_fraction_note"] or "").lower()

    assert set(c["output_paths"]) == {
        "composition-output/composition_overall.csv",
        "composition-output/composition_by_group.csv",
        "composition-output/composition_by_sample.csv",
    }
    for rel in c["output_paths"]:
        p = wdir / rel
        assert p.exists(), f"missing {rel}"
        assert len(_read_csv(p)) > 0

    # Filter uses exact string matching (no R eval).
    res_f = await main.summarise_composition(
        session_id=session_id,
        celltype_col="celltype",
        group_col="Group",
        filter_col="Sample",
        filter_values=json.dumps(["D1", "D3"]),
    )
    assert res_f["status"] == "success", res_f
    assert res_f["content"]["n_cells_unfiltered"] == 40
    assert res_f["content"]["n_cells_total"] == 20
    assert res_f["content"]["group_totals"] == {"A": 10, "B": 10}

    # Injection-looking filter string is treated literally (0 matches).
    res_inj = await main.summarise_composition(
        session_id=session_id,
        celltype_col="celltype",
        filter_col="Sample",
        filter_values=json.dumps(["'D1' | TRUE"]),
    )
    assert res_inj["status"] == "success"
    assert res_inj["content"]["n_cells_total"] == 0

    # Missing column error lists available columns.
    res_bad = await main.summarise_composition(session_id=session_id, celltype_col="no_such_col")
    assert res_bad["status"] == "error"
    assert "no_such_col" in res_bad["content"]
    assert "celltype" in res_bad["content"]

    # Bad filter arguments rejected before daemon call.
    assert (await main.summarise_composition(session_id=session_id, filter_col="Sample"))["status"] == "error"
    assert (await main.summarise_composition(session_id=session_id, filter_values='["D1"]'))["status"] == "error"
    assert (await main.summarise_composition(session_id=session_id, filter_col="Sample", filter_values="not-json"))["status"] == "error"
    assert (await main.summarise_composition(session_id=session_id, filter_col="Sample", filter_values="[]"))["status"] == "error"

    assert qs2_file.stat().st_mtime_ns == before_mtime


# ---------------------------------------------------------------------------
# 6. Part 4: check_marker_panel on real synthetic Seurat daemon object
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_check_marker_panel_matches_reference_and_joins_split_assay5(session_id):
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    # Missing qs2 errors cleanly.
    res_missing = await seurat_prep.check_marker_panel(
        session_id=session_id, genes=json.dumps(["g1"]),
    )
    assert res_missing["status"] == "error"
    assert "No seurat_object.qs2" in res_missing["content"]

    # Validation errors.
    for kwargs in (
        {"genes": "[]"},
        {"genes": "not-json"},
        {"genes": "[1, 2]"},
        {"genes": json.dumps([f"g{i}" for i in range(201)])},
        {"group_by": ""},
        {"assay": ""},
        {"layer": ""},
        {"min_expr": -0.1},
        {"min_expr": math.nan},
        {"min_expr": math.inf},
        {"min_expr": True},
        {"min_expr": "0.0"},
    ):
        r = await seurat_prep.check_marker_panel(session_id=session_id, **kwargs)
        assert r["status"] == "error", f"expected error for {kwargs}, got {r}"

    # Compute independent reference from TOY_OBJECT_R.
    ref_script = f"""
library(Seurat)
{TOY_OBJECT_R}
mat <- as.matrix(SeuratObject::LayerData(seurat_obj[['RNA']], layer = 'data'))
grp <- as.character(seurat_obj$group)
out <- list()
for (g in c('g1', 'g21')) {{
  for (cl in c('A', 'B')) {{
    v <- mat[g, grp == cl]
    pos <- v[v > 0.5]
    out[[paste0(g, '@', cl)]] <- list(
      n_cells = as.integer(length(v)),
      n_expressing = as.integer(length(pos)),
      pct_expressed = round(100 * length(pos) / length(v), 2),
      mean_expr = round(mean(v), 4),
      mean_expr_pos = if (length(pos) > 0) round(mean(pos), 4) else NA_real_
    )
  }}
}}
cat(jsonlite::toJSON(out, auto_unbox = TRUE, null = 'null', na = 'null'))
"""
    proc = subprocess.run(["Rscript", "-e", ref_script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    ref = json.loads(proc.stdout.strip().splitlines()[-1])

    qs2_file = await seed_toy_object(session_id)
    before_mtime = qs2_file.stat().st_mtime_ns

    res = await seurat_prep.check_marker_panel(
        session_id=session_id,
        genes=json.dumps(["g1", "MISSING_GENE", "g21", "g1"]),
        group_by="group",
        assay="RNA",
        layer="data",
        min_expr=0.5,
    )
    assert res["status"] == "success", res
    assert res["object_modified"] is False
    c = res["content"]
    assert c["genes_present"] == ["g1", "g21"]
    assert c["missing_genes"] == ["MISSING_GENE"]
    assert c["groups"] == ["A", "B"]
    assert c["n_cells_by_group"] == {"A": 20, "B": 20}
    by_key = {(r["gene"], r["group"]): r for r in c["stats"]}
    for g in ("g1", "g21"):
        for cl in ("A", "B"):
            exp = ref[f"{g}@{cl}"]
            got = by_key[(g, cl)]
            assert got["n_cells"] == exp["n_cells"]
            assert got["n_expressing"] == exp["n_expressing"]
            assert got["pct_expressed"] == pytest.approx(exp["pct_expressed"], abs=0.01)
            assert got["mean_expr"] == pytest.approx(exp["mean_expr"], abs=1e-4)
            if exp["mean_expr_pos"] is None:
                assert got["mean_expr_pos"] is None
            else:
                assert got["mean_expr_pos"] == pytest.approx(exp["mean_expr_pos"], abs=1e-4)

    # Single gene remains a list (not unboxed string).
    res_one = await seurat_prep.check_marker_panel(
        session_id=session_id, genes=json.dumps(["g1"]), group_by="group",
    )
    assert res_one["status"] == "success"
    assert res_one["content"]["genes_present"] == ["g1"]

    # All-missing genes returns clean empty stats.
    res_none = await seurat_prep.check_marker_panel(
        session_id=session_id, genes=json.dumps(["NOPE1", "NOPE2"]), group_by="group",
    )
    assert res_none["status"] == "success"
    assert res_none["content"]["genes_present"] == []
    assert res_none["content"]["missing_genes"] == ["NOPE1", "NOPE2"]
    assert res_none["content"]["stats"] == []

    # Missing layer / assay / group_by return clear errors.
    r_layer = await seurat_prep.check_marker_panel(
        session_id=session_id, genes=json.dumps(["g1"]), group_by="group", layer="no_such_layer",
    )
    assert r_layer["status"] == "error"
    assert "no_such_layer" in r_layer["content"]
    assert "data" in r_layer["content"]

    r_col = await seurat_prep.check_marker_panel(
        session_id=session_id, genes=json.dumps(["g1"]), group_by="no_such_col",
    )
    assert r_col["status"] == "error"
    assert "no_such_col" in r_col["content"]

    assert qs2_file.stat().st_mtime_ns == before_mtime


def test_check_marker_panel_assay5_split_layers_local_join_only():
    if not _has_r_seurat():
        pytest.skip("R/Seurat/biopipen.utils not installed")

    script = f"""
library(Seurat)
source({json.dumps(str(SUMMARY_R))})
{TOY_OBJECT_R}
seurat_obj$batch <- c(rep("s1", 20), rep("s2", 20))
seurat_obj[["RNA"]] <- split(seurat_obj[["RNA"]], f = seurat_obj$batch)
layers_before <- sort(SeuratObject::Layers(seurat_obj[["RNA"]]))
res <- smartcyto_check_marker_panel(
  seurat_obj,
  genes = c("g1", "g21", "MISSING"),
  group_by = "group",
  assay = "RNA",
  layer = "data",
  min_expr = 0.0
)
layers_after <- sort(SeuratObject::Layers(seurat_obj[["RNA"]]))
cat(jsonlite::toJSON(list(
  before = layers_before,
  after = layers_after,
  res = res
), auto_unbox = TRUE, null = "null", na = "null"))
"""
    proc = subprocess.run(["Rscript", "-e", script], capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert any(l.startswith("data.") for l in payload["before"])
    # Local join must NOT mutate the caller's object layers.
    assert payload["after"] == payload["before"]
    assert payload["res"]["genes_present"] == ["g1", "g21"]
    assert payload["res"]["missing_genes"] == ["MISSING"]
    assert len(payload["res"]["stats"]) == 4
