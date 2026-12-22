"""Regression tests for numeric-looking Sample labels in samples.tsv.

``discover_dataset`` can produce numeric-looking sample labels (``71``,
``77``, ...). Written to a TSV they read back via ``pd.read_csv`` as
``int64`` while ``prepare_dataset`` carries the same labels as strings, so a
dtype-blind merge appended a second copy of every sample (GSE267209: 16 rows
for 8 samples, Group counts doubled). These tests pin the key comparison to a
canonical string key and keep the output deterministic.
"""

import pandas as pd
import pytest

from src.mcp_server import discover_dataset as dd
from src.mcp_server import main as mcp_main
from src.mcp_server import prepare_dataset as pd_mod
from src.mcp_server.utils import (
    merge_samples,
    samples_table_path,
    upsert_samples,
    workdir,
    write_samples_table,
)

URL = (
    "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE267nnn/GSE267209/"
    "suppl/GSE267209_RAW.tar"
)


def _mtx_sample(sample_dir):
    sample_dir.mkdir(parents=True, exist_ok=True)
    for name in ("matrix.mtx.gz", "barcodes.tsv.gz", "features.tsv.gz"):
        (sample_dir / name).write_bytes(b"")
    return str(sample_dir)


def _rows(samples, *, rna, fmt, groups=None):
    groups = groups or {}
    return [
        {
            "Sample": s,
            "RNAData": rna.format(sample=s),
            "Format": fmt,
            **({"Group": groups[s]} if s in groups else {}),
        }
        for s in samples
    ]


def _read_str_table(path):
    return pd.read_csv(path, sep="\t", dtype={"Sample": str})


def test_merge_int_existing_and_string_updates_are_one_row_each():
    existing = pd.DataFrame([
        {"Sample": 71, "RNAData": URL, "Format": "GEO archive (10x h5)",
         "Group": "PaC", "Age": 65},
        {"Sample": 77, "RNAData": URL, "Format": "GEO archive (10x h5)",
         "Group": "Control", "Age": 72},
    ])
    assert existing["Sample"].dtype.kind == "i"

    updates = pd.DataFrame([
        {"Sample": "71", "RNAData": "/local/71/filtered_feature_bc_matrix.h5",
         "Format": "10x h5"},
        {"Sample": "77", "RNAData": "/local/77/filtered_feature_bc_matrix.h5",
         "Format": "10x h5"},
    ])

    merged = merge_samples(updates, existing)

    assert len(merged) == 2
    assert merged["Sample"].tolist() == ["71", "77"]
    by = merged.set_index("Sample")
    assert by.loc["71", "RNAData"] == "/local/71/filtered_feature_bc_matrix.h5"
    assert by.loc["77", "RNAData"] == "/local/77/filtered_feature_bc_matrix.h5"
    assert by.loc["71", "Format"] == "10x h5"
    assert by.loc["77", "Format"] == "10x h5"
    assert by.loc["71", "Group"] == "PaC"
    assert by.loc["77", "Group"] == "Control"
    assert by.loc["71", "Age"] == 65
    assert by.loc["77", "Age"] == 72


def test_realistic_gse267209_stays_eight_rows_with_groups(tmp_path):
    """8 numeric samples (5 PaC / 3 Control) prepare onto discovery -> 8 rows."""
    samples = [str(s) for s in range(71, 79)]
    groups = {s: ("PaC" if i < 5 else "Control") for i, s in enumerate(samples)}
    existing = pd.DataFrame(
        _rows(samples, rna=URL, fmt="GEO archive (10x h5)", groups=groups)
    )
    # Exactly what pd.read_csv returns for a TSV written by discovery.
    tsv = tmp_path / "samples.tsv"
    existing.to_csv(tsv, sep="\t", index=False)
    read_back = pd.read_csv(tsv, sep="\t")
    assert read_back["Sample"].dtype.kind == "i"

    prepared = {}
    updates = []
    for s in samples:
        path = _mtx_sample(tmp_path / "geo" / "GSE267209" / s)
        prepared[s] = path
        updates.append({"Sample": s, "RNAData": path, "Format": "mtx"})

    merged = merge_samples(pd.DataFrame(updates), read_back)

    assert len(merged) == 8
    assert merged["Sample"].tolist() == samples
    assert merged["Group"].value_counts().to_dict() == {"PaC": 5, "Control": 3}
    by = merged.set_index("Sample")
    for s in samples:
        assert by.loc[s, "RNAData"] == prepared[s]
        assert by.loc[s, "Format"] == "mtx"
        assert by.loc[s, "Group"] == groups[s]


