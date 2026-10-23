"""Tests for the /artifacts/{session_id}/preview endpoint.

Pure filesystem work — no R, no daemon, no LLM. Two things are under test and
they are not the same thing:

1. **What each kind previews as** — the head text, the table's header/rows,
   pretty-printed JSON, the binary refusal, and the byte/line caps.
2. **What the endpoint refuses** — `path` arrives from the browser, so
   traversal has to die before any read happens.
"""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from src import session_server
from src.mcp_server import artifacts

MARKERS = "cluster,gene,avg\n0,CD3D,1.85\n1,IL7R,1.42\n"
LOG = "load ok\nqc ok\n"


@pytest.fixture(autouse=True)
def data_dir(monkeypatch, tmp_path):
    """Point the server's data dir at a temp tree, as conftest does for the tools."""
    monkeypatch.setattr(artifacts.utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def client():
    return TestClient(session_server.app)


@pytest.fixture
def session(data_dir):
    """A session directory shaped like the real ones under workdir/.smart-cyto/."""
    root = data_dir / ".smart-cyto" / "sess-1"
    (root / "seurat_analysis-output").mkdir(parents=True)
    (root / "samples.tsv").write_text("Sample\tRNAData\ns1\t/data/s1\n")
    (root / "cluster_markers.csv").write_text(MARKERS)
    (root / "cell_types.json").write_text('{"tissue":"PBMC","assignments":{"0":"T"}}')
    (root / "notes.md").write_text("# Notes\n\nSome **markdown**.\n")
    (root / "seurat_analysis.log").write_text(LOG)
    (root / "seurat_analysis-output" / "qc_report.html").write_text("<html/>")
    (root / "seurat_object.qs2").write_bytes(b"\x00\x01binary")
    (root / "seurat_analysis.db").write_bytes(b"SQLite format 3\x00")
    return root


def preview(client, rel_path: str, session_id: str = "sess-1") -> dict:
    res = client.get(f"/artifacts/{session_id}/preview", params={"path": rel_path})
    assert res.status_code == 200, res.text
    return res.json()


# -- per-kind mapping -------------------------------------------------------


def test_table_comes_back_as_a_header_and_rows(client, session):
    body = preview(client, "cluster_markers.csv")

    assert body["previewable"] is True
    assert body["kind"] == "table"
    assert body["columns"] == ["cluster", "gene", "avg"]
    assert body["rows"] == [["0", "CD3D", "1.85"], ["1", "IL7R", "1.42"]]
    assert body["truncated"] is False
    assert body["bytes_read"] == body["total_size"] == len(MARKERS)
    assert body["total_lines"] == 3  # header + two data rows


def test_tsv_uses_the_tab_delimiter(client, session):
    body = preview(client, "samples.tsv")

    assert body["columns"] == ["Sample", "RNAData"]
    assert body["rows"] == [["s1", "/data/s1"]]
    assert body["kind"] == "table"


def test_quoted_fields_and_embedded_delimiters_survive(client, session):
    # csv.reader, not a split on the raw text — a quoted comma stays one field.
    (session / "quoted.csv").write_text('gene,note\nCD3D,"T cell, naive"\n')
    body = preview(client, "quoted.csv")

    assert body["rows"] == [["CD3D", "T cell, naive"]]


def test_json_is_pretty_printed_when_it_parses(client, session):
    body = preview(client, "cell_types.json")

    assert body["kind"] == "data"
    assert json.loads(body["text"]) == {
        "tissue": "PBMC",
        "assignments": {"0": "T"},
    }
    assert body["text"].startswith('{\n  "tissue"')  # indented, not the raw line


def test_markdown_is_served_as_raw_text_for_the_client_to_render(client, session):
    body = preview(client, "notes.md")

    assert body["kind"] == "markdown"
    assert body["text"] == "# Notes\n\nSome **markdown**.\n"


def test_log_is_plain_text(client, session):
    body = preview(client, "seurat_analysis.log")

    assert body["kind"] == "log"
    assert body["text"] == LOG
    assert body["lines_shown"] == 2
    assert body["total_lines"] == 2
    assert body["truncated"] is False


def test_report_comes_back_as_its_html_source(client, session):
    body = preview(client, "seurat_analysis-output/qc_report.html")

    assert body["kind"] == "report"
    # The client sandboxes this into an iframe; the endpoint never renders it.
    assert body["text"] == "<html/>"
    assert body["mime"] == "text/html"


def test_object_and_internal_are_not_previewable_and_are_never_read(client, session):
    for rel_path in ("seurat_object.qs2", "seurat_analysis.db"):
        body = preview(client, rel_path)
        assert body["previewable"] is False, rel_path
        assert body["reason"] == "unsupported", rel_path
        # The rule is "do not read the 382 MB qs2" — bytes_read proves it.
        assert body["bytes_read"] == 0, rel_path
        assert body["total_size"] > 0, rel_path


# -- binary detection -------------------------------------------------------


def test_a_nul_byte_in_a_text_kind_is_reported_as_binary(client, session):
    # A `.log` is a kind the endpoint does read, so the NUL check is what
    # stops it — not the kind gate above.
    (session / "mojibake.log").write_bytes(b"load ok\x00\x01\x02more")

    body = preview(client, "mojibake.log")

    assert body["previewable"] is False
    assert body["reason"] == "binary"
    assert "text" not in body
    assert body["bytes_read"] == 14  # the head was read to find out


def test_undecodable_bytes_are_binary_even_without_a_nul(client, session):
    (session / "latin.log").write_bytes(b"caf\xe9 na\xefve")

    body = preview(client, "latin.log")

    assert body["previewable"] is False
    assert body["reason"] == "binary"


def test_binary_reports_the_real_size(client, session):
    body = preview(client, "seurat_object.qs2")
    assert body["size"] == body["total_size"] == len(b"\x00\x01binary")


# -- truncation -------------------------------------------------------------


def test_byte_cap_truncates_a_big_file_and_says_so(client, session):
    big = "x" * (session_server.PREVIEW_MAX_BYTES * 3)
    (session / "big.log").write_text(big)

    body = preview(client, "big.log")

    assert body["truncated"] is True
    assert body["bytes_read"] == session_server.PREVIEW_MAX_BYTES
    assert body["total_size"] == len(big)
    assert len(body["text"]) == session_server.PREVIEW_MAX_BYTES
    # Never counted — counting needs the end of the file.
    assert "total_lines" not in body


def test_byte_cap_drops_the_half_row_it_cut(client, session):
    # A CSV whose head ends mid-row: the partial row must not surface as data.
    row = "0,CD3D,1.85\n"
    (session / "long.csv").write_text("cluster,gene,avg\n" + row * 20000)

    body = preview(client, "long.csv")

    assert body["truncated"] is True
    assert body["columns"] == ["cluster", "gene", "avg"]
    assert body["rows"], "the rows that did parse are still shown"
    assert all(len(r) == 3 for r in body["rows"]), "no half row leaks through"
    assert "total_lines" not in body


def test_line_cap_truncates_a_table_that_fits_in_the_byte_budget(client, session):
    # Small enough to read whole, long enough to hit the row cap — so this is
    # truncation by *lines*, with total_lines counted because it was readable.
    lines = 200
    (session / "wide.csv").write_text(
        "cluster,gene\n" + "".join(f"{i},G{i}\n" for i in range(lines))
    )

    body = preview(client, "wide.csv")

    assert body["truncated"] is True
    assert len(body["rows"]) == session_server.PREVIEW_MAX_ROWS
    assert body["lines_shown"] == session_server.PREVIEW_MAX_ROWS + 1
    assert body["total_lines"] == lines + 1
    assert body["bytes_read"] == body["total_size"]  # read whole, capped by rows


def test_a_truncated_json_head_stays_raw_instead_of_failing(client, session):
    # A big JSON array cut by the byte cap does not parse — the raw head is
    # the honest answer, never an error.
    (session / "huge.json").write_text("[" + ",".join('"x"' for _ in range(20000)))

    body = preview(client, "huge.json")

    assert body["truncated"] is True
    assert body["text"].startswith("[\"x\",\"x\"")
    assert body["lines_shown"] == 1


def test_a_small_file_is_not_truncated(client, session):
    body = preview(client, "notes.md")
    assert body["truncated"] is False
    assert body["bytes_read"] == body["total_size"]


# -- missing file -----------------------------------------------------------


def test_a_missing_file_is_a_404(client, session):
    res = client.get("/artifacts/sess-1/preview", params={"path": "nope.csv"})
    assert res.status_code == 404
    assert res.json()["detail"] == "Artifact not found"


def test_a_directory_is_not_a_preview(client, session):
    res = client.get(
        "/artifacts/sess-1/preview", params={"path": "seurat_analysis-output"}
    )
    assert res.status_code == 404


def test_an_unknown_session_has_nothing_to_preview(client, session):
    # The session directory does not exist, so the file cannot either.
    res = client.get("/artifacts/nope/preview", params={"path": "samples.tsv"})
    assert res.status_code == 404


# -- path traversal ---------------------------------------------------------


@pytest.mark.parametrize(
    "hostile",
    [
        "../../../etc/passwd",
        "..",
        "seurat_analysis-output/../../../../etc/passwd",
        "/etc/passwd",
        "",
    ],
)
def test_traversal_is_refused_before_any_read(client, session, hostile):
    res = client.get("/artifacts/sess-1/preview", params={"path": hostile})
    assert res.status_code == 400, f"{hostile} was not refused"
    assert res.json()["detail"] == "Invalid path"


def test_traversal_encoded_in_the_query_string_is_still_refused(client, session):
    # The browser encodes it; the server must not decode-and-trust.
    res = client.get("/artifacts/sess-1/preview?path=..%2F..%2F..%2Fetc%2Fpasswd")
    assert res.status_code == 400


def test_a_symlink_out_of_the_session_is_refused(client, session, tmp_path):
    secret = tmp_path / "outside.txt"
    secret.write_text("do not serve me")
    os.symlink(secret, session / "escape.txt")

    res = client.get("/artifacts/sess-1/preview", params={"path": "escape.txt"})

    # The containment check runs on the *resolved* path, so the link's target
    # is out of the session and the request dies before the open().
    assert res.status_code == 400


def test_a_symlink_inside_the_session_is_fine(client, session):
    os.symlink(session / "notes.md", session / "alias.md")

    body = preview(client, "alias.md")

    assert body["text"].startswith("# Notes")


def test_the_validator_refuses_without_touching_the_filesystem(session):
    """`_preview_path` is the guard; assert it directly, not only via HTTP."""
    for hostile in ("", "..", "/etc/passwd", "a/../../b"):
        with pytest.raises(artifacts.ArtifactError) as exc:
            session_server._preview_path("sess-1", hostile)
        assert exc.value.status_code == 400


def test_the_validator_resolves_a_real_path_inside_the_session(session):
    resolved = session_server._preview_path("sess-1", "seurat_analysis-output/qc_report.html")
    assert resolved == (session / "seurat_analysis-output" / "qc_report.html").resolve()
    assert resolved.is_relative_to(session.resolve())


def test_the_handler_keeps_filesystem_work_off_the_event_loop(
    client, session, monkeypatch
):
    """Regression: a symlinked path 500s if the handler touches the disk itself.

    `langgraph dev` wraps the app in blockbuster, which raises `BlockingError`
    on a blocking call made from the event loop. `Path.resolve()` is one the
    moment a path component is a symlink — so validating a symlink *outside*
    the session must not run on the loop either. `TestClient` does not install
    that middleware, so this asserts the thread hop instead of the symptom.
    """
    calls: list[str] = []
    real_to_thread = session_server.asyncio.to_thread

    async def spy(func, *args, **kwargs):
        calls.append(getattr(func, "__name__", repr(func)))
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(session_server.asyncio, "to_thread", spy)
    res = client.get("/artifacts/sess-1/preview", params={"path": "samples.tsv"})

    assert res.status_code == 200
    assert calls == ["read_preview"]
