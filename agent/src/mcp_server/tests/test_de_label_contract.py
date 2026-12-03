"""``run_de``'s filenames and the report's labels must agree.

The two halves live apart — ``_de_output_path`` in ``seurat_prep`` names the
file, ``_report_de_label`` in ``main`` heads the table that file becomes. They
drifted: the label pattern was written before per-celltype ``prefix`` existed,
so a prefixed name was labelled wrong (``CD8_GZMK.responder vs control``). The
report then heads every within-celltype table with a celltype nobody chose.

These tests assert the *contract* between them rather than either spelling, so
changing the naming scheme without updating the label is a failure here.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from src.mcp_server.main import _report_de_label
from src.mcp_server.seurat_prep import _de_output_path


def label_for(wdir: Path, r_args: dict, prefix: str = "") -> str:
    """The label the report would print for this run's file."""
    return _report_de_label(_de_output_path(wdir, r_args, prefix).name)


def test_marker_mode_is_labelled_latest_run(tmp_path):
    assert label_for(tmp_path, {"group_by": "celltype"}) == "latest run"


def test_a_plain_contrast_names_both_sides(tmp_path):
    label = label_for(
        tmp_path, {"group_by": "group", "ident_1": "CT", "ident_2": "C"}
    )
    assert label == "CT vs C"


@pytest.mark.parametrize(
    "prefix, celltype",
    [
        ("CD8_GZMK", "CD8_GZMK"),
        ("Tregs", "Tregs"),
        ("CD8+GZMK", "CD8_GZMK"),  # ['+' is sanitized out of the filename
        ("NK_KIR2DL4", "NK_KIR2DL4"),
    ],
)
def test_a_prefixed_contrast_keeps_both_sides_and_names_the_celltype(
    tmp_path, prefix, celltype
):
    """The regression: the prefix used to be swallowed into ident_1."""
    label = label_for(
        tmp_path,
        {"group_by": "group", "ident_1": "responder", "ident_2": "control"},
        prefix,
    )
    # Both contrast sides stay intact and the celltype is visible.
    assert "responder" in label and "control" in label
    assert f"({celltype})" in label
    assert label.startswith("responder vs control")


def test_a_prefixed_marker_run_is_labelled_by_its_prefix(tmp_path):
    # de.<prefix>.csv is one celltype's markers, not the shared latest copy.
    label = label_for(tmp_path, {"group_by": "celltype"}, "exhausted")
    assert label == "exhausted"


def test_a_dotted_identifier_keeps_its_dot_without_a_prefix(tmp_path):
    label = label_for(
        tmp_path, {"group_by": "group", "ident_1": "CD4.Tfh", "ident_2": "C"}
    )
    assert label == "CD4.Tfh vs C"


def test_a_dotted_identifier_keeps_its_dot_with_a_prefix(tmp_path):
    label = label_for(
        tmp_path,
        {"group_by": "group", "ident_1": "CD4.Tfh", "ident_2": "C"},
        "Tregs",
    )
    assert label == "CD4.Tfh vs C (Tregs)"


def test_the_latest_copy_is_still_labelled_latest_run(tmp_path):
    assert label_for(tmp_path, {"group_by": "celltype"}) == "latest run"


def test_the_prefix_never_becomes_part_of_the_first_identifier(tmp_path):
    """Guards the exact failure: 'CD8_GZMK.responder vs control'."""
    label = label_for(
        tmp_path,
        {"group_by": "group", "ident_1": "responder", "ident_2": "control"},
        "CD8_GZMK",
    )
    assert not label.startswith("CD8_GZMK")
    assert "responder vs control" in label