def test_merge_keep_missing_true_unions_and_false_reindexes_to_updates():
    existing = pd.DataFrame([
        {"Sample": 71, "RNAData": URL, "Format": "GEO 10x h5", "Group": "PaC"},
        {"Sample": 77, "RNAData": URL, "Format": "GEO 10x h5", "Group": "Control"},
    ])
    updates = pd.DataFrame([
        {"Sample": "71", "RNAData": "/prepared/71.h5", "Format": "10x h5"},
    ])

    kept = merge_samples(updates, existing)
    assert kept["Sample"].tolist() == ["71", "77"]
    by = kept.set_index("Sample")
    assert by.loc["71", "RNAData"] == "/prepared/71.h5"
    assert by.loc["77", "RNAData"] == URL
    assert by.loc["77", "Group"] == "Control"

    strict = merge_samples(updates, existing, keep_missing=False)
    assert strict["Sample"].tolist() == ["71"]
    by = strict.set_index("Sample")
    assert by.loc["71", "RNAData"] == "/prepared/71.h5"
    assert by.loc["71", "Group"] == "PaC"


def test_merge_preserves_non_numeric_labels_and_leading_zeros():
    existing = pd.DataFrame([
        {"Sample": "S1", "RNAData": URL, "Format": "GEO 10x h5", "Group": "A"},
        {"Sample": "02", "RNAData": URL, "Format": "GEO 10x h5", "Group": "B"},
        {"Sample": "2", "RNAData": URL, "Format": "GEO 10x h5", "Group": "C"},
    ])
    updates = pd.DataFrame([
        {"Sample": "S1", "RNAData": "/S1", "Format": "10x h5"},
        {"Sample": "02", "RNAData": "/02", "Format": "10x h5"},
    ])

    merged = merge_samples(updates, existing)

    # "02" matches "02" verbatim and stays "02"; it is not coerced to "2",
    # which remains a distinct sample.
    assert merged["Sample"].tolist() == ["S1", "02", "2"]
    by = merged.set_index("Sample")
    assert by.loc["02", "RNAData"] == "/02"
    assert by.loc["02", "Group"] == "B"
    assert by.loc["2", "RNAData"] == URL
    assert by.loc["2", "Group"] == "C"


def test_merge_leading_zero_string_keys_exactly_without_numeric_coercion():
    existing = pd.DataFrame([
        {"Sample": "02", "RNAData": URL, "Format": "GEO 10x h5"},
    ])
    updates = pd.DataFrame([
        {"Sample": "02", "RNAData": "/02", "Format": "10x h5"},
    ])
    merged = merge_samples(updates, existing)
    assert len(merged) == 1
    assert merged.loc[0, "Sample"] == "02"

    # A different label "2" is a different sample, not the same one.
    other = pd.DataFrame([
        {"Sample": "2", "RNAData": "/2", "Format": "10x h5"},
    ])
    merged_other = merge_samples(other, existing)
    assert len(merged_other) == 2
    assert merged_other["Sample"].tolist() == ["02", "2"]


def test_merge_matches_exact_strings_whitespace_is_not_stripped():
    existing = pd.DataFrame([
        {"Sample": " A1", "RNAData": URL, "Format": "GEO 10x h5", "Group": "A"},
        {"Sample": " A1 ", "RNAData": URL, "Format": "GEO 10x h5", "Group": "B"},
    ])
    updates = pd.DataFrame([
        {"Sample": " A1", "RNAData": "/a1", "Format": "10x h5"},
    ])
    merged = merge_samples(updates, existing)
    assert merged["Sample"].tolist() == [" A1", " A1 "]
    by = merged.set_index("Sample")
    assert by.loc[" A1", "RNAData"] == "/a1"
    assert by.loc[" A1 ", "RNAData"] == URL
    assert by.loc[" A1 ", "Group"] == "B"


