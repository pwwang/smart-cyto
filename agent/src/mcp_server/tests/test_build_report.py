"""Tests for ``build_report`` — assembly only, no R daemon.

The tool reads the session directory and writes one self-contained HTML file.
These tests seed that directory directly and assert the report carries the
provenance (the ``commands`` timeline), the artifacts it found, and that a
missing artifact is reported rather than failing the call.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import sqlite3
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

LITERATURE_SEARCH = {
    "schema_version": 1,
    "searched_at": "2026-10-23T00:00:00Z",
    "source": "Europe PMC",
    "queries": ["PBMC interferon T cells"],
    "evidence_scope": "External evidence only; not dataset validation.",
    "records": [
        {
            "title": "Interferon signalling in PBMC T cells",
            "authors": "Doe J; Roe R",
            "year": "2024",
            "journal": "Journal of Test Biology",
            "abstract_snippet": "T cells respond to interferon in vitro.",
            "doi": "10.1000/test.1",
            "pmid": "123456",
            "pmcid": "PMC1",
            "source_url": "https://doi.org/10.1000/test.1",
        },
        {
            "title": "<script>lit()</script>",
            "authors": "",
            "year": "",
            "journal": "",
            "abstract_snippet": "",
            "doi": "",
            "pmid": "",
            "pmcid": "",
            "source_url": "",
        },
    ],
    "errors": [{"query": "broken query", "error": "TimeoutError: timed out"}],
}

LITERATURE_SYNTHESIS = {
    "schema_version": 1,
    "synthesized_at": "2026-10-23T00:05:00Z",
    "queries": ["PBMC interferon T cells"],
    "sources": ["https://doi.org/10.1000/test.1"],
    "dataset_findings": ["T cell markers are present."],
    "analysis_proposals": [
        {
            "question": "Does interferon signalling differ between the groups?",
            "rationale": "The external source reports an association in PBMC T cells.",
            "agent": "differential_agent",
            "request": "Compare the groups with run_de.",
            "requires_user_confirmation": True,
        }
    ],
    "limitations": ["External evidence is associative, not causal."],
}


def seed_literature(root: Path) -> None:
    literature = root / "literature"
    literature.mkdir()
    (literature / "literature_search.json").write_text(json.dumps(LITERATURE_SEARCH))
    (literature / "literature_synthesis.json").write_text(
        json.dumps(LITERATURE_SYNTHESIS)
    )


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
    # Session-relative, not the server's disk path: the same URL must resolve
    # when the MCP runs on another host.
    assert content["report_url"] == (
        f"/resource/.smart-cyto/{session_id}/seurat_analysis-output/report.html"
    )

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
    # Figure embedded as a session-relative /resource URL, QC report linked.
    assert (
        f'<img src="/resource/.smart-cyto/{session_id}/seurat_analysis-output/umap.png"'
        in html
    )
    assert (
        f'href="/resource/.smart-cyto/{session_id}/seurat_analysis-output/qc_report.html"'
        in html
    )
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
    # A stage that never ran is not "missing" — its absence is not a defect.
    assert "stage_summaries:prep" not in result["content"]["missing"]
    # A stage that DID run but persisted no summary is genuinely missing.
    assert "stage_summaries:clustering" in result["content"]["missing"]
    assert "stage_summaries:qc" not in result["content"]["missing"]
    # Summary values are escaped, whatever wrote them.
    assert "<b>decontx</b>" not in html
    assert "&lt;b&gt;decontx&lt;/b&gt;" in html


@pytest.mark.asyncio
async def test_unrun_optional_analyses_are_not_reported_missing(session_id):
    """A complete report must not list work the session never started.

    Reported from a real session: the footer read "Missing artifacts:
    stage_summaries:contamination, stage_summaries:doublets,
    differential-output/de.csv, enrichment-output/*.csv" on a finished
    analysis that simply never ran those optional stages. On a
    presentation-ready report that reads as a broken run.
    """
    root = await workdir(session_id)
    seed_session(root)
    # This session ran QC, prep, clustering and annotation — nothing else.
    (root / "seurat_object.json").write_text(
        json.dumps(
            {
                **SIDECAR,
                "commands": [
                    "LoadSeuratSamples",
                    "PerformSeuratQC",
                    "NormalizeData.RNA",
                    "ScaleData.RNA",
                    "RunPCA.RNA",
                    "FindNeighbors.RNA.pca",
                    "FindClusters",
                    "RunUMAP.RNA.pca",
                    "RunSeuratClustering",
                    "RunSeuratCellTypeAnnotation",
                ],
            }
        )
    )
    seed_summaries(
        root,
        {
            "qc": {"n_cells": 100},
            "prep": {"n_cells": 90},
            "clustering": {"n_clusters": 8},
            "annotation": {"n_celltypes": 5},
        },
    )
    # The DE section's artifacts are removed: the analysis never ran.
    (root / "differential-output" / "de.csv").unlink()
    (root / "differential-output").rmdir()

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    missing = result["content"]["missing"]
    for artifact in (
        "stage_summaries:contamination",
        "stage_summaries:doublets",
        "differential-output/de.csv",
        "enrichment-output/*.csv",
    ):
        assert artifact not in missing, artifact

    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert "Missing artifacts" not in html


@pytest.mark.asyncio
async def test_a_started_analysis_still_reports_its_missing_output(session_id):
    """The other half of the rule: silence must not hide a real failure.

    The DE tool creates its output directory when it runs, so a directory
    with no CSV means the run failed — that must still be reported.
    """
    root = await workdir(session_id)
    seed_session(root)
    (root / "differential-output" / "de.csv").unlink()
    (root / "enrichment-output").mkdir()

    result = await main.build_report(session_id=session_id)

    missing = result["content"]["missing"]
    assert "differential-output/de.csv" in missing
    assert "enrichment-output/*.csv" in missing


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
async def test_report_separates_literature_evidence(session_id):
    root = await workdir(session_id)
    seed_session(root)
    seed_literature(root)

    result = await main.build_report(narrative=NARRATIVE, session_id=session_id)

    assert result["status"] == "success"
    sections = result["content"]["sections"]
    assert "literature" in sections
    assert "literature_synthesis" in sections
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert "External literature" in html
    assert "External evidence" in html
    assert "External evidence — not derived from this dataset." in html
    assert "PBMC interferon T cells" in html
    assert "Interferon signalling in PBMC T cells" in html
    assert 'href="https://doi.org/10.1000/test.1"' in html
    assert "Requires user confirmation" in html
    assert "Does interferon signalling differ between the groups?" in html
    assert "These analyses have not been run." in html
    assert "Dataset-derived results" in html
    # A source without a URL renders as text; a hostile title never as markup.
    assert "<script>lit()</script>" not in html
    assert "&lt;script&gt;lit()&lt;/script&gt;" in html


@pytest.mark.asyncio
async def test_no_literature_artifacts_no_literature_sections(session_id):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(narrative=NARRATIVE, session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert "External literature" not in html
    assert "External evidence" not in html
    assert "Requires user confirmation" not in html
    assert "Dataset-derived results" not in html


@pytest.mark.parametrize(
    "name, label",
    [
        ("de.csv", "latest run"),
        ("de.CT_vs_C.csv", "CT vs C"),
        ("de.responder_vs_control.csv", "responder vs control"),
        ("de.CD4.Tfh_vs_C.csv", "CD4.Tfh vs C"),
        ("de.CD8_GZMK@responder_vs_control.csv", "responder vs control (CD8_GZMK)"),
        (
            "de.Tregs@non-responder_vs_control.csv",
            "non-responder vs control (Tregs)",
        ),
        (
            "de.Tregs@CD4.Tfh_vs_C.csv",
            "CD4.Tfh vs C (Tregs)",
        ),
        ("de.exhausted.csv", "exhausted"),
    ],
)
def test_de_label_parses_prefix_and_identifiers(name, label):
    assert main._report_de_label(name) == label


@pytest.mark.asyncio
async def test_report_excludes_backup_de_files_and_puts_latest_last(session_id):
    root = await workdir(session_id)
    seed_session(root)
    de_dir = root / "differential-output"
    (de_dir / "de.CT_vs_C.csv").write_text(DE)
    (de_dir / "de.NC_vs_C.csv").write_text(DE)
    (de_dir / "backup_de.CT_vs_C.csv").write_text(DE)
    (de_dir / "backup_de.NC_vs_C.csv").write_text(DE)

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    _, rest = html.split("<h2>Differential expression</h2>", 1)
    section = rest.split("<h2>", 1)[0]
    assert "backup_de." not in section
    assert section.count("<table>") == 3
    # Contrasts sorted by name, the "latest run" copy last.
    assert section.index("differential-output/de.CT_vs_C.csv") < section.index(
        "differential-output/de.NC_vs_C.csv"
    )
    assert section.index("differential-output/de.NC_vs_C.csv") < section.index(
        "differential-output/de.csv"
    )


@pytest.mark.asyncio
async def test_report_labels_each_differential_contrast(session_id):
    root = await workdir(session_id)
    seed_session(root)
    de_dir = root / "differential-output"
    (de_dir / "de.CT_vs_C.csv").write_text(DE)
    (de_dir / "de.NC_vs_C.csv").write_text(DE)

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    _, rest = html.split("<h2>Differential expression</h2>", 1)
    section = rest.split("<h2>", 1)[0]
    for label in ("CT vs C", "NC vs C", "latest run"):
        assert label in section
    for name in ("de.CT_vs_C.csv", "de.NC_vs_C.csv", "de.csv"):
        assert name in section
    assert section.count("<table>") == 3


@pytest.mark.asyncio
async def test_report_single_differential_file_keeps_plain_heading(session_id):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    _, rest = html.split("<h2>Differential expression</h2>", 1)
    section = rest.split("<h2>", 1)[0]
    assert "<h3>" not in section
    assert "latest run" not in section
    assert section.count("<table>") == 1


@pytest.mark.asyncio
async def test_missing_artifacts_are_reported_not_fatal(session_id):
    root = await workdir(session_id)
    seed_session(root, full=False)
    # The DE tool creates this directory when it runs. Its presence with no
    # CSV is what makes the output genuinely missing (see the paired test
    # test_unrun_optional_analyses_are_not_reported_missing).
    (root / "differential-output").mkdir()

    result = await main.build_report(narrative="Only what ran.", session_id=session_id)

    assert result["status"] == "success"
    missing = result["content"]["missing"]
    assert any("cell_types.json" in name for name in missing)
    assert any("de.csv" in name for name in missing)
    assert (root / "seurat_analysis-output" / "report.html").exists()


# -- Figures ---------------------------------------------------------------

CALLS_SCHEMA = """
CREATE TABLE calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    function TEXT NOT NULL,
    args TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    started_at TEXT,
    finished_at TEXT,
    error TEXT,
    result TEXT
)
"""


def seed_figures(root: Path, names: list[str]) -> None:
    out = root / "seurat_analysis-output"
    out.mkdir(exist_ok=True)
    for name in names:
        (out / name).write_bytes(b"\x89PNG")


def seed_plot_calls(root: Path, calls: list[tuple[int, str, dict]]) -> None:
    """Create the daemon's calls DB with the given (id, function, args) rows."""
    conn = sqlite3.connect(root / "seurat_analysis.db")
    conn.execute(CALLS_SCHEMA)
    conn.executemany(
        "INSERT INTO calls (id, function, args, status, result)"
        " VALUES (?, ?, ?, 'done', ?)",
        [(call_id, fn, json.dumps(args), "plot:///x.png")
         for call_id, fn, args in calls],
    )
    conn.commit()
    conn.close()


def figure_names(html: str) -> list[str]:
    return re.findall(r'<img src="[^"]*/([^/"]+)"', html)


@pytest.mark.asyncio
async def test_figures_are_embedded_in_numeric_call_id_order(session_id):
    root = await workdir(session_id)
    seed_figures(root, ["2.png", "10.png", "119.png"])

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    # HEAD's ``sorted()`` orders strings: 10, 119, 2.
    assert figure_names(html) == ["2.png", "10.png", "119.png"]


@pytest.mark.asyncio
async def test_non_numeric_figure_name_sorts_after_numeric_ones(session_id):
    root = await workdir(session_id)
    seed_figures(root, ["2.png", "10.png", "qc_summary.png"])

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert figure_names(html) == ["2.png", "10.png", "qc_summary.png"]


@pytest.mark.asyncio
async def test_only_plot_calls_recorded_in_the_db_are_embedded(session_id):
    root = await workdir(session_id)
    seed_figures(root, ["2.png", "10.png", "119.png"])
    seed_plot_calls(root, [
        (10, "scplotter::CellDimPlot",
         {"reduction": "umap", "group_by": "celltype"}),
        (119, "scplotter::EnrichmentPlot", {"data": "r:read.csv('x.csv')"}),
    ])

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert figure_names(html) == ["10.png", "119.png"]
    assert "2.png" not in html
    assert "may include intermediate renders" not in html


@pytest.mark.asyncio
async def test_replot_keeps_only_the_latest_render(session_id):
    root = await workdir(session_id)
    seed_figures(root, ["10.png", "11.png", "12.png"])
    seed_plot_calls(root, [
        (10, "scplotter::EnrichmentPlot",
         {"data": "r:read.csv('x.csv')", "devpars": {"width": 9}}),
        (11, "scplotter::MarkersPlot", {"markers": "r:read.csv('de.csv')"}),
        (12, "scplotter::EnrichmentPlot",
         {"data": "r:read.csv('x.csv')", "devpars": {"width": 12}}),
    ])

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    # The same figure re-rendered at id 12 supersedes id 10.
    assert figure_names(html) == ["11.png", "12.png"]
    assert "10.png" not in html


@pytest.mark.asyncio
async def test_unreadable_db_falls_back_to_all_figures(session_id):
    root = await workdir(session_id)
    seed_figures(root, ["2.png", "10.png"])
    (root / "seurat_analysis.db").write_bytes(b"not a database")

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = (root / "seurat_analysis-output" / "report.html").read_text()
    assert figure_names(html) == ["2.png", "10.png"]
    assert "may include intermediate renders" in html


# -- Inline artifact directives in the narrative ---------------------------

def read_report(root: Path) -> str:
    return (root / "seurat_analysis-output" / "report.html").read_text()


def section_after(html: str, heading: str) -> str:
    """The HTML between ``<h2>{heading}</h2>`` and the next ``<h2>``."""
    _, rest = html.split(f"<h2>{heading}</h2>", 1)
    return rest.split("<h2>", 1)[0]


@pytest.mark.asyncio
async def test_inline_figure_renders_where_the_narrative_mentions_it(session_id):
    root = await workdir(session_id)
    seed_session(root)
    seed_figures(root, ["173.png"])

    narrative = (
        "Before the figure.\n\n"
        "![Fig 1a](figure:173.png)\n\n"
        "After the figure."
    )
    result = await main.build_report(narrative=narrative, session_id=session_id)

    assert result["status"] == "success"
    html = read_report(root)
    figure = re.search(
        r'<figure><img src="[^"]*173\.png"[^>]*>.*?</figure>', html, re.S
    )
    assert figure, "the inline figure was not rendered"
    block = figure.group(0)
    assert 'src="/resource/.smart-cyto/' in block
    assert "<figcaption>Fig 1a</figcaption>" in block
    # Positioned between the two paragraphs that surround it, not appended.
    assert html.index("Before the figure.") < figure.start()
    assert figure.end() < html.index("After the figure.")


@pytest.mark.asyncio
async def test_inline_de_table_is_not_repeated_in_the_trailing_section(session_id):
    root = await workdir(session_id)
    seed_session(root)
    (root / "differential-output" / "de.X@A_vs_B.csv").write_text(DE)

    narrative = "Intro.\n\n![DE](de:de.X@A_vs_B.csv)\n\nOutro."
    result = await main.build_report(narrative=narrative, session_id=session_id)

    assert result["status"] == "success"
    html = read_report(root)
    narrative_section = section_after(html, "Biological insights")
    assert "<table>" in narrative_section
    assert "differential-output/de.X@A_vs_B.csv" in narrative_section
    # The referenced contrast is not repeated in the trailing section.
    trailing = section_after(html, "Differential expression")
    assert "de.X@A_vs_B.csv" not in trailing
    assert "de.csv" in trailing


@pytest.mark.asyncio
async def test_inline_de_reference_leaves_other_de_files_listed(session_id):
    root = await workdir(session_id)
    seed_session(root)
    de_dir = root / "differential-output"
    (de_dir / "de.A_vs_B.csv").write_text(DE)
    (de_dir / "de.C_vs_D.csv").write_text(DE)

    narrative = "![DE](de:de.A_vs_B.csv)"
    result = await main.build_report(narrative=narrative, session_id=session_id)

    assert result["status"] == "success"
    trailing = section_after(read_report(root), "Differential expression")
    assert "de.A_vs_B.csv" not in trailing
    assert "de.C_vs_D.csv" in trailing
    assert "de.csv" in trailing


@pytest.mark.asyncio
async def test_inline_artifacts_can_empty_a_trailing_section(session_id):
    root = await workdir(session_id)
    seed_session(root, full=False)
    (root / "differential-output").mkdir()
    (root / "differential-output" / "de.only.csv").write_text(DE)

    result = await main.build_report(
        narrative="![DE](de:de.only.csv)", session_id=session_id
    )

    assert result["status"] == "success"
    html = read_report(root)
    assert "<h2>Differential expression</h2>" not in html
    assert "differential" not in result["content"]["sections"]
    # The referenced artifact was not misreported as missing.
    assert "differential-output/de.csv" not in result["content"]["missing"]


@pytest.mark.asyncio
async def test_unsafe_artifact_references_are_rejected_not_read(session_id):
    root = await workdir(session_id)
    seed_session(root)

    narrative = (
        "![x](figure:../seurat_object.qs2)\n\n"
        "![x](figure:/etc/passwd)\n\n"
        "![x](de:..%2F..%2Ffoo.csv)"
    )
    result = await main.build_report(narrative=narrative, session_id=session_id)

    assert result["status"] == "success"
    html = read_report(root)
    assert html.count('<p class="note">Missing artifact: ') == 3
    assert "root:x:" not in html
    assert 'alt="x"' not in html


@pytest.mark.asyncio
async def test_missing_inline_figure_yields_note_not_error(session_id):
    root = await workdir(session_id)
    seed_session(root)

    narrative = "Before.\n\n![x](figure:99999.png)\n\nAfter."
    result = await main.build_report(narrative=narrative, session_id=session_id)

    assert result["status"] == "success"
    html = read_report(root)
    assert '<p class="note">Missing artifact: figure:99999.png</p>' in html
    assert html.index("Before.") < html.index('Missing artifact: figure:99999.png')
    assert html.index('Missing artifact: figure:99999.png') < html.index("After.")


def test_report_markdown_without_resolver_is_unchanged():
    text = "Before.\n\n![x](figure:1.png)\n\nAfter."
    rendered = main._report_markdown(text)
    assert rendered == main._report_markdown(text, resolver=None)
    # With no resolver the directive is ordinary narrative text, escaped.
    assert "![x](figure:1.png)" in rendered


def test_mid_sentence_directive_is_dropped_without_splitting_the_paragraph():
    calls = []

    def resolver(scheme, name):
        calls.append((scheme, name))
        return "<figure></figure>"

    html = main._report_markdown(
        "As shown ![x](figure:1.png) above.", resolver=resolver
    )
    assert "<p>" in html and "As shown" in html and "above." in html
    assert "<br>" not in html
    assert "figure:1.png" not in html
    assert calls == []


@pytest.mark.asyncio
async def test_no_directives_lists_every_artifact_as_before(session_id):
    root = await workdir(session_id)
    seed_session(root)
    de_dir = root / "differential-output"
    (de_dir / "de.A_vs_B.csv").write_text(DE)
    (de_dir / "de.C_vs_D.csv").write_text(DE)
    enrichment_dir = root / "enrichment-output"
    enrichment_dir.mkdir()
    (enrichment_dir / "sig.csv").write_text("term,p\nx,1\n")

    result = await main.build_report(
        narrative="Plain narrative.", session_id=session_id
    )

    assert result["status"] == "success"
    html = read_report(root)
    trailing = section_after(html, "Differential expression")
    for name in ("de.A_vs_B.csv", "de.C_vs_D.csv", "de.csv"):
        assert name in trailing
    assert "sig.csv" in section_after(html, "Enrichment")
    assert "<h2>Figures</h2>" in html


def missing_artifact_notes(html: str) -> list[str]:
    return re.findall(r'<p class="note">Missing artifact: .*?</p>', html)


@pytest.mark.asyncio
async def test_missing_inline_reference_is_noted_once(session_id):
    """One failed reference is one note: the inline note, not also the footer."""
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative="Before.\n\n![x](figure:99999.png)\n\nAfter.",
        session_id=session_id,
    )

    assert result["status"] == "success"
    html = read_report(root)
    notes = [note for note in missing_artifact_notes(html) if "99999.png" in note]
    assert len(notes) == 1
    narrative = section_after(html, "Biological insights")
    assert "Unreadable artifacts" not in narrative
    assert "artifact reference not found: figure:99999.png" not in html


@pytest.mark.asyncio
async def test_two_missing_inline_references_yield_two_notes_not_four(session_id):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative=(
            "![a](figure:11111.png)\n\n![b](de:missing.csv)"
        ),
        session_id=session_id,
    )

    assert result["status"] == "success"
    html = read_report(root)
    notes = missing_artifact_notes(html)
    assert len(notes) == 2
    assert any("11111.png" in note for note in notes)
    assert any("de:missing.csv" in note for note in notes)
    assert "Unreadable artifacts" not in section_after(
        html, "Biological insights"
    )


