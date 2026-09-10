"""Tests for discover_dataset's sample-table merge (G4).

A re-scan must not discard metadata attached since the last one. These tests
patch the format detector so no real dataset is needed — pure pandas.
"""

import pandas as pd
import pytest

from src.mcp_server import discover_dataset as dd
from src.mcp_server.utils import samples_table_path, write_samples_table


class _FakeReader:
    def extract_sample_name(self, path: str) -> str:
        return path.rstrip("/").split("/")[-1]


def _fake_detect(samples: list[str]):
    """A detect_format stub reporting `samples` as 10X datasets."""

    def _detect(path: str):
        if path.rstrip("/").split("/")[-1] in samples:
            return _FakeReader(), "10X"
        return None

    return _detect


@pytest.mark.asyncio
async def test_rediscovery_preserves_metadata(session_id, monkeypatch, tmp_path):
    """Group/clinical columns survive a re-scan; changes are reported."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(dd, "detect_format", _fake_detect(["S1", "S2", "S3"]))

    # First scan discovers S1 + S2.
    monkeypatch.setattr(dd, "_discover_in_dir", lambda path: [
        {"Sample": "S1", "RNAData": str(data_dir / "S1"), "Format": "10X"},
        {"Sample": "S2", "RNAData": str(data_dir / "S2"), "Format": "10X"},
    ])
    first = await dd.discover_dataset(path=str(data_dir), session_id=session_id)
    # Nothing to merge onto yet — no columns preserved, no samples "added
    # to" a previous table. The samples themselves are in `samples`.
    assert first["samples"] == ["S1", "S2"]
    assert first["preserved_columns"] == []
    assert first["added_samples"] == [] and first["dropped_samples"] == []

    # The user attaches metadata via edit_sampletable's write path.
    table = await samples_table_path(session_id)
    df = pd.read_csv(table, sep="\t")
    df["Group"] = df["Sample"].map({"S1": "A", "S2": "B"})
    df["Batch"] = df["Sample"].map({"S1": "x", "S2": "y"})
    await write_samples_table(df, session_id)

    # Re-scan now finds S1 + S3 (S2 is gone).
    monkeypatch.setattr(dd, "_discover_in_dir", lambda path: [
        {"Sample": "S1", "RNAData": str(data_dir / "S1"), "Format": "10X"},
        {"Sample": "S3", "RNAData": str(data_dir / "S3"), "Format": "10X"},
    ])
    second = await dd.discover_dataset(path=str(data_dir), session_id=session_id)

    assert set(second["preserved_columns"]) == {"Sample", "Group", "Batch"}
    assert second["added_samples"] == ["S3"]
    assert second["dropped_samples"] == ["S2"]
    assert "preserved columns: Sample, Group, Batch" in second["message"]

    merged = pd.read_csv(table, sep="\t")
    # The unchanged sample keeps its metadata; the new sample has none.
    by_sample = merged.set_index("Sample")
    assert by_sample.loc["S1", "Group"] == "A"
    assert by_sample.loc["S1", "Batch"] == "x"
    assert by_sample.loc["S3", "RNAData"] == str(data_dir / "S3")
    assert "Group" in merged.columns and "Batch" in merged.columns


@pytest.mark.asyncio
async def test_rediscovery_refreshes_scan_columns(session_id, monkeypatch, tmp_path):
    """The scan's own columns (RNAData/Format) come from the new scan."""
    data_dir = tmp_path / "data2"
    data_dir.mkdir()
    monkeypatch.setattr(dd, "detect_format", _fake_detect(["S1"]))

    monkeypatch.setattr(dd, "_discover_in_dir", lambda path: [
        {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X"},
    ])
    await dd.discover_dataset(path=str(data_dir), session_id=session_id)

    monkeypatch.setattr(dd, "_discover_in_dir", lambda path: [
        {"Sample": "S1", "RNAData": "/new/S1", "Format": "loom"},
    ])
    await dd.discover_dataset(path=str(data_dir), session_id=session_id)

    table = await samples_table_path(session_id)
    df = pd.read_csv(table, sep="\t")
    assert len(df) == 1
    assert df.iloc[0]["RNAData"] == "/new/S1"
    assert df.iloc[0]["Format"] == "loom"


def _cellranger_sample(parent, name: str):
    """A minimal 10X CellRanger directory that the real detector accepts."""
    sample = parent / name
    sample.mkdir(parents=True)
    (sample / "matrix.mtx").write_text("%%MatrixMarket matrix coordinate integer general\n")
    (sample / "barcodes.tsv").write_text("AAACCTGAGAAACCAT-1\n")
    (sample / "features.tsv").write_text("ENSG00000243485\tMIR1302-2HG\tGene Expression\n")
    return sample


@pytest.mark.asyncio
async def test_relative_path_resolves_against_mcp_workdir(
    session_id, monkeypatch, tmp_path
):
    """G9: a relative path resolves against MCP_WORKDIR, not the subprocess CWD."""
    data_dir = tmp_path / "data"
    _cellranger_sample(data_dir, "S1")
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(data_dir))

    # The caller passes only the sample-dir name, relative to the data dir.
    result = await dd.discover_dataset(path="S1", session_id=session_id)

    assert "error" not in result
    assert result["samples"] == ["S1"]
    assert result["workdir"] == str(data_dir / "S1")
    assert result["message"] == f"Found 1 dataset(s) in {data_dir / 'S1'}"


@pytest.mark.asyncio
async def test_absolute_path_is_untouched(session_id, monkeypatch, tmp_path):
    """An absolute path is scanned as given, even with a different data dir."""
    data_dir = tmp_path / "data"
    sample = _cellranger_sample(data_dir, "S1")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(elsewhere))

    result = await dd.discover_dataset(path=str(sample), session_id=session_id)

    assert result["samples"] == ["S1"]
    assert result["workdir"] == str(sample)


@pytest.mark.asyncio
async def test_missing_relative_path_reports_resolved_path(
    session_id, monkeypatch, tmp_path
):
    """A miss names the path actually scanned, so the caller can self-correct."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(data_dir))

    result = await dd.discover_dataset(path="nope", session_id=session_id)

    resolved = str(data_dir / "nope")
    assert result["samples"] == []
    assert result["workdir"] == resolved
    assert result["message"] == f"No supported scRNA-seq data found in {resolved}"