def test_merge_handles_blank_and_na_sample_labels():
    existing = pd.DataFrame([
        {"Sample": 71, "RNAData": URL, "Format": "GEO 10x h5", "Group": "PaC"},
        {"Sample": float("nan"), "RNAData": "/orphan", "Format": "mtx",
         "Group": "Orphan"},
        {"Sample": "  ", "RNAData": "/blank", "Format": "mtx",
         "Group": "Blank"},
    ])
    updates = pd.DataFrame([
        {"Sample": "71", "RNAData": "/prepared/71", "Format": "mtx"},
        {"Sample": float("nan"), "RNAData": "/ignored", "Format": "mtx"},
    ])

    kept = merge_samples(updates, existing)
    assert len(kept) == 3
    valid = kept[kept["Sample"].map(lambda v: isinstance(v, str) and v == "71")]
    assert len(valid) == 1
    assert valid.iloc[0]["RNAData"] == "/prepared/71"
    orphans = kept[kept["RNAData"].isin(["/orphan", "/blank"])]
    assert len(orphans) == 2
    assert "/ignored" not in kept["RNAData"].tolist()

    strict = merge_samples(updates, existing, keep_missing=False)
    assert strict["Sample"].tolist() == ["71"]
    assert strict.loc[0, "RNAData"] == "/prepared/71"
    assert strict.loc[0, "Group"] == "PaC"


def test_merge_collapses_already_duplicated_numeric_rows():
    """A session already polluted by the bug heals to one row per sample."""
    local = "/data/geo/GSE267209/71/filtered_feature_bc_matrix.h5"
    existing = pd.DataFrame([
        {"Sample": 71, "RNAData": URL, "Format": "GEO archive (10x h5)",
         "Group": "PaC"},
        {"Sample": "71", "RNAData": local, "Format": "10x h5",
         "Group": float("nan")},
    ])
    updates = pd.DataFrame([
        {"Sample": "71", "RNAData": local, "Format": "10x h5"},
    ])

    merged = merge_samples(updates, existing)

    assert len(merged) == 1
    assert merged.loc[0, "Sample"] == "71"
    assert merged.loc[0, "RNAData"] == local
    assert merged.loc[0, "Format"] == "10x h5"
    assert merged.loc[0, "Group"] == "PaC"


@pytest.mark.asyncio
async def test_upsert_samples_from_numeric_tsv_does_not_duplicate(session_id):
    """Models the real sequence: TSV read back as int64 + prepared update rows."""
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tFormat\tGroup\tAge\n"
        f"71\t{URL}\tGEO archive (10x h5)\tPaC\t65\n"
        f"77\t{URL}\tGEO archive (10x h5)\tControl\t72\n"
    )
    assert pd.read_csv(table, sep="\t")["Sample"].dtype.kind == "i"

    await upsert_samples(
        [
            {"Sample": "71", "RNAData": "/prepared/71.h5", "Format": "10x h5"},
            {"Sample": "77", "RNAData": "/prepared/77.h5", "Format": "10x h5"},
        ],
        session_id,
    )

    df = _read_str_table(table)
    assert df["Sample"].tolist() == ["71", "77"]
    by = df.set_index("Sample")
    assert by.loc["71", "RNAData"] == "/prepared/71.h5"
    assert by.loc["71", "Format"] == "10x h5"
    assert by.loc["71", "Group"] == "PaC"
    assert by.loc["71", "Age"] == 65
    assert by.loc["77", "Group"] == "Control"
    assert by.loc["77", "Age"] == 72


@pytest.mark.asyncio
async def test_upsert_samples_keeps_leading_zero_labels(session_id):
    path = await samples_table_path(session_id)
    await write_samples_table(
        pd.DataFrame([
            {"Sample": "02", "RNAData": URL, "Format": "GEO 10x h5",
             "Group": "B"},
        ]),
        session_id,
    )

    await upsert_samples(
        [{"Sample": "02", "RNAData": "/prepared/02", "Format": "mtx"}],
        session_id,
    )

    df = _read_str_table(path)
    assert df["Sample"].tolist() == ["02"]
    assert df.loc[0, "RNAData"] == "/prepared/02"
    assert df.loc[0, "Group"] == "B"


