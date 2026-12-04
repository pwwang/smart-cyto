"""The report narrative is Markdown, and every level of it must render.

Reported from a real report: ``### Dataset-derived results`` appeared on the
page as literal text, followed by a stray ``<br>``. The renderer matched ``# ``
and ``## `` only, so an ``h3`` heading fell through to the paragraph branch —
which also meant the line after it was joined to it.

The rules these tests pin:

- Every heading level renders, at a depth that keeps the report's own ``h2``
  sections above the narrative.
- Inline ``code`` and ``**bold**`` render, because the agents write
  backticked filenames and bold lead-ins.
- Escaping happens first, so a narrative can never inject markup.
"""

from __future__ import annotations

import pytest

from src.mcp_server import main


def render(text: str) -> str:
    return main._report_markdown(text)


def test_every_heading_level_renders():
    """The reported defect: ``###`` was dumped into a paragraph."""
    for hashes in ("#", "##", "###", "####", "#####", "######"):
        html = render(f"{hashes} Dataset-derived results")
        assert "Dataset-derived results" in html
        assert hashes not in html, f"{hashes} was left literal"
        assert "<p>" not in html, f"{hashes} became a paragraph"
        level = min(len(hashes) + 2, 6)
        assert f"<h{level}>" in html


def test_a_heading_is_not_joined_to_the_next_line():
    """The stray ``<br>`` beside the literal ``###``: two blocks, not one."""
    html = render("### Dataset-derived results\nThe sidecar reports 41,325 cells.")
    assert "<h5>Dataset-derived results</h5>" in html
    assert "<br>" not in html


def test_inline_code_and_bold_render():
    html = render("The `seurat_object.json` sidecar is **not** ground truth.")
    assert "<code>seurat_object.json</code>" in html
    assert "<strong>not</strong>" in html
    assert "`" not in html
    assert "**" not in html


def test_a_bullet_list_renders_with_inline_formatting():
    html = render("- `cell_types.json` holds **20** labels\n- `samples.tsv` lists 12")
    assert html.count("<li>") == 2
    assert "<code>cell_types.json</code>" in html
    assert "<strong>20</strong>" in html


def test_markup_in_the_narrative_is_escaped_not_executed():
    """Escaping must happen before the inline patterns run."""
    html = render("# <script>alert(1)</script>\nBody with `code` and **bold**")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    # The tag the renderer adds is still real markup.
    assert "<code>code</code>" in html
    assert "<strong>bold</strong>" in html


def test_a_heading_mid_block_still_heads_its_section():
    """A heading line need not sit alone. The reported case: ``###`` then text.

    Before the fix the whole block became one paragraph, so the heading read as
    literal text beside a stray ``<br>``.
    """
    html = render("### Dataset-derived results\nThe sidecar reports 41,325 cells.")
    assert "<h5>Dataset-derived results</h5>" in html
    assert "###" not in html
    assert "<p>The sidecar reports 41,325 cells.</p>" in html


def test_plain_prose_survives_unchanged():
    html = render("T cells dominate the sample.")
    assert html == "<p>T cells dominate the sample.</p>"