@pytest.mark.asyncio
async def test_scheme_less_traversal_is_a_note_not_literal_markdown(session_id):
    """``![escape](../seurat_object.qs2)`` has no artifact scheme and used to
    fall through to the paragraph branch, leaking the raw directive."""
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative="Before.\n\n![escape](../seurat_object.qs2)\n\nAfter.",
        session_id=session_id,
    )

    assert result["status"] == "success"
    html = read_report(root)
    narrative = section_after(html, "Biological insights")
    assert missing_artifact_notes(narrative)
    assert "![" not in narrative
    # The object was never opened as an image.
    assert 'alt="escape"' not in html


@pytest.mark.asyncio
async def test_scheme_less_absolute_path_is_a_note_and_is_never_read(session_id):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative="Before.\n\n![absolute](/etc/passwd)\n\nAfter.",
        session_id=session_id,
    )

    assert result["status"] == "success"
    html = read_report(root)
    narrative = section_after(html, "Biological insights")
    assert missing_artifact_notes(narrative)
    assert "![" not in narrative
    assert "root:" not in html


@pytest.mark.asyncio
async def test_scheme_directive_traversal_is_a_note_and_is_never_read(session_id):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative="Before.\n\n![x](figure:../../etc/passwd)\n\nAfter.",
        session_id=session_id,
    )

    assert result["status"] == "success"
    html = read_report(root)
    narrative = section_after(html, "Biological insights")
    assert missing_artifact_notes(narrative)
    assert "![" not in narrative
    assert "root:" not in html