@pytest.mark.asyncio
async def test_rediscovery_of_numeric_labels_keeps_prepared_paths(
    session_id, tmp_path
):
    """A discovery re-scan over a prepared numeric-label table adds no rows."""
    wd = await workdir(session_id)
    prepared = {}
    for s in ("71", "77"):
        prepared[s] = _mtx_sample(wd / "geo" / "GSE267209" / s)
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tFormat\tGroup\n"
        f"71\t{prepared['71']}\tmtx\tPaC\n"
        f"77\t{prepared['77']}\tmtx\tControl\n"
    )
    assert pd.read_csv(table, sep="\t")["Sample"].dtype.kind == "i"

    df, preserved, added, dropped = await dd._merge_into_table(
        [
            {"Sample": "71", "RNAData": URL, "Format": "GEO archive (10x h5)"},
            {"Sample": "77", "RNAData": URL, "Format": "GEO archive (10x h5)"},
        ],
        session_id,
    )
    await write_samples_table(df, session_id)

    assert added == [] and dropped == []
    merged = _read_str_table(table)
    assert merged["Sample"].tolist() == ["71", "77"]
    by = merged.set_index("Sample")
    for s in ("71", "77"):
        assert by.loc[s, "RNAData"] == prepared[s]
        assert by.loc[s, "Format"] == "mtx"
    assert by.loc["71", "Group"] == "PaC"
    assert by.loc["77", "Group"] == "Control"


@pytest.mark.asyncio
async def test_prepare_dataset_reconciles_numeric_labels_end_to_end(session_id):
    """prepare_dataset on a numeric-label table repoints it without duplicating."""
    wd = await workdir(session_id)
    geo_root = wd / "geo" / "GSE267209"
    paths = {
        s: _mtx_sample(geo_root / s) for s in ("71", "77")
    }
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tFormat\tGroup\n"
        f"71\t{URL}\tGEO archive (10x h5)\tPaC\n"
        f"77\t{URL}\tGEO archive (10x h5)\tControl\n"
    )
    assert pd.read_csv(table, sep="\t")["Sample"].dtype.kind == "i"

    result = await pd_mod.prepare_dataset(path="GSE267209", session_id=session_id)

    assert result["status"] == "success"
    assert result["prepared"] is False
    assert result["repointed"] == 2
    assert result["samples"] == ["71", "77"]

    df = _read_str_table(table)
    assert df["Sample"].tolist() == ["71", "77"]
    by = df.set_index("Sample")
    for s in ("71", "77"):
        assert by.loc[s, "RNAData"] == paths[s]
        assert by.loc[s, "Format"] == "mtx"
    assert by.loc["71", "Group"] == "PaC"
    assert by.loc["77", "Group"] == "Control"


@pytest.mark.asyncio
async def test_prepare_dataset_no_path_reconciles_numeric_labels(session_id):
    """The no-path prepare (table's GEO URL) also reconciles numeric labels."""
    wd = await workdir(session_id)
    geo_root = wd / "geo" / "GSE267209"
    paths = {s: _mtx_sample(geo_root / s) for s in ("71", "77")}
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tFormat\tGroup\n"
        f"71\t{URL}\tGEO archive (10x h5)\tPaC\n"
        f"77\t{URL}\tGEO archive (10x h5)\tControl\n"
    )

    result = await pd_mod.prepare_dataset(session_id=session_id)

    assert result["status"] == "success"
    assert result["repointed"] == 2
    df = _read_str_table(table)
    assert df["Sample"].tolist() == ["71", "77"]
    by = df.set_index("Sample")
    assert by.loc["71", "RNAData"] == paths["71"]
    assert by.loc["77", "RNAData"] == paths["77"]
    assert by.loc["71", "Group"] == "PaC"
    assert by.loc["77", "Group"] == "Control"


