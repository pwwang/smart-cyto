"""Artifacts must be addressable by session, not by the server's disk path.

Two defects, both visible on a report served to a browser:

1. The report embedded ``/resource/<absolute filesystem path>`` in every
   ``<img src>``. That only resolves when the web app shares the MCP host's
   filesystem — true locally, false with a remote MCP, where every figure
   404s. The session-relative form resolves on both.

2. The Artifacts panel previewed a report with ``sandbox=""``, giving the
   frame an opaque origin. The images are same-origin ``/resource`` URLs, so
   every request was refused and the preview rendered blank boxes. The
   component test pins the sandbox value; this file pins the URL form.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.mcp_server import artifacts


def test_report_resource_urls_are_session_relative():
    """The rule: a report names its figures by session, never by disk path.

    A URL carrying ``/home/...`` or ``C:/...`` is a promise that the reader's
    host has that path, which is exactly what a remote MCP breaks.
    """
    from src.mcp_server import main

    wdir = Path("/srv/workdir/users/abc/.smart-cyto/sess-1")
    figure = wdir / "seurat_analysis-output" / "10.png"

    url = main._report_resource_url(figure, wdir, "sess-1")

    assert url == "/resource/.smart-cyto/sess-1/seurat_analysis-output/10.png"
    assert "/srv/" not in url
    assert "workdir" not in url


def test_the_session_relative_url_is_what_resource_file_serves(tmp_path, monkeypatch):
    """Round trip: the URL the report writes is the URL the server resolves."""
    from src.mcp_server import main

    root = tmp_path / "users" / "abc"
    session = root / ".smart-cyto" / "sess-1"
    out = session / "seurat_analysis-output"
    out.mkdir(parents=True)
    figure = out / "10.png"
    figure.write_bytes(b"\x89PNG\r\n\x1a\n")

    monkeypatch.setattr(artifacts.identity, "current_user", lambda: "abc")
    monkeypatch.setattr(artifacts.identity, "user_root", lambda uid: root)

    url = main._report_resource_url(figure, session, "sess-1")
    served = artifacts.resource_file(url[len("/resource/"):])

    assert served.resolve() == figure.resolve()


def test_a_session_relative_url_cannot_escape_its_session(tmp_path, monkeypatch):
    """Containment still holds on the new form."""
    root = tmp_path / "users" / "abc"
    session = root / ".smart-cyto" / "sess-1"
    session.mkdir(parents=True)
    secret = root / "secret.txt"
    secret.write_text("do not serve")

    monkeypatch.setattr(artifacts.identity, "current_user", lambda: "abc")
    monkeypatch.setattr(artifacts.identity, "user_root", lambda uid: root)

    with pytest.raises(artifacts.ArtifactError) as exc:
        artifacts.resource_file(".smart-cyto/sess-1/../../secret.txt")

    assert exc.value.status_code in (403, 404)


def test_an_absolute_path_url_still_works(tmp_path, monkeypatch):
    """The historical form must keep working for already-rendered reports."""
    root = tmp_path / "users" / "abc"
    session = root / ".smart-cyto" / "sess-1"
    out = session / "seurat_analysis-output"
    out.mkdir(parents=True)
    figure = out / "10.png"
    figure.write_bytes(b"\x89PNG\r\n\x1a\n")

    monkeypatch.setattr(artifacts.identity, "current_user", lambda: "abc")
    monkeypatch.setattr(artifacts.identity, "user_root", lambda uid: root)

    legacy = "/resource/" + str(figure).lstrip("/")
    assert artifacts.resource_file(legacy[len("/resource/"):]).resolve() == figure.resolve()
