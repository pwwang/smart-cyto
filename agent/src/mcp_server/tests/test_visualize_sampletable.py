"""Tests for ``read_sampletable``'s rich reporting (pure pandas, no R)."""

import json
import math

import pandas as pd
import pytest

from src.mcp_server.utils import samples_table_path, write_samples_table
from src.mcp_server.visualize_sampletable import read_sampletable


@pytest.fixture(scope="session", autouse=True)
def r_available():
    """Override the suite's R gate: this module never touches R."""
    yield


def _write_mtx(d):
    d.mkdir(parents=True, exist_ok=True)
    for name in ("matrix.mtx.gz", "barcodes.tsv.gz", "features.tsv.gz"):
        (d / name).write_bytes(b"")


def _mixed_rows(tmp_path):
    """28 rows across 5 groups with loadable, remote, missing and blank paths."""
    rows = []
    for i in range(10):
        d = tmp_path / "prepared" / f"L{i}"
        _write_mtx(d)
        rows.append(
            {"Sample": f"L{i}", "RNAData": str(d), "Format": "mtx", "Group": "G1"}
        )
    for i in range(8):
        rows.append({
            "Sample": f"R{i}",
            "RNAData": f"https://example.org/R{i}.h5",
            "Format": "GEO 10x h5",
            "Group": "G2",
        })
    for i in range(5):
        rows.append({
            "Sample": f"M{i}",
            "RNAData": str(tmp_path / "missing" / f"M{i}"),
            "Format": "mtx",
            "Group": "G3",
        })
    loom_dir = tmp_path / "prepared"
    loom_dir.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        loom = loom_dir / f"X{i}.loom"
        loom.write_bytes(b"")
        rows.append(
            {"Sample": f"X{i}", "RNAData": str(loom), "Format": "loom", "Group": "G4"}
        )
    for i in range(2):
        rows.append(
            {"Sample": f"B{i}", "RNAData": None, "Format": "mtx", "Group": "G5"}
        )
    assert len(rows) == 28
    return rows


@pytest.mark.asyncio
async def test_read_sampletable_rows_counts_paths(session_id, tmp_path):
    await write_samples_table(pd.DataFrame(_mixed_rows(tmp_path)), session_id)

    result = await read_sampletable(session_id=session_id)

    assert result["row_count"] == 28
    assert len(result["rows"]) == 28
    assert result["truncated"] is False
    assert len(result["preview"]) == 5

    columns = {c["name"]: c for c in result["columns"]}
    assert columns["Group"]["value_counts"] == {
        "G1": 10, "G2": 8, "G3": 5, "G4": 3, "G5": 2,
    }
    assert sum(columns["Group"]["value_counts"].values()) == 28
    assert "missing_count" not in columns["Group"]
    # RNAData is deliberately never value-counted.
    assert "value_counts" not in columns["RNAData"]

    assert result["paths_summary"] == {
        "total": 28,
        "local_existing": 13,
        "loadable": 13,
        "remote_urls": 8,
        "missing_local": 5,
    }

    # Whole payload is JSON-safe: no raw NaN, no numpy scalars.
    json.dumps(result)
    for row in result["rows"] + result["preview"]:
        assert not any(
            isinstance(v, float) and math.isnan(v) for v in row.values()
        )
    assert result["rows"][-1]["RNAData"] is None


@pytest.mark.asyncio
async def test_read_sampletable_limit_truncates(session_id, tmp_path):
    await write_samples_table(pd.DataFrame(_mixed_rows(tmp_path)), session_id)

    result = await read_sampletable(session_id=session_id, limit=10)

    assert len(result["rows"]) == 10
    assert result["truncated"] is True
    assert result["row_count"] == 28


@pytest.mark.asyncio
async def test_read_sampletable_missing_count_and_numeric_metadata(session_id):
    df = pd.DataFrame([
        {"Sample": "S1", "RNAData": "/p/S1", "Group": "A", "Age": 65},
        {"Sample": "S2", "RNAData": "/p/S2", "Group": None, "Age": 70},
        {"Sample": "S3", "RNAData": "/p/S3", "Group": "", "Age": 71},
    ])
    await write_samples_table(df, session_id)

    result = await read_sampletable(session_id=session_id)

    columns = {c["name"]: c for c in result["columns"]}
    # Empty strings read back as NaN, so both blank rows are "missing".
    assert columns["Group"]["missing_count"] == 2
    assert columns["Group"]["value_counts"] == {"A": 1}
    assert columns["Age"]["type"] == "numeric"
    assert "value_counts" not in columns["Age"]
    assert [row["Group"] for row in result["rows"]] == ["A", None, None]


@pytest.mark.asyncio
async def test_read_sampletable_preserves_numeric_like_labels(session_id):
    """Read paths must return labels verbatim, not pandas-coerced numbers."""
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tGroup\n"
        "71\t/p/71\tPaC\n"
        "02\t/p/02\tB\n"
        "2\t/p/2\tC\n"
    )
    assert pd.read_csv(table, sep="\t")["Sample"].tolist() == [71, 2, 2]

    result = await read_sampletable(session_id=session_id)

    assert [row["Sample"] for row in result["rows"]] == ["71", "02", "2"]
    assert [row["Sample"] for row in result["preview"]] == ["71", "02", "2"]
    assert result["row_count"] == 3