# ---------------------------------------------------------------------------
# edit_sampletable: group assignments and clinical-file key matching
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_edit_sampletable_group_assignments_numeric_labels(session_id):
    """GSE267209: string dict keys must match numeric-looking sample labels."""
    samples = [str(s) for s in range(71, 79)]
    groups = {s: ("PaC" if i < 5 else "Control") for i, s in enumerate(samples)}
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tFormat\n"
        + "".join(f"{s}\t/geo/{s}\tmtx\n" for s in samples)
    )
    assert pd.read_csv(table, sep="\t")["Sample"].dtype.kind == "i"

    result = await mcp_main.edit_sampletable(
        group_assignments=groups, session_id=session_id
    )

    assert "error" not in result
    assert result["message"] == "Clinical info added successfully."
    assert result["group_counts"] == {"PaC": 5, "Control": 3}
    assert "Group" in result["columns"]
    assert all(isinstance(row["Sample"], str) for row in result["preview"])

    df = _read_str_table(table)
    assert len(df) == 8
    assert df["Sample"].tolist() == samples
    assert df.set_index("Sample")["Group"].to_dict() == groups
    by = df.set_index("Sample")
    for s in samples:
        assert by.loc[s, "RNAData"] == f"/geo/{s}"
        assert by.loc[s, "Format"] == "mtx"


@pytest.mark.asyncio
async def test_edit_sampletable_group_assignments_unmatched_key_error(session_id):
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\n"
        "71\t/p/71\n"
        "77\t/p/77\n"
    )

    result = await mcp_main.edit_sampletable(
        group_assignments={"71": "PaC", "77": "Control", "99": "Other"},
        session_id=session_id,
    )

    assert result == {
        "error": (
            "Some samples in group_assignments not found in sample table: "
            "['99']"
        )
    }


@pytest.mark.asyncio
async def test_edit_sampletable_group_assignments_numeric_dict_keys(session_id):
    """Direct callers may pass int keys; canonical keys still match."""
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\n"
        "71\t/p/71\n"
        "77\t/p/77\n"
    )

    result = await mcp_main.edit_sampletable(
        group_assignments={71: "PaC", 77: "Control"},
        session_id=session_id,
    )

    assert "error" not in result
    assert result["group_counts"] == {"PaC": 1, "Control": 1}
    df = _read_str_table(table)
    assert df.set_index("Sample")["Group"].to_dict() == {
        "71": "PaC", "77": "Control",
    }


@pytest.mark.asyncio
async def test_edit_sampletable_group_assignments_leading_zero_labels(session_id):
    """Leading zeros are preserved as distinct sample labels, not coerced."""
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\n"
        "02\t/p/02\n"
        "2\t/p/2\n"
        "10\t/p/10\n"
    )
    assert pd.read_csv(table, sep="\t")["Sample"].tolist() == [2, 2, 10]

    result = await mcp_main.edit_sampletable(
        group_assignments={"02": "B", "2": "C", "10": "A"},
        session_id=session_id,
    )

    assert "error" not in result
    assert result["group_counts"] == {"A": 1, "B": 1, "C": 1}
    df = _read_str_table(table)
    assert df["Sample"].tolist() == ["02", "2", "10"]
    assert df.set_index("Sample")["Group"].to_dict() == {
        "02": "B", "2": "C", "10": "A",
    }


@pytest.mark.asyncio
async def test_edit_sampletable_group_assignments_mixed_and_blank_sample(session_id):
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\n"
        "71\t/p/71\n"
        "S2\t/p/S2\n"
        "\t/p/orphan\n"
    )

    result = await mcp_main.edit_sampletable(
        group_assignments={"71": "PaC", "S2": "Control"},
        session_id=session_id,
    )

    assert "error" not in result
    assert result["group_counts"] == {"PaC": 1, "Control": 1}
    df = _read_str_table(table)
    assert len(df) == 3
    assert df["Sample"].tolist()[:2] == ["71", "S2"]
    assert pd.isna(df.loc[2, "Sample"])
    assert df.loc[0, "Group"] == "PaC"
    assert df.loc[1, "Group"] == "Control"
    # A blank Sample row must not be assigned a group.
    assert pd.isna(df.loc[2, "Group"])
    assert df.loc[2, "RNAData"] == "/p/orphan"

    # A blank assignment key cannot match the blank Sample row either.
    bad = await mcp_main.edit_sampletable(
        group_assignments={"": "X", "71": "PaC", "S2": "Control"},
        session_id=session_id,
    )
    assert bad == {
        "error": (
            "Some samples in group_assignments not found in sample table: ['']"
        )
    }


