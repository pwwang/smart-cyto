"""Unit tests for per-contrast DE output naming (no R daemon).

A contrast must keep its own table: ``de.csv`` is the marker-mode file and,
after a contrast, a copy of the latest contrast so existing consumers keep
working.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.mcp_server import seurat_prep
from src.mcp_server.seurat_prep import _de_output_path


def test_marker_mode_keeps_the_shared_de_csv(tmp_path):
    assert _de_output_path(tmp_path, {"group_by": "group"}) == (
        tmp_path / "differential-output" / "de.csv"
    )


def test_contrast_names_both_identifiers(tmp_path):
    assert _de_output_path(
        tmp_path, {"group_by": "group", "ident_1": "C", "ident_2": "NC"}
    ) == tmp_path / "differential-output" / "de.C_vs_NC.csv"


def test_contrast_with_one_identifier_names_it(tmp_path):
    assert _de_output_path(
        tmp_path, {"group_by": "group", "ident_1": "C"}
    ) == tmp_path / "differential-output" / "de.C.csv"


def test_identifiers_are_sanitized_and_stay_in_the_output_directory(tmp_path):
    path = _de_output_path(
        tmp_path, {"ident_1": "C / NC?", "ident_2": "../x y"}
    )
    assert path.parent == tmp_path / "differential-output"
    assert "/" not in path.name and "\\" not in path.name
    assert path.name == "de.C_NC_vs_.._x_y.csv"


def test_prefix_names_a_marker_run(tmp_path):
    assert _de_output_path(
        tmp_path, {"group_by": "celltype"}, "exhausted"
    ) == tmp_path / "differential-output" / "de.exhausted.csv"


def test_prefix_names_a_contrast_run(tmp_path):
    assert _de_output_path(
        tmp_path,
        {"group_by": "group", "ident_1": "C", "ident_2": "NC"},
        "exhausted",
    ) == tmp_path / "differential-output" / "de.exhausted.C_vs_NC.csv"


def test_prefix_is_sanitized_like_the_identifiers(tmp_path):
    path = _de_output_path(
        tmp_path, {"ident_1": "C", "ident_2": "NC"}, "cell type?!"
    )
    assert path.parent == tmp_path / "differential-output"
    assert path.name == "de.cell_type.C_vs_NC.csv"


def test_prefix_dots_are_sanitized(tmp_path):
    assert _de_output_path(
        tmp_path, {"ident_1": "C", "ident_2": "NC"}, "CD8.GZMK"
    ) == tmp_path / "differential-output" / "de.CD8_GZMK.C_vs_NC.csv"


@pytest.mark.asyncio
async def test_a_path_prefix_is_rejected_without_touching_the_session(tmp_path):
    # Validation runs before the session workdir is consulted, so no object
    # and no daemon are needed.
    for prefix in ("a/b", "..", "a\\b", "."):
        result = await seurat_prep.run_de(
            session_id="s",
            params=json.dumps({"group_by": "group"}),
            prefix=prefix,
        )
        assert result["status"] == "error", prefix
        assert "prefix" in result["content"]


@pytest.mark.asyncio
async def test_contrast_returns_its_file_and_refreshes_de_csv(tmp_path, monkeypatch):
    (tmp_path / "seurat_object.qs2").write_bytes(b"")
    per_contrast = tmp_path / "differential-output" / "de.C_vs_NC.csv"

    async def fake_workdir(_session_id):
        return tmp_path

    async def fake_call(rfunction, args, **kwargs):
        if rfunction == ".setup":
            per_contrast.parent.mkdir(parents=True, exist_ok=True)
            per_contrast.write_text("gene,p_val\nx,0.1\n")
            return None
        return {
            # The R summary still names the old shared path; the tool must
            # report the per-contrast file instead.
            "output_path": str(tmp_path / "differential-output" / "de.csv"),
            "groups": ["C:NC"],
            "n_rows": 1,
            "top_genes": {},
            "commands": [],
        }

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)
    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call)

    result = await seurat_prep.run_de(
        session_id="s",
        params=json.dumps(
            {"group_by": "group", "ident_1": "C", "ident_2": "NC"}
        ),
    )

    assert result["status"] == "success", result
    assert Path(result["content"]["output_path"]) == per_contrast
    latest = tmp_path / "differential-output" / "de.csv"
    assert latest.read_text() == per_contrast.read_text()


@pytest.mark.asyncio
async def test_geneset_still_writes_the_enrichment_input(tmp_path, monkeypatch):
    (tmp_path / "seurat_object.qs2").write_bytes(b"")
    seen = []

    async def fake_workdir(_session_id):
        return tmp_path

    async def fake_call(rfunction, args, **kwargs):
        seen.append(args.get("code", ""))
        geneset_csv = tmp_path / "enrichment-input" / "A.csv"
        if rfunction == ".setup":
            return None
        return {
            "output_path": str(geneset_csv),
            "gene_list_path": str(geneset_csv),
            "groups": ["A"],
            "n_rows": 1,
            "commands": [],
        }

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)
    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call)

    result = await seurat_prep.run_de(
        session_id="s", params=json.dumps({"group_by": "group"}), geneset="A"
    )

    assert result["status"] == "success", result
    geneset_csv = tmp_path / "enrichment-input" / "A.csv"
    assert f"out_csv = {json.dumps(str(geneset_csv))}" in seen[0]
    # The geneset branch must not refresh differential-output/de.csv.
    assert not (tmp_path / "differential-output" / "de.csv").exists()
