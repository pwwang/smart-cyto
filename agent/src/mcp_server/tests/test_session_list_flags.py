"""Tests for the ``has_files`` flag on the ``/sessions`` listing.

The flag is what lets the UI tell a session that never ran anything apart
from a real one whose transcript it cannot load. Pure filesystem work — no R,
no daemon, no live server: the SQLite rows are stubbed so only the annotation
the endpoint adds is exercised.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src import session_server
from src.mcp_server import artifacts


@pytest.fixture(autouse=True)
def data_dir(monkeypatch, tmp_path):
    """Point the server's data dir at a temp tree, as the sibling tests do."""
    monkeypatch.setattr(artifacts.utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def client():
    return TestClient(session_server.app)


def _session(session_id: str) -> dict:
    return {
        "thread_id": session_id,
        "name": None,
        "created_at": "2026-09-01T00:00:00+00:00",
        "updated_at": "2026-09-01T00:00:00+00:00",
    }


# -- the check ---------------------------------------------------------------


def test_session_with_a_file_has_files(data_dir):
    session_dir = data_dir / ".smart-cyto" / "sess-with-files"
    session_dir.mkdir(parents=True)
    (session_dir / "samples.tsv").write_text("Sample\ns1\n")

    assert session_server._session_has_files("sess-with-files") is True


def test_missing_session_has_no_files(data_dir):
    assert session_server._session_has_files("never-created") is False


def test_empty_session_directory_has_no_files(data_dir):
    (data_dir / ".smart-cyto" / "sess-empty").mkdir(parents=True)

    assert session_server._session_has_files("sess-empty") is False


def test_unreadable_directory_reports_no_files(data_dir, monkeypatch):
    (data_dir / ".smart-cyto" / "sess-locked").mkdir(parents=True)

    def boom(self):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "iterdir", boom)

    assert session_server._session_has_files("sess-locked") is False


# -- the listing -------------------------------------------------------------


def test_listing_flags_every_row(client, data_dir, monkeypatch):
    session_dir = data_dir / ".smart-cyto" / "sess-with-files"
    session_dir.mkdir(parents=True)
    (session_dir / "samples.tsv").write_text("Sample\ns1\n")
    (data_dir / ".smart-cyto" / "sess-empty").mkdir(parents=True)
    monkeypatch.setattr(
        session_server,
        "list_sessions",
        lambda limit, offset: [
            _session("sess-with-files"),
            _session("sess-empty"),
            _session("gone"),
        ],
    )

    rows = client.get("/sessions").json()

    assert [r["has_files"] for r in rows] == [True, False, False]
    # The row shape the UI already reads is otherwise untouched.
    assert set(rows[0]) == {
        "thread_id",
        "name",
        "created_at",
        "updated_at",
        "has_files",
    }


def test_id_that_cannot_address_a_directory_reports_no_files(data_dir):
    # POST /sessions accepts an explicit thread_id, so a row can hold "a/b" or
    # "..". That is a row with nothing on disk — it must not raise out of the
    # listing handler and take every other session down with it.
    assert session_server._session_has_files("../escape") is False
    assert session_server._session_has_files("a/b") is False