@pytest.mark.parametrize(
    "target",
    ["../seurat_object.qs2", "/etc/passwd", "a\\b.png", "~/secrets"],
)
@pytest.mark.asyncio
async def test_unsafe_scheme_less_targets_are_notes_not_literal(session_id, target):
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative=f"Before.\n\n![x]({target})\n\nAfter.", session_id=session_id
    )

    assert result["status"] == "success"
    narrative = section_after(read_report(root), "Biological insights")
    assert missing_artifact_notes(narrative)
    assert "![" not in narrative
    assert "root:" not in narrative


@pytest.mark.asyncio
async def test_plain_markdown_image_is_not_an_artifact_directive(session_id):
    """A scheme-less, safe filename is ordinary Markdown: escaped text, no note."""
    root = await workdir(session_id)
    seed_session(root)

    result = await main.build_report(
        narrative="Before.\n\n![alt](foo.png)\n\nAfter.", session_id=session_id
    )

    assert result["status"] == "success"
    narrative = section_after(read_report(root), "Biological insights")
    assert "<p>![alt](foo.png)</p>" in narrative
    assert not missing_artifact_notes(narrative)


# -- Oversized table cells --------------------------------------------------

def _tds(markup: str) -> list[re.Match]:
    return list(re.finditer(r"<td([^>]*)>(.*?)</td>", markup, re.S))