@pytest.mark.asyncio
async def test_edit_sampletable_clinical_file_numeric_labels(session_id, tmp_path):
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tFormat\n"
        "71\t/p/71\tmtx\n"
        "77\t/p/77\tmtx\n"
    )
    assert pd.read_csv(table, sep="\t")["Sample"].dtype.kind == "i"
    clinical = tmp_path / "clinical.tsv"
    clinical.write_text(
        "Sample\tGroup\tAge\n"
        "71\tPaC\t65\n"
        "77\tControl\t72\n"
    )

    result = await mcp_main.edit_sampletable(
        clinical_file=str(clinical), session_id=session_id
    )

    assert "error" not in result
    assert result["group_counts"] == {"PaC": 1, "Control": 1}
    df = _read_str_table(table)
    assert len(df) == 2
    assert df["Sample"].tolist() == ["71", "77"]
    assert not df["Sample"].duplicated().any()
    by = df.set_index("Sample")
    assert by.loc["71", "Group"] == "PaC"
    assert by.loc["77", "Group"] == "Control"
    assert by.loc["71", "Age"] == 65
    assert by.loc["77", "Age"] == 72
    assert by.loc["71", "RNAData"] == "/p/71"
    assert by.loc["77", "RNAData"] == "/p/77"
    assert by.loc["71", "Format"] == "mtx"
    assert by.loc["77", "Format"] == "mtx"


@pytest.mark.asyncio
async def test_edit_sampletable_clinical_file_mixed_labels(session_id, tmp_path):
    """A clinical file read with numeric Sample must still match mixed labels."""
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\tFormat\n"
        "71\t/p/71\tmtx\n"
        "S2\t/p/S2\tmtx\n"
        "77\t/p/77\tmtx\n"
    )
    assert pd.read_csv(table, sep="\t")["Sample"].dtype.kind != "i"
    clinical = tmp_path / "clinical.tsv"
    clinical.write_text(
        "Sample\tGroup\tAge\n"
        "71\tPaC\t65\n"
        "77\tControl\t72\n"
    )
    # pandas reads the all-numeric clinical Sample column as int64.
    assert pd.read_csv(clinical, sep="\t")["Sample"].dtype.kind == "i"

    result = await mcp_main.edit_sampletable(
        clinical_file=str(clinical), session_id=session_id
    )

    assert "error" not in result
    df = _read_str_table(table)
    assert len(df) == 3
    assert not df["Sample"].duplicated().any()
    assert df["Sample"].tolist() == ["71", "S2", "77"]
    by = df.set_index("Sample")
    assert by.loc["71", "Group"] == "PaC"
    assert by.loc["77", "Group"] == "Control"
    assert pd.isna(by.loc["S2", "Group"])
    assert by.loc["71", "Age"] == 65
    assert by.loc["77", "Age"] == 72
    assert pd.isna(by.loc["S2", "Age"])
    for s in ("71", "S2", "77"):
        assert by.loc[s, "RNAData"] == f"/p/{s}"
        assert by.loc[s, "Format"] == "mtx"


@pytest.mark.asyncio
async def test_edit_sampletable_clinical_file_preserves_leading_zeros_and_blank(
    session_id, tmp_path
):
    table = await samples_table_path(session_id)
    table.write_text(
        "Sample\tRNAData\n"
        "02\t/p/02\n"
        "2\t/p/2\n"
        "\t/p/orphan\n"
    )
    clinical = tmp_path / "clinical.tsv"
    clinical.write_text(
        "Sample\tGroup\tAge\n"
        "02\tB\t10\n"
        "2\tC\t20\n"
        "\tOrphan\t99\n"
    )

    result = await mcp_main.edit_sampletable(
        clinical_file=str(clinical), session_id=session_id
    )

    assert "error" not in result
    assert result["group_counts"] == {"B": 1, "C": 1}
    df = _read_str_table(table)
    assert len(df) == 3  # table rows only; clinical blank row must not add/match
    assert df["Sample"].tolist()[:2] == ["02", "2"]
    assert pd.isna(df.loc[2, "Sample"])
    assert df.loc[0, "Group"] == "B"
    assert df.loc[1, "Group"] == "C"
    assert df.loc[0, "Age"] == 10
    assert df.loc[1, "Age"] == 20
    # The blank Sample table row is not matched by the blank clinical row.
    assert pd.isna(df.loc[2, "Group"])
    assert pd.isna(df.loc[2, "Age"])
    assert df.loc[2, "RNAData"] == "/p/orphan"
