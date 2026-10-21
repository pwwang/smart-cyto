"""Tests for ``build_report`` — assembly only, no R daemon.

The tool reads the session directory and writes one self-contained HTML file.
These tests seed that directory directly and assert the report carries the
provenance (the ``commands`` timeline), the artifacts it found, and that a
missing artifact is reported rather than failing the call.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mcp_server import main, stage_summaries
from src.mcp_server.utils import session_dir, workdir

SIDECAR = {
    "stage": "modified",
    "saved_at": "2026-10-20T12:00:00Z",
    "n_cells": 1234,
    "n_features": 567,
    "has_clusters": True,
    "has_celltype": True,
    "n_celltypes": 2,
    "reductions": ["pca", "umap"],
    "commands": [
        "LoadSeuratSamples",
        "PerformSeuratQC",
        "RunSeuratClustering",
        "RunSeuratCellTypeAnnotation",
    ],
}

SAMPLES = "Sample\tRNAData\tFormat\ns1\t/data/s1\ttable10X\ns2\t/data/s2\ttable10X\n"

CELL_TYPES = {
    "tissue": "PBMC",
    "group_by": "seurat_clusters",
    "column": "celltype",
    "assignments": {"0": "T cells", "1": "Monocytes"},
}

MARKERS = (
    '"p_val","avg_log2FC","pct.1","pct.2","p_val_adj","cluster","gene"\n'
    '1e-10,2.5,0.9,0.1,1e-08,0,"CD3D"\n'
    '1e-09,2.0,0.8,0.2,1e-07,0,"CD3E"\n'
    '1e-08,1.5,0.7,0.3,1e-06,0,"MS4A1"\n'
    '1e-10,3.0,0.9,0.1,1e-09,1,"LST1"\n'
    '1e-09,2.2,0.8,0.2,1e-08,1,"S100A8"\n'
)

DE = (
    '"gene","p_val","avg_log2FC","p_val_adj","group"\n'
    '"CD3D",1e-12,2.8,1e-10,"T cells"\n'
    '"LST1",1e-11,2.4,1e-09,"Monocytes"\n'
)

NARRATIVE = "T cells dominate the sample.\n\n<script>alert(1)</script>"


def seed_session(root: Path, *, full: bool = True) -> None:
    """Write the artifacts a finished session would have."""
    (root / "seurat_object.json").write_text(json.dumps(SIDECAR))
    (root / "samples.tsv").write_text(SAMPLES)
    (root / "seurat_analysis-output").mkdir(exist_ok=True)
    (root / "seurat_analysis-output" / "umap.png").write_bytes(b"\x89PNG")
    (root / "seurat_analysis-output" / "qc_report.html").write_text("<html/>")
    if not full:
        return
    (root / "cell_types.json").write_text(json.dumps(CELL_TYPES))
    (root / "cluster_markers.csv").write_text(MARKERS)
    (root / "differential-output").mkdir(exist_ok=True)
    (root / "differential-output" / "de.csv").write_text(DE)


@pytest.mark.asyncio
async def test_report_holds_timeline_artifacts_and_narrative(session_id):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative=NARRATIVE, title="PBMC analysis", session_id=session_id
    )

    assert result["status"] == "success"
    content = result["content"]
    report = Path(content["report_path"])
    assert report == root / "seurat_analysis-output" / "report.html"
    assert report.exists()
    assert content["report_url"] == "/resource/" + str(report).lstrip("/")

    html = report.read_text()
    # Title, the commands timeline (authoritative provenance), and the
    # files each section came from.
    assert "PBMC analysis" in html
    for command in SIDECAR["commands"]:
        assert command in html
    assert "samples.tsv" in html
    assert "differential-output/de.csv" in html
    # Sample table, cell-type table, and the marker summary.
    assert "s1" in html
    assert "PBMC" in html
    assert "T cells" in html
    assert "CD3D" in html and "LST1" in html
    # Figure embedded as a /resource URL, QC report linked.
    assert "/resource/" + str(root / "seurat_analysis-output" / "umap.png").lstrip("/") in html
    assert "/resource/" + str(root / "seurat_analysis-output" / "qc_report.html").lstrip("/") in html
    # The narrative text is present, escaped — never raw markup.
    assert "T cells dominate the sample." in html
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


STAGE_SUMMARIES = {
    "qc": {"n_cells": 4142, "n_cells_failing": 137, "by_sample": {"s1": 77, "s2": 60}},
    "doublets": {"tool": "DoubletFinder", "n_removed": 219},
    "contamination": {"method": "<b>decontx</b>"},
}


def seed_summaries(root: Path, summaries: dict) -> Path:
    path = root / "seurat_analysis-output" / "stage_summaries.json"
    path.write_text(json.dumps(summaries))
    return path


@pytest.mark.asyncio
async def test_report_renders_stage_summaries(session_id):
    root = await workdir(session_id)
    seed_session(root)
    seed_summaries(root, STAGE_SUMMARIES)

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    assert "stage_summaries" in result["content"]["sections"]
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert "Stage summaries" in html
    # Scalar numbers and labels straight from the persisted summaries.
    for value in ("4142", "137", "219", "DoubletFinder", "decontx", "77"):
        assert value in html
    assert "stage_summaries.json" in html
    # A stage that never ran is named as missing, and the report still renders.
    assert "stage_summaries:prep" in result["content"]["missing"]
    assert "stage_summaries:qc" not in result["content"]["missing"]
    # Summary values are escaped, whatever wrote them.
    assert "<b>decontx</b>" not in html
    assert "&lt;b&gt;decontx&lt;/b&gt;" in html


@pytest.mark.asyncio
async def test_no_stage_summaries_no_section(session_id):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    assert "stage_summaries" not in result["content"]["sections"]
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert "Stage summaries" not in html


@pytest.mark.asyncio
async def test_stage_summary_record_and_read(session_id):
    root = await workdir(session_id)

    await stage_summaries.record(session_id, "qc", {"n_cells": 10})
    await stage_summaries.record(session_id, "doublets", {"n_removed": 2})

    assert stage_summaries.read(session_id) == {
        "qc": {"n_cells": 10},
        "doublets": {"n_removed": 2},
    }
    assert (root / "seurat_analysis-output" / "stage_summaries.json").exists()


def test_stage_summary_read_survives_corrupt_file(session_id):
    path = session_dir(session_id) / "seurat_analysis-output" / "stage_summaries.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")

    assert stage_summaries.read(session_id) == {}


@pytest.mark.asyncio
async def test_missing_artifacts_are_reported_not_fatal(session_id):
    root = await workdir(session_id)
    seed_session(root, full=False)

    result = await main.build_report(narrative="Only what ran.", session_id=session_id)

    assert result["status"] == "success"
    missing = result["content"]["missing"]
    assert any("cell_types.json" in name for name in missing)
    assert any("de.csv" in name for name in missing)
    assert (root / "seurat_analysis-output" / "report.html").exists()