def _visible(markup: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", "", markup))


def _title(attrs: str) -> str | None:
    match = re.search(r'\btitle="([^"]*)"', attrs)
    return None if match is None else html_lib.unescape(match.group(1))


def test_oversized_cell_is_truncated_but_keeps_the_full_title():
    value = "RPS8;" * 89  # exactly 445 characters, like an enrichment Genes cell
    assert len(value) == 445

    table = main._report_table(["Genes"], [{"Genes": value}])
    (cell,) = _tds(table)

    text = _visible(cell.group(2))
    assert len(text) <= main._REPORT_CELL_MAX + 1
    assert text.endswith("…")
    assert _title(cell.group(1)) == value


def test_short_cell_is_unchanged_without_a_title():
    value = "RPS8;RPL21"  # 10 characters
    table = main._report_table(["Genes"], [{"Genes": value}])
    (cell,) = _tds(table)

    assert _visible(cell.group(2)) == value
    assert _title(cell.group(1)) is None


def test_cell_exactly_at_the_limit_is_not_truncated():
    value = "A" * main._REPORT_CELL_MAX
    table = main._report_table(["Genes"], [{"Genes": value}])
    (cell,) = _tds(table)

    assert _visible(cell.group(2)) == value
    assert _title(cell.group(1)) is None


def test_truncated_cell_stays_escaped():
    value = "<script>alert(1)</script>" + "A" * 200
    table = main._report_table(["Genes"], [{"Genes": value}])

    assert "<script>" not in table
    (cell,) = _tds(table)
    assert _title(cell.group(1)) == value
    assert "<script>" not in cell.group(1)


@pytest.mark.asyncio
async def test_inline_enrichment_table_bounds_its_longest_cell(session_id):
    root = await workdir(session_id)
    seed_session(root)
    enrichment = root / "enrichment-output"
    enrichment.mkdir()
    genes = "RPS8;" * 89
    (enrichment / "sig.csv").write_text(f"term,p,Genes\nGO:1,1e-5,{genes}\n")

    narrative = "Intro.\n\n![Enrichment](enrichment:sig.csv)\n\nOutro."
    result = await main.build_report(narrative=narrative, session_id=session_id)

    assert result["status"] == "success"
    inline = section_after(read_report(root), "Biological insights")
    assert "<table>" in inline
    texts = [_visible(cell.group(2)) for cell in _tds(inline)]
    assert max(map(len, texts)) <= main._REPORT_CELL_MAX + 1
    assert any(text.endswith("…") for text in texts)

