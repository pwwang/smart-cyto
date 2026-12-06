"""Tests for discover_dataset's sample-table merge (G4).

A re-scan must not discard metadata attached since the last one. These tests
patch the format detector so no real dataset is needed — pure pandas.
"""

import pandas as pd
import pytest

from src.mcp_server import discover_dataset as dd
from src.mcp_server import identity, utils
from src.mcp_server.utils import (
    samples_table_path, upsert_samples, write_samples_table,
)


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
    monkeypatch.setattr(dd, "_discover_in_dir", lambda path, session_id="": [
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
    monkeypatch.setattr(dd, "_discover_in_dir", lambda path, session_id="": [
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

    monkeypatch.setattr(dd, "_discover_in_dir", lambda path, session_id="": [
        {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X"},
    ])
    await dd.discover_dataset(path=str(data_dir), session_id=session_id)

    monkeypatch.setattr(dd, "_discover_in_dir", lambda path, session_id="": [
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
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(data_dir))
    monkeypatch.setattr(dd, "REPO_ROOT", repo_root)

    result = await dd.discover_dataset(path="nope", session_id=session_id)

    resolved = str(data_dir / "nope")
    assert result["samples"] == []
    assert result["workdir"] == resolved
    # Neither candidate exists, so both are named rather than only the one
    # we happened to scan.
    assert result["message"] == (
        f"No supported scRNA-seq data found in {resolved} or {repo_root / 'nope'}"
    )


@pytest.mark.asyncio
async def test_workdir_prefixed_path_falls_back_to_repo_root(
    session_id, monkeypatch, tmp_path
):
    """G9b: "./workdir/<sample>" — the form the LLM writes — resolves at the root.

    The data directory candidate would be `<MCP_WORKDIR>/workdir/<sample>`,
    which does not exist; the repo root is what the caller's path is relative
    to, so the fallback finds the sample there.
    """
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    repo_root = tmp_path / "repo"
    sample = _cellranger_sample(repo_root / "workdir", "prepared-data")
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(data_dir))
    monkeypatch.setattr(dd, "REPO_ROOT", repo_root)

    result = await dd.discover_dataset(
        path="./workdir/prepared-data", session_id=session_id
    )

    assert "error" not in result
    assert result["samples"] == ["prepared-data"]
    assert result["workdir"] == str(sample)
    assert result["message"] == f"Found 1 dataset(s) in {sample}"


@pytest.mark.asyncio
async def test_data_dir_candidate_wins_over_repo_root(
    session_id, monkeypatch, tmp_path
):
    """The data directory is tried first — the fallback never shadows it."""
    data_dir = tmp_path / "data"
    _cellranger_sample(data_dir / "workdir", "prepared-data")
    repo_root = tmp_path / "repo"
    _cellranger_sample(repo_root / "workdir", "prepared-data")
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(data_dir))
    monkeypatch.setattr(dd, "REPO_ROOT", repo_root)

    result = await dd.discover_dataset(
        path="./workdir/prepared-data", session_id=session_id
    )

    assert result["workdir"] == str(data_dir / "workdir" / "prepared-data")


# ---------------------------------------------------------------------------
# Sample-table merge: keyed by Sample, never merge-suffixed.
# These drive the real `_merge_into_table` against the session's real
# `samples.tsv` (only the workdir root is redirected by the autouse fixture).
# ---------------------------------------------------------------------------


async def _seed_table(session_id, rows):
    await write_samples_table(pd.DataFrame(rows), session_id)


async def _read_table(session_id):
    return pd.read_csv(await samples_table_path(session_id), sep="\t")


@pytest.mark.asyncio
async def test_merge_keeps_one_of_each_scan_column(session_id):
    """A scan onto an existing RNAData/Format/Group table stays single-valued."""
    await _seed_table(session_id, [
        {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X", "Group": "A"},
    ])

    df, preserved, added, dropped = await dd._merge_into_table(
        [{"Sample": "S1", "RNAData": "/new/S1", "Format": "loom", "Group": "B"}],
        session_id,
    )
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert list(merged.columns) == ["Sample", "RNAData", "Format", "Group"]
    assert merged.loc[0, "RNAData"] == "/new/S1"
    assert merged.loc[0, "Format"] == "loom"
    assert merged.loc[0, "Group"] == "B"
    assert preserved == ["Sample", "Group"]
    assert added == [] and dropped == []


@pytest.mark.asyncio
async def test_merge_preserves_existing_only_columns(session_id):
    """Clinical columns added by edit_sampletable survive a re-scan intact."""
    await _seed_table(session_id, [
        {
            "Sample": "S1", "RNAData": "/old/S1", "Format": "10X",
            "Age": 71, "Sex": "F", "Batch": "b1", "APOE": "e4",
        },
    ])

    df, preserved, *_ = await dd._merge_into_table(
        [{"Sample": "S1", "RNAData": "/new/S1", "Format": "loom"}], session_id
    )
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert list(merged.columns) == [
        "Sample", "RNAData", "Format", "Age", "Sex", "Batch", "APOE",
    ]
    assert merged.loc[0, "Age"] == 71
    assert merged.loc[0, "Sex"] == "F"
    assert merged.loc[0, "Batch"] == "b1"
    assert merged.loc[0, "APOE"] == "e4"
    assert set(preserved) == {"Sample", "Age", "Sex", "Batch", "APOE"}


@pytest.mark.asyncio
async def test_three_merges_stay_single_valued(session_id):
    """Re-running discovery repeatedly never grows the header."""
    await _seed_table(session_id, [
        {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X", "Group": "A"},
        {"Sample": "S2", "RNAData": "/old/S2", "Format": "10X", "Group": "B"},
    ])

    for i in range(3):
        df, *_ = await dd._merge_into_table(
            [
                {"Sample": "S1", "RNAData": f"/new{i}/S1", "Format": "10X",
                 "Group": "A"},
                {"Sample": "S2", "RNAData": f"/new{i}/S2", "Format": "10X",
                 "Group": "B"},
            ],
            session_id,
        )
        await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert list(merged.columns) == ["Sample", "RNAData", "Format", "Group"]
    assert merged.set_index("Sample").loc["S1", "RNAData"] == "/new2/S1"


@pytest.mark.asyncio
async def test_merge_heals_suffixed_columns(session_id):
    """A table already carrying _x/_y columns is collapsed to base names."""
    await _seed_table(session_id, [
        {
            "Sample": "S1", "RNAData": "base", "Format": "base", "Group": "base",
            "RNAData_x": "/x", "Format_x": "/fx", "Group_x": None,
            "RNAData_y": "/y", "Format_y": None, "Group_y": None,
        },
    ])

    # S1 is still in the scan (with blank scan columns) so the healed values
    # are what get written rather than an overwriting scan value; S2 is new.
    df, *_ = await dd._merge_into_table(
        [
            {"Sample": "S1", "RNAData": None, "Format": None, "Group": None},
            {"Sample": "S2", "RNAData": "/s2", "Format": "10X"},
        ],
        session_id,
    )
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert list(merged.columns) == ["Sample", "RNAData", "Format", "Group"]
    assert not any(c.endswith(("_x", "_y", "_z")) for c in merged.columns)
    by_sample = merged.set_index("Sample")
    # Highest suffix with a value wins, then the next-oldest, then base.
    assert by_sample.loc["S1", "RNAData"] == "/y"
    assert by_sample.loc["S1", "Format"] == "/fx"
    assert by_sample.loc["S1", "Group"] == "base"


@pytest.mark.asyncio
async def test_merge_appends_new_sample_and_updates_existing(session_id):
    """New samples are appended; an existing sample's RNAData is refreshed."""
    await _seed_table(session_id, [
        {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X", "Group": "A"},
    ])

    df, preserved, added, dropped = await dd._merge_into_table(
        [
            {"Sample": "S1", "RNAData": "/new/S1", "Format": "loom",
             "Group": "A"},
            {"Sample": "S2", "RNAData": "/new/S2", "Format": "10X"},
        ],
        session_id,
    )
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert merged["Sample"].tolist() == ["S1", "S2"]
    by_sample = merged.set_index("Sample")
    assert by_sample.loc["S1", "RNAData"] == "/new/S1"
    assert by_sample.loc["S1", "Group"] == "A"
    assert by_sample.loc["S2", "RNAData"] == "/new/S2"
    assert added == ["S2"] and dropped == []


@pytest.mark.asyncio
async def test_merge_keeps_loadable_path_over_geo_url(session_id, tmp_path):
    """A prepared, loadable path on disk must survive a GEO URL re-discovery."""
    sample_dir = tmp_path / "prepared" / "S1"
    sample_dir.mkdir(parents=True)
    for name in ("matrix.mtx.gz", "barcodes.tsv.gz", "features.tsv.gz"):
        (sample_dir / name).write_bytes(b"")

    await _seed_table(session_id, [
        {"Sample": "S1", "RNAData": str(sample_dir), "Format": "mtx", "Group": "A"},
    ])

    df, *_ = await dd._merge_into_table(
        [{
            "Sample": "S1",
            "RNAData": (
                "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE350nnn/GSE350921/"
                "suppl/GSE350921_RAW.tar"
            ),
            "Format": "GEO archive (mtx)",
        }],
        session_id,
    )
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert merged.loc[0, "RNAData"] == str(sample_dir)
    assert merged.loc[0, "Format"] == "mtx"
    assert merged.loc[0, "Group"] == "A"


@pytest.mark.asyncio
async def test_merge_replaces_stale_path_with_valid(session_id, tmp_path):
    """A stale (missing) path is still replaced by a loadable one."""
    valid = tmp_path / "prepared" / "S1"
    valid.mkdir(parents=True)
    for name in ("matrix.mtx.gz", "barcodes.tsv.gz", "features.tsv.gz"):
        (valid / name).write_bytes(b"")

    await _seed_table(session_id, [
        {"Sample": "S1", "RNAData": "/stale/missing/S1", "Format": "10X"},
    ])

    df, *_ = await dd._merge_into_table(
        [{"Sample": "S1", "RNAData": str(valid), "Format": "mtx"}],
        session_id,
    )
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert merged.loc[0, "RNAData"] == str(valid)
    assert merged.loc[0, "Format"] == "mtx"


# ---------------------------------------------------------------------------
# Discovery defines the sample set; an own-session path is not foreign.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rediscovery_actually_drops_missing_samples(session_id):
    """``dropped_samples`` must match what ``samples.tsv`` really loses."""
    await _seed_table(session_id, [
        {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X", "Group": "A"},
        {"Sample": "S2", "RNAData": "/old/S2", "Format": "10X", "Group": "B"},
    ])

    df, _, added, dropped = await dd._merge_into_table(
        [
            {"Sample": "S1", "RNAData": "/new/S1", "Format": "10X"},
            {"Sample": "S3", "RNAData": "/new/S3", "Format": "10X"},
        ],
        session_id,
    )
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert merged["Sample"].tolist() == ["S1", "S3"]
    assert added == ["S3"] and dropped == ["S2"]
    # S1's metadata still follows its Sample id through the strict reindex.
    assert merged.set_index("Sample").loc["S1", "Group"] == "A"


@pytest.mark.asyncio
async def test_rediscovery_purges_unrelated_rows_keeps_prepared_paths(
    session_id, tmp_path
):
    """28 GEO samples onto a 40-row polluted table -> 28 rows, prepared paths kept."""
    prepared = tmp_path / "prepared"
    seeded = []
    for i in range(28):
        d = prepared / f"G{i}"
        d.mkdir(parents=True)
        for name in ("matrix.mtx.gz", "barcodes.tsv.gz", "features.tsv.gz"):
            (d / name).write_bytes(b"")
        seeded.append(
            {"Sample": f"G{i}", "RNAData": str(d), "Format": "mtx", "Group": f"g{i % 5}"}
        )
    for i in range(12):
        seeded.append(
            {"Sample": f"C{i}", "RNAData": f"/stale/prepared-data/C{i}",
             "Format": "mtx", "Group": "other"}
        )
    assert len(seeded) == 40
    await _seed_table(session_id, seeded)

    found = [
        {
            "Sample": f"G{i}",
            "RNAData": f"https://ftp.ncbi.nlm.nih.gov/geo/GSE350921/G{i}.h5",
            "Format": "GEO 10x h5",
        }
        for i in range(28)
    ]
    df, _, added, dropped = await dd._merge_into_table(found, session_id)
    await write_samples_table(df, session_id)

    merged = await _read_table(session_id)
    assert len(merged) == 28
    assert merged["Sample"].tolist() == [f"G{i}" for i in range(28)]
    assert added == [] and dropped == sorted(f"C{i}" for i in range(12))
    by_sample = merged.set_index("Sample")
    for i in range(28):
        # The prepared on-disk path and the Group survive the GEO URL update.
        assert by_sample.loc[f"G{i}", "RNAData"] == str(prepared / f"G{i}")
        assert by_sample.loc[f"G{i}", "Format"] == "mtx"
        assert by_sample.loc[f"G{i}", "Group"] == f"g{i % 5}"


@pytest.mark.asyncio
async def test_upsert_samples_still_unions_untouched_rows(session_id):
    """Prepare's write path (``keep_missing=True``) keeps rows it did not touch."""
    await _seed_table(session_id, [
        {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X"},
        {"Sample": "S2", "RNAData": "/old/S2", "Format": "10X", "Group": "B"},
    ])

    await upsert_samples(
        [{"Sample": "S1", "RNAData": "/prepared/S1", "Format": "10X"}],
        session_id,
    )

    merged = await _read_table(session_id)
    assert merged["Sample"].tolist() == ["S1", "S2"]
    by_sample = merged.set_index("Sample")
    assert by_sample.loc["S1", "RNAData"] == "/prepared/S1"
    assert by_sample.loc["S2", "RNAData"] == "/old/S2"
    assert by_sample.loc["S2", "Group"] == "B"


@pytest.mark.asyncio
async def test_own_session_dir_allowed_for_trusted_owner(
    session_id, monkeypatch, tmp_path
):
    """STDIO (caller ``local``) may scan the session owner's own tree, not others'."""
    mcp_root = tmp_path / "mcp_work"
    mcp_root.mkdir()
    # identity.user_root reads utils.MCP_WORKDIR at call time; dd uses its own.
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(mcp_root))
    monkeypatch.setattr(dd, "MCP_WORKDIR", str(mcp_root))
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", True)
    monkeypatch.setattr(identity, "session_owner", lambda sid: "user_a")

    own_geo = (
        mcp_root / "users" / "user_a" / ".smart-cyto" / session_id / "geo" / "GSE1"
    )
    _cellranger_sample(own_geo, "S1")

    result = await dd.discover_dataset(path=str(own_geo), session_id=session_id)
    assert "error" not in result
    assert result["samples"] == ["S1"]
    # The table lands in the session owner's tree, not the caller's.
    assert result["sample_table_path"].startswith(
        str(mcp_root / "users" / "user_a" / ".smart-cyto" / session_id)
    )

    other = mcp_root / "users" / "user_b" / "private"
    _cellranger_sample(other, "S9")
    denied = await dd.discover_dataset(path=str(other), session_id=session_id)
    assert "error" in denied and "Access denied" in denied["error"]

    # Invariant: without the trusted-owner resolution, a local caller may not
    # scan any users/... tree at all.
    monkeypatch.setattr(identity, "TRUST_SESSION_OWNER", False)
    denied_own = await dd.discover_dataset(
        path=str(own_geo), session_id=session_id
    )
    assert "error" in denied_own and "Access denied" in denied_own["error"]
