"""Tests for the GEO discovery/preparation helpers and the two tools.

All offline: network functions are monkeypatched, and the 10x h5 checks use the
local fixture at ``/tmp/geotest`` instead of downloading.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest

from src.mcp_server import discover_dataset as dd
from src.mcp_server import geo
from src.mcp_server import prepare_dataset as pd_mod
from src.mcp_server.utils import samples_table_path, workdir, write_samples_table

LOCAL_H5 = Path("/tmp/geotest/GSE356151_Foxd3_WT_filtered_feature_bc_matrix.h5")

GSE_SUPPL = [
    {"name": f"GSE356151_Foxd3_{x}_filtered_feature_bc_matrix.h5", "bytes": 2400000}
    for x in ("WT", "HET", "HOM")
] + [
    {"name": f"GSE356151_Foxd3_{x}_aggregation.csv.gz", "bytes": 500000}
    for x in ("WT", "HET", "HOM")
]

META = {
    "title": "Test series",
    "summary": "scRNA-seq",
    "organism": "Mus musculus",
    "n_samples": 3,
    "pubmed_ids": [],
    "submission_date": "2025-01-01",
    "url": "https://example.com",
}


def _write(d: Path, name: str, content: bytes = b"") -> Path:
    p = d / name
    p.write_bytes(content)
    return p


def _fake_download(dest, url):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(LOCAL_H5, dest)
    return dest


# -- network resilience -------------------------------------------------------


def test_get_text_retries_a_transient_403(monkeypatch):
    """NCBI answers a burst with 403; the same URL succeeds moments later.

    Measured against the real host: 1 in 4 rounds of eutils-then-suppl returned
    403, so a single attempt makes a working GEO series fail intermittently.
    """
    import httpx

    calls = {"n": 0}

    class _Resp:
        def __init__(self, code):
            self.status_code = code
            self.text = "ok"
            self.request = httpx.Request("GET", "https://example.test/")

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"{self.status_code}", request=self.request, response=self
                )

    def fake_get(url, **kwargs):
        calls["n"] += 1
        return _Resp(403 if calls["n"] == 1 else 200)

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    assert geo._get_text("https://example.test/") == "ok"
    assert calls["n"] == 2, "a 403 must be retried, not raised"


def test_get_text_does_not_retry_a_404(monkeypatch):
    """A missing page is a real answer — retrying it only wastes time."""
    import httpx

    calls = {"n": 0}

    class _Resp:
        status_code = 404
        text = ""
        request = httpx.Request("GET", "https://example.test/")

        def raise_for_status(self):
            raise httpx.HTTPStatusError(
                "404", request=self.request, response=self
            )

    def fake_get(url, **kwargs):
        calls["n"] += 1
        return _Resp()

    monkeypatch.setattr(httpx, "get", fake_get)

    with pytest.raises(httpx.HTTPStatusError):
        geo._get_text("https://example.test/")
    assert calls["n"] == 1, "a 404 must fail immediately"


def test_download_removes_a_partial_file_before_retrying(tmp_path, monkeypatch):
    """A truncated .h5 still opens, so a failed attempt must not leave one."""
    import httpx

    dest = tmp_path / "out.h5"
    state = {"n": 0}

    class _Ctx:
        def __init__(self, code):
            self.status_code = code
            self.request = httpx.Request("GET", "https://example.test/x")
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"{self.status_code}", request=self.request, response=self
                )

        def iter_bytes(self, chunk_size=0):
            yield b"partial"

    def fake_stream(*a, **k):
        state["n"] += 1
        if state["n"] == 1:
            # write something, then fail the way a dropped connection does
            dest.write_bytes(b"truncated")
            raise httpx.ReadTimeout("timed out")
        return _Ctx(200)

    monkeypatch.setattr(httpx, "stream", fake_stream)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    out = geo.download_to(dest, "https://example.test/x")
    assert out.read_bytes() == b"partial"
    assert state["n"] == 2


class _StreamResp:
    """Minimal stand-in for ``httpx.Response`` inside ``httpx.stream``."""

    def __init__(self, body: bytes, content_length: int | None):
        import httpx

        self.status_code = 200
        self.request = httpx.Request("GET", "https://example.test/x")
        self.headers = (
            {} if content_length is None else {"content-length": str(content_length)}
        )
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_bytes(self, chunk_size=0):
        yield self._body


def test_download_rejects_a_body_shorter_than_content_length(tmp_path, monkeypatch):
    """A truncated transfer must fail, not return a file that still opens.

    Measured on GSE350921: 238 MB of a 1.2 GB tar was stored as success.
    """
    import httpx

    dest = tmp_path / "GSE350921_RAW.tar"
    monkeypatch.setattr(
        httpx, "stream", lambda *a, **k: _StreamResp(b"short", 10)
    )
    monkeypatch.setattr("time.sleep", lambda _s: None)

    with pytest.raises(httpx.TransportError):
        geo.download_to(dest, "https://example.test/x")
    assert not dest.exists(), "a truncated download must not be left behind"


def test_download_returns_a_complete_response(tmp_path, monkeypatch):
    import httpx

    dest = tmp_path / "out.h5"
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: _StreamResp(b"hello", 5))

    out = geo.download_to(dest, "https://example.test/x")
    assert out.read_bytes() == b"hello"


# -- archive-only series (GEO publishes one *_RAW.tar) -----------------------


def test_classify_files_treats_an_archive_as_potentially_loadable():
    """A ``*_RAW.tar`` normally holds per-GSM matrices, so it is not "other".

    Measured on GSE350921: the series publishes only GSE350921_RAW.tar (1.1 GB)
    plus filelist.txt, and the tar contains 28 samples x 3 mtx files.
    """
    cls = geo.classify_files(
        [
            {"name": "GSE350921_RAW.tar", "bytes": 1226844160},
            {"name": "filelist.txt", "bytes": 100},
        ]
    )
    assert cls["loadable"] is True
    assert cls["archive"] == ["GSE350921_RAW.tar"]


def test_group_archive_samples_keys_on_the_gsm():
    """``GSM10124511_A1Cr_matrix.mtx.gz`` -> sample ``A1Cr``, one group per GSM.

    The descriptive part may contain underscores, so the GSM id is the key, not
    a split on the first underscore.
    """
    members = [
        {"name": "GSM10124511_A1Cr_barcodes.tsv.gz", "bytes": 20},
        {"name": "GSM10124511_A1Cr_genes.tsv.gz", "bytes": 290},
        {"name": "GSM10124511_A1Cr_matrix.mtx.gz", "bytes": 49000000},
        {"name": "GSM10124512_A1Vr_matrix.mtx.gz", "bytes": 57000000},
        {"name": "filelist.txt", "bytes": 100},
    ]
    grouped = geo.group_archive_samples(members, "GSE350921")
    assert [g["sample"] for g in grouped] == ["A1Cr", "A1Vr"]
    assert [g["gsm"] for g in grouped] == ["GSM10124511", "GSM10124512"]
    assert len(grouped[0]["files"]) == 3
    # A non-matrix member never becomes a sample.
    assert all("filelist.txt" not in g["files"] for g in grouped)


def test_extract_tar_members_only_takes_what_was_asked(tmp_path):
    """Extraction names the files it was given and refuses to escape ``dest``."""
    import tarfile

    src = tmp_path / "x.tar"
    payload = tmp_path / "payload"
    payload.mkdir()
    (payload / "GSM1_s1_matrix.mtx.gz").write_bytes(b"matrix")
    (payload / "GSM1_s1_barcodes.tsv.gz").write_bytes(b"bc")
    (payload / "GSM1_s1_genes.tsv.gz").write_bytes(b"genes")
    (payload / "unrelated.txt").write_text("noise")
    with tarfile.open(src, "w") as tf:
        for f in payload.iterdir():
            tf.add(f, arcname=f.name)

    dest = tmp_path / "out"
    written = geo.extract_tar_members(
        src,
        dest,
        ["GSM1_s1_matrix.mtx.gz", "GSM1_s1_barcodes.tsv.gz", "GSM1_s1_genes.tsv.gz"],
    )
    assert sorted(p.name for p in written) == [
        "GSM1_s1_barcodes.tsv.gz",
        "GSM1_s1_genes.tsv.gz",
        "GSM1_s1_matrix.mtx.gz",
    ]
    assert not (dest / "unrelated.txt").exists()


def test_gsm_prefixed_files_are_already_loadable(tmp_path):
    """The loader's mtx fallback accepts GSM-prefixed names, so canonicalising
    is an optimisation, not a requirement.

    `.load_expression_data` symlinks ``*barcodes.tsv.gz``, ``*{genes,features}.tsv.gz``
    and ``*matrix.mtx.gz`` into a temp dir when ``Read10X(data.dir=)`` fails, so
    a directory straight out of a GEO archive is loadable as-is. This test pins
    that fact — the archive path relies on it if canonicalising ever breaks.
    """
    import tarfile

    payload = tmp_path / "p"
    payload.mkdir()
    for name, body in (
        ("GSM1_s1_matrix.mtx.gz", b"m"),
        ("GSM1_s1_barcodes.tsv.gz", b"b"),
        ("GSM1_s1_genes.tsv.gz", b"g"),
    ):
        (payload / name).write_bytes(body)
    src = tmp_path / "a.tar"
    with tarfile.open(src, "w") as tf:
        for f in payload.iterdir():
            tf.add(f, arcname=f.name)

    dest = tmp_path / "sample"
    geo.extract_tar_members(src, dest, [p.name for p in payload.iterdir()])
    assert geo.is_directly_loadable(str(dest)) is True

    pd_mod._canonicalise_mtx(dest, "s1")
    assert geo.is_directly_loadable(str(dest)) is True
    assert (dest / "matrix.mtx.gz").exists()
    assert (dest / "features.tsv.gz").exists()


# -- discover_dataset GEO branch ---------------------------------------------



def test_parse_accession():
    assert geo.parse_accession("gse356151") == "GSE356151"
    assert geo.parse_accession(" GSE356151 ") == "GSE356151"
    assert geo.parse_accession("/data/GSE356151") is None
    assert geo.parse_accession("./workdir/prepared-data") is None
    assert geo.parse_accession(None) is None


def test_group_samples_real_series():
    samples = geo.group_samples([f["name"] for f in GSE_SUPPL], "GSE356151")
    assert sorted(s["sample"] for s in samples) == ["HET", "HOM", "WT"]
    for s in samples:
        assert len(s["files"]) == 1
        assert s["files"][0].endswith("_filtered_feature_bc_matrix.h5")


def test_group_samples_collision_keeps_full_stems():
    files = [
        "GSE123_A_filtered_feature_bc_matrix.h5",
        "GSE123_A.h5",
    ]
    samples = geo.group_samples(files, "GSE123")
    assert sorted(s["sample"] for s in samples) == ["A", "A_filtered_feature_bc_matrix"]


def test_classify_files():
    h5 = [f for f in GSE_SUPPL if f["name"].endswith(".h5")]
    assert geo.classify_files(h5)["loadable"] is True

    csv = [f for f in GSE_SUPPL if f["name"].endswith(".csv.gz")]
    assert geo.classify_files(csv)["loadable"] is False
    assert geo.classify_files(csv)["other"] == [f["name"] for f in csv]


# -- is_directly_loadable (one case per loader branch) ------------------------


def test_is_directly_loadable_loom_file(tmp_path):
    loom = tmp_path / "sample.loom"
    loom.write_bytes(b"")
    assert geo.is_directly_loadable(str(loom)) is True


def test_is_directly_loadable_10x_h5_file():
    if not LOCAL_H5.exists():
        pytest.skip("local 10x h5 fixture missing")
    assert geo.is_directly_loadable(str(LOCAL_H5)) is True


def test_is_directly_loadable_mtx_triplet_plain(tmp_path):
    d = tmp_path / "sample"
    d.mkdir()
    _write(d, "matrix.mtx")
    _write(d, "barcodes.tsv")
    _write(d, "features.tsv")
    assert geo.is_directly_loadable(str(d)) is True


def test_is_directly_loadable_mtx_triplet_prefixed(tmp_path):
    d = tmp_path / "sample"
    d.mkdir()
    _write(d, "GSM1_matrix.mtx.gz")
    _write(d, "GSM1_barcodes.tsv.gz")
    _write(d, "GSM1_features.tsv.gz")
    assert geo.is_directly_loadable(str(d)) is True


def test_is_directly_loadable_parsebio(tmp_path):
    d = tmp_path / "sample"
    d.mkdir()
    _write(d, "all_genes.csv")
    _write(d, "cell_metadata.csv")
    _write(d, "count_matrix.mtx")
    assert geo.is_directly_loadable(str(d)) is True


def test_is_directly_loadable_hive(tmp_path):
    d = tmp_path / "sample"
    d.mkdir()
    _write(d, "S1_TCM.tsv.gz")
    _write(d, "S1_ReadsQC.tsv")
    assert geo.is_directly_loadable(str(d)) is True


def test_is_directly_loadable_h5_in_dir_is_false(tmp_path):
    d = tmp_path / "sample"
    d.mkdir()
    _write(d, "GSM1_filtered_feature_bc_matrix.h5")
    assert geo.is_directly_loadable(str(d)) is False


def test_is_directly_loadable_missing_path(tmp_path):
    assert geo.is_directly_loadable(str(tmp_path / "nope")) is False


# -- discover_dataset GEO branch ----------------------------------------------


@pytest.mark.asyncio
async def test_discover_geo_writes_samples(session_id, monkeypatch):
    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(geo, "series_sample_metadata", lambda acc: [])

    result = await dd.discover_dataset(path="GSE356151", session_id=session_id)

    assert "error" not in result
    assert result["accession"] == "GSE356151"
    assert result["title"] == "Test series"
    assert sorted(result["samples"]) == ["HET", "HOM", "WT"]
    assert result["format_counts"] == {"GEO 10x h5": 3}

    table = await samples_table_path(session_id)
    df = pd.read_csv(table, sep="\t")
    by = df.set_index("Sample")
    for s in ("WT", "HET", "HOM"):
        url = geo.suppl_url(
            "GSE356151", f"GSE356151_Foxd3_{s}_filtered_feature_bc_matrix.h5"
        )
        assert by.loc[s, "RNAData"] == url
        assert by.loc[s, "Format"] == "GEO 10x h5"


@pytest.mark.asyncio
async def test_discover_geo_merge_preserves_columns(session_id, monkeypatch):
    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(geo, "series_sample_metadata", lambda acc: [])

    await dd.discover_dataset(path="GSE356151", session_id=session_id)

    table = await samples_table_path(session_id)
    df = pd.read_csv(table, sep="\t")
    df["Group"] = df["Sample"].map({"WT": "A", "HET": "B", "HOM": "C"})
    await write_samples_table(df, session_id)

    second = await dd.discover_dataset(path="GSE356151", session_id=session_id)
    assert "Group" in second["preserved_columns"]
    assert second["added_samples"] == []
    assert second["dropped_samples"] == []

    merged = pd.read_csv(await samples_table_path(session_id), sep="\t")
    assert merged.set_index("Sample").loc["WT", "Group"] == "A"


@pytest.mark.asyncio
async def test_discover_geo_network_error(session_id, monkeypatch):
    def boom(acc):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(geo, "series_metadata", boom)
    result = await dd.discover_dataset(path="GSE999", session_id=session_id)
    assert "error" in result
    assert "GSE999" in result["error"]


GSE350921_SERIES_TEXT = """\
^SERIES = GSE350921
!Series_title = Test GEO series
!Series_sample_id = GSM10124511
!Series_sample_id = GSM10124512
"""

GSE350921_SAMPLE_TEXT = {
    "GSM10124511": """\
^SAMPLE = GSM10124511
!Sample_title = A1Cr
!Sample_characteristics_ch1 = group: Sporadic AD
!Sample_characteristics_ch1 = age: 65
""",
    "GSM10124512": """\
^SAMPLE = GSM10124512
!Sample_title = A1Vr
!Sample_characteristics_ch1 = group: Control
""",
}


def test_series_sample_metadata_reads_group_characteristics(monkeypatch):
    """GEO's per-GSM text record, recorded from GSE350921-style responses."""

    def fake_get_text(url):
        for gsm, text in GSE350921_SAMPLE_TEXT.items():
            if f"acc={gsm}" in url:
                return text
        return GSE350921_SERIES_TEXT

    monkeypatch.setattr(geo, "_get_text", fake_get_text)
    geo.series_sample_metadata.cache_clear()
    try:
        meta = geo.series_sample_metadata("GSE350921")
    finally:
        geo.series_sample_metadata.cache_clear()

    assert {r["gsm"]: r["characteristics"]["group"] for r in meta} == {
        "GSM10124511": "Sporadic AD",
        "GSM10124512": "Control",
    }
    assert [r["title"] for r in meta] == ["A1Cr", "A1Vr"]
    assert meta[0]["characteristics"]["age"] == "65"


@pytest.mark.asyncio
async def test_discover_geo_populates_group_column(session_id, monkeypatch):
    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(
        geo,
        "series_sample_metadata",
        lambda acc: [
            {"gsm": "GSM1", "title": "WT", "characteristics": {"group": "A"}},
            {"gsm": "GSM2", "title": "HET", "characteristics": {"group": "B"}},
            {"gsm": "GSM3", "title": "HOM", "characteristics": {"group": "C"}},
        ],
    )

    await dd.discover_dataset(path="GSE356151", session_id=session_id)

    df = pd.read_csv(await samples_table_path(session_id), sep="\t")
    assert list(df.columns) == ["Sample", "RNAData", "Format", "Group"]
    assert sorted(df["Group"]) == ["A", "B", "C"]


@pytest.mark.asyncio
async def test_discover_geo_without_group_characteristic_has_no_group_column(
    session_id, monkeypatch
):
    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(
        geo,
        "series_sample_metadata",
        lambda acc: [
            {"gsm": "GSM1", "title": "WT", "characteristics": {"age": "3"}},
        ],
    )

    await dd.discover_dataset(path="GSE356151", session_id=session_id)

    df = pd.read_csv(await samples_table_path(session_id), sep="\t")
    assert "Group" not in df.columns


# -- prepare_dataset ----------------------------------------------------------


@pytest.mark.asyncio
async def test_prepare_pass_through(session_id, tmp_path):
    root = tmp_path / "prepared-data"
    for name in ("C1", "C2"):
        d = root / name
        d.mkdir(parents=True)
        _write(d, "matrix.mtx.gz")
        _write(d, "barcodes.tsv.gz")
        _write(d, "features.tsv.gz")

    table = await samples_table_path(session_id)
    df = pd.DataFrame([
        {"Sample": "C1", "RNAData": str(root / "C1"), "Format": "10X", "Group": "A"}
    ])
    await write_samples_table(df, session_id)

    result = await pd_mod.prepare_dataset(path=str(root), session_id=session_id)

    assert result["status"] == "success"
    assert result["prepared"] is False
    assert result["dataset_path"] == str(root)
    assert {a["action"] for a in result["actions"]} == {"passed_through"}

    by = pd.read_csv(table, sep="\t").set_index("Sample")
    assert sorted(by.index) == ["C1", "C2"]
    for name in ("C1", "C2"):
        assert by.loc[name, "RNAData"] == str(root / name)
        assert by.loc[name, "Format"] == "mtx"
        assert geo.is_directly_loadable(by.loc[name, "RNAData"])
    assert by.loc["C1", "Group"] == "A"


@pytest.mark.asyncio
async def test_pass_through_repoints_geo_archive_urls(session_id, tmp_path):
    """A prepared layout on disk must replace GEO archive URLs in RNAData.

    Discovery can run again after a prepare and rewrite RNAData back to the
    archive URL. Passing the prepared directory through used to return success
    without touching samples.tsv, so the next `load_seurat` read URLs.
    """
    root = tmp_path / "GSE350921"
    rows = [
        {"Sample": "A1Cr", "Group": "Sporadic AD", "Age": 65},
        {"Sample": "A1Vr", "Group": "Control", "Age": 72},
    ]
    for row in rows:
        d = root / row["Sample"]
        d.mkdir(parents=True)
        _write(d, "matrix.mtx.gz")
        _write(d, "barcodes.tsv.gz")
        _write(d, "features.tsv.gz")

    url = (
        "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE350nnn/GSE350921/"
        "suppl/GSE350921_RAW.tar"
    )
    await write_samples_table(
        pd.DataFrame([
            {"RNAData": url, "Format": "GEO archive (mtx)", **row} for row in rows
        ]),
        session_id,
    )

    result = await pd_mod.prepare_dataset(path=str(root), session_id=session_id)
    assert result["status"] == "success"
    assert result["prepared"] is False

    df = pd.read_csv(await samples_table_path(session_id), sep="\t")
    by = df.set_index("Sample")
    for row in rows:
        s = row["Sample"]
        assert by.loc[s, "RNAData"] == str(root / s)
        assert by.loc[s, "Format"] == "mtx"
        assert by.loc[s, "Group"] == row["Group"]
        assert by.loc[s, "Age"] == row["Age"]
        assert geo.is_directly_loadable(by.loc[s, "RNAData"])


@pytest.mark.asyncio
async def test_pass_through_single_file_rewrites_all_rows(session_id, tmp_path):
    """A single loadable file is the RNAData for every sample in the table."""
    if not LOCAL_H5.exists():
        pytest.skip("local 10x h5 fixture missing")
    h5 = tmp_path / "merged.h5"
    shutil.copy(LOCAL_H5, h5)

    await write_samples_table(
        pd.DataFrame([
            {"Sample": "S1", "RNAData": "/old/S1", "Format": "10X", "Group": "A"},
            {"Sample": "S2", "RNAData": "/old/S2", "Format": "10X", "Group": "B"},
        ]),
        session_id,
    )

    result = await pd_mod.prepare_dataset(path=str(h5), session_id=session_id)
    assert result["status"] == "success"
    assert result["prepared"] is False

    df = pd.read_csv(await samples_table_path(session_id), sep="\t")
    by = df.set_index("Sample")
    assert list(by["RNAData"]) == [str(h5), str(h5)]
    assert list(by["Format"]) == ["10x h5", "10x h5"]
    assert list(by["Group"]) == ["A", "B"]
    assert all(geo.is_directly_loadable(v) for v in by["RNAData"])


@pytest.mark.asyncio
async def test_prepare_geo_flow(session_id, monkeypatch):
    if not LOCAL_H5.exists():
        pytest.skip("local 10x h5 fixture missing")
    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(geo, "series_sample_metadata", lambda acc: [])
    monkeypatch.setattr(geo, "download_to", _fake_download)

    await dd.discover_dataset(path="GSE356151", session_id=session_id)

    result = await pd_mod.prepare_dataset(path="GSE356151", session_id=session_id)
    assert result["status"] == "success"
    assert result["prepared"] is True

    wd = await workdir(session_id)
    geo_root = wd / "geo" / "GSE356151"
    for s in ("WT", "HET", "HOM"):
        h5 = geo_root / s / "filtered_feature_bc_matrix.h5"
        assert h5.exists()
        assert geo.is_directly_loadable(str(h5))

    table = await samples_table_path(session_id)
    df = pd.read_csv(table, sep="\t")
    by = df.set_index("Sample")
    for s in ("WT", "HET", "HOM"):
        assert by.loc[s, "RNAData"] == str(geo_root / s / "filtered_feature_bc_matrix.h5")
        assert by.loc[s, "Format"] == "10x h5"


@pytest.mark.asyncio
async def test_prepare_heals_a_suffixed_table(session_id, monkeypatch):
    """Preparing onto an already _x/_y-suffixed table collapses it, not grows it."""
    if not LOCAL_H5.exists():
        pytest.skip("local 10x h5 fixture missing")
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(geo, "download_to", _fake_download)

    await write_samples_table(
        pd.DataFrame([
            {"Sample": "WT", "RNAData": "/old/WT", "Format": "10X", "Group": "A",
             "RNAData_x": "/x/WT", "Format_x": "10X", "Group_x": None},
            {"Sample": "HET", "RNAData": "/old/HET", "Format": "10X", "Group": "B",
             "RNAData_x": "/x/HET", "Format_x": "10X", "Group_x": None},
            {"Sample": "HOM", "RNAData": "/old/HOM", "Format": "10X", "Group": "A",
             "RNAData_x": "/x/HOM", "Format_x": "10X", "Group_x": None},
        ]),
        session_id,
    )

    result = await pd_mod.prepare_dataset(path="GSE356151", session_id=session_id)
    assert result["status"] == "success"
    assert sorted(result["samples"]) == ["HET", "HOM", "WT"]

    df = pd.read_csv(await samples_table_path(session_id), sep="\t")
    assert list(df.columns) == ["Sample", "RNAData", "Format", "Group"]
    by = df.set_index("Sample")
    geo_root = (await workdir(session_id)) / "geo" / "GSE356151"
    for s, group in (("WT", "A"), ("HET", "B"), ("HOM", "A")):
        assert by.loc[s, "Group"] == group
        assert by.loc[s, "RNAData"] == str(
            geo_root / s / "filtered_feature_bc_matrix.h5"
        )
        assert by.loc[s, "Format"] == "10x h5"


@pytest.mark.asyncio
async def test_prepare_keeps_clinical_columns(session_id, monkeypatch):
    """Clinical columns added by edit_sampletable survive the prepare rewrite."""
    if not LOCAL_H5.exists():
        pytest.skip("local 10x h5 fixture missing")
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(geo, "download_to", _fake_download)

    base = {"RNAData": "/old", "Format": "10X", "Group": "A",
            "Age": 71, "Sex": "F", "APOE": "e4"}
    await write_samples_table(
        pd.DataFrame([
            {"Sample": s, **base, "Group_x": None, "RNAData_x": f"/x/{s}"}
            for s in ("WT", "HET", "HOM")
        ]),
        session_id,
    )

    result = await pd_mod.prepare_dataset(path="GSE356151", session_id=session_id)
    assert result["status"] == "success"

    by = pd.read_csv(await samples_table_path(session_id), sep="\t").set_index("Sample")
    for s in ("WT", "HET", "HOM"):
        assert by.loc[s, "Age"] == 71
        assert by.loc[s, "Sex"] == "F"
        assert by.loc[s, "APOE"] == "e4"
        assert by.loc[s, "Group"] == "A"
        assert "/geo/GSE356151/" in by.loc[s, "RNAData"]


@pytest.mark.asyncio
async def test_prepare_uses_table_rna_data_when_no_path(session_id, monkeypatch):
    if not LOCAL_H5.exists():
        pytest.skip("local 10x h5 fixture missing")
    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: GSE_SUPPL)
    monkeypatch.setattr(geo, "series_sample_metadata", lambda acc: [])
    monkeypatch.setattr(geo, "download_to", _fake_download)

    await dd.discover_dataset(path="GSE356151", session_id=session_id)

    result = await pd_mod.prepare_dataset(session_id=session_id)
    assert result["status"] == "success"
    assert result["prepared"] is True

    wd = await workdir(session_id)
    assert (wd / "geo" / "GSE356151" / "WT" / "filtered_feature_bc_matrix.h5").exists()


@pytest.mark.asyncio
async def test_prepare_missing_session_id(tmp_path):
    result = await pd_mod.prepare_dataset(path="GSE356151", session_id="")
    assert result == {"error": "session_id is required but was not provided."}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_archive_prepare_reports_its_samples(session_id, monkeypatch, tmp_path):
    """Archive mode must report the samples it prepared, not the empty list.

    The archive branch is entered *because* the top-level sample list is empty,
    so reporting `len(samples)` said "Prepared 0 sample(s)" after successfully
    preparing 28 — a result that reads as a failure.
    """
    import tarfile

    payload = tmp_path / "p"
    payload.mkdir()
    payload_names = []
    for sample in ("s1", "s2"):
        for role, body in (
            ("matrix.mtx.gz", b"m"),
            ("barcodes.tsv.gz", b"b"),
            ("genes.tsv.gz", b"g"),
        ):
            name = f"GSM0000000{sample[-1]}_{sample}_{role}"
            (payload / name).write_bytes(body)
            payload_names.append(name)
    tar = tmp_path / "GSE000000_RAW.tar"
    with tarfile.open(tar, "w") as tf:
        for f in payload.iterdir():
            tf.add(f, arcname=f.name)

    monkeypatch.setattr(
        pd_mod.geo,
        "list_suppl_files",
        lambda acc: [{"name": tar.name, "bytes": tar.stat().st_size}],
    )
    monkeypatch.setattr(pd_mod.geo, "group_samples", lambda files, acc: [])
    monkeypatch.setattr(
        pd_mod.geo,
        "group_archive_samples",
        lambda mem, acc: [
            {
                "sample": s,
                "gsm": f"GSM0000000{i}",
                "files": [n for n in payload_names if f"_{s}_" in n],
            }
            for i, s in enumerate(("s1", "s2"), start=1)
        ],
    )

    def fake_download(dest, url):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(tar, dest)
        return Path(dest)

    monkeypatch.setattr(pd_mod.geo, "download_to", fake_download)

    result = await pd_mod._prepare_geo("GSE000000", session_id, force=False)

    assert result["status"] == "success"
    assert result["samples"] == ["s1", "s2"]
    assert "2 sample(s)" in result["note"]


@pytest.mark.asyncio
async def test_prepare_unclassifiable_sample_errors(session_id, monkeypatch):
    # A sample with matrix + barcodes but no features cannot be prepared.
    suppl = [
        {"name": "GSE999_S1_matrix.mtx.gz", "bytes": 1000},
        {"name": "GSE999_S1_barcodes.tsv.gz", "bytes": 1000},
    ]
    monkeypatch.setattr(geo, "list_suppl_files", lambda acc: suppl)

    table = await samples_table_path(session_id)
    df = pd.DataFrame(
        [{
            "Sample": "S1",
            "RNAData": (
                "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE999nnn/GSE999/"
                "suppl/GSE999_S1_matrix.mtx.gz"
            ),
            "Format": "GEO mtx",
        }]
    )
    await write_samples_table(df, session_id)
    before = table.read_text()

    result = await pd_mod.prepare_dataset(path="GSE999", session_id=session_id)

    assert result["status"] == "error"
    assert "S1" in result["note"]
    assert table.read_text() == before


@pytest.mark.asyncio
async def test_prepare_repoints_prepared_geo_dirs(session_id, tmp_path):
    """prepare_dataset must repoint the table to data already under geo/<ACC>/<Sample>/.

    The GSE350921 failure: every sample dir was unpacked on disk, but
    ``samples.tsv`` still said ``RNAData = ...GSE350921_RAW.tar``. prepare_dataset
    must reconcile the table to what is on disk, and say so via ``repointed``.
    """
    geo_root = (await workdir(session_id)) / "geo" / "GSE350921"
    for sample in ("A1Cr", "A1Vr"):
        d = geo_root / sample
        d.mkdir(parents=True)
        _write(d, "matrix.mtx.gz")
        _write(d, "barcodes.tsv.gz")
        _write(d, "features.tsv.gz")

    url = (
        "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE350nnn/GSE350921/"
        "suppl/GSE350921_RAW.tar"
    )
    await write_samples_table(
        pd.DataFrame([
            {"Sample": "A1Cr", "RNAData": url, "Format": "GEO archive (mtx)",
             "Group": "Sporadic AD"},
            {"Sample": "A1Vr", "RNAData": url, "Format": "GEO archive (mtx)",
             "Group": "Control"},
        ]),
        session_id,
    )

    result = await pd_mod.prepare_dataset(path="GSE350921", session_id=session_id)

    assert result["status"] == "success"
    assert result["prepared"] is False
    assert result["repointed"] == 2

    by = pd.read_csv(await samples_table_path(session_id), sep="\t").set_index("Sample")
    for sample in ("A1Cr", "A1Vr"):
        assert by.loc[sample, "RNAData"] == str(geo_root / sample)
        assert by.loc[sample, "Format"] == "mtx"
        assert geo.is_directly_loadable(by.loc[sample, "RNAData"])
    assert by.loc["A1Cr", "Group"] == "Sporadic AD"


@pytest.mark.asyncio
async def test_prepare_repoints_via_url_path(session_id, tmp_path):
    """The URL argument form must reconcile the table too, not error out."""
    geo_root = (await workdir(session_id)) / "geo" / "GSE350921"
    d = geo_root / "A1Cr"
    d.mkdir(parents=True)
    _write(d, "matrix.mtx.gz")
    _write(d, "barcodes.tsv.gz")
    _write(d, "features.tsv.gz")

    url = (
        "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE350nnn/GSE350921/"
        "suppl/GSE350921_RAW.tar"
    )
    await write_samples_table(
        pd.DataFrame([
            {"Sample": "A1Cr", "RNAData": url, "Format": "GEO archive (mtx)"},
        ]),
        session_id,
    )

    result = await pd_mod.prepare_dataset(path=url, session_id=session_id)

    assert result["status"] == "success"
    assert result["repointed"] == 1
    by = pd.read_csv(await samples_table_path(session_id), sep="\t").set_index("Sample")
    assert by.loc["A1Cr", "RNAData"] == str(geo_root / "A1Cr")


@pytest.mark.asyncio
async def test_load_seurat_rejects_url_rna_data(session_id):
    """A URL in RNAData names the fix (prepare_dataset) instead of failing in R."""
    from src.mcp_server import seurat_qc

    url = (
        "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE350nnn/GSE350921/"
        "suppl/GSE350921_RAW.tar"
    )
    await write_samples_table(
        pd.DataFrame([
            {"Sample": "A1Cr", "RNAData": url, "Format": "GEO archive (mtx)"},
        ]),
        session_id,
    )

    result = await seurat_qc.load_seurat(session_id=session_id)

    assert result["status"] == "error"
    assert "prepare_dataset" in result["content"]
    assert "A1Cr" in result["content"]


# -- GEO *_RAW.tar archives holding 10x .h5 files ---------------------------


def _write_10x_h5(path: Path, root_group: str = "matrix") -> Path:
    """Write a minimal 10x-structured HDF5 file under ``root_group``."""
    import h5py
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as f:
        g = f.create_group(root_group)
        g.create_dataset("barcodes", data=np.array([b"AAAC", b"AAAG"]))
        g.create_dataset("data", data=np.array([1, 2], dtype=np.int32))
        g.create_dataset("shape", data=np.array([2, 1], dtype=np.int32))
    return path


def test_group_archive_samples_strips_10x_h5_role_suffixes():
    """10x h5 feature-bc variants strip cleanly, leaving the descriptive name."""
    assert geo._file_stem("GSM1_PBMC_1_filtered_feature_bc_matrix.h5", "") == "GSM1_PBMC_1"
    assert geo._file_stem("GSM1_PBMC_1_raw_feature_bc_matrix.h5", "") == "GSM1_PBMC_1"
    assert (
        geo._file_stem("GSM1_PBMC_1_filtered_gene_bc_matrices_h5.h5", "")
        == "GSM1_PBMC_1"
    )
    grouped = geo.group_archive_samples(
        [
            {"name": "GSM1_PBMC_1_feature_bc_matrix.h5", "bytes": 1},
            {"name": "GSM2_PBMC_2_feature_bc_matrix.h5", "bytes": 1},
        ],
        "GSE295129",
    )
    assert [g["sample"] for g in grouped] == ["PBMC_1", "PBMC_2"]


def test_is_10x_h5_supports_v3_and_v2_layouts(tmp_path):
    """CellRanger v3 (matrix/) and v2 (genome/) HDF5 layouts both qualify."""
    import h5py

    v3 = _write_10x_h5(tmp_path / "v3.h5", "matrix")
    v2 = _write_10x_h5(tmp_path / "v2.h5", "GRCh38")
    assert geo._is_10x_h5(str(v3)) is True
    assert geo._is_10x_h5(str(v2)) is True

    arbitrary = tmp_path / "arbitrary.h5"
    with h5py.File(arbitrary, "w") as f:
        f.create_dataset("values", data=[1, 2, 3])
    assert geo._is_10x_h5(str(arbitrary)) is False


@pytest.mark.asyncio
async def test_discover_geo_archive_marks_10x_h5_samples(session_id, monkeypatch):
    """An archive of per-GSM .h5 files is labelled as 10x h5, not mtx."""
    members = [
        {"name": "GSM1_PBMC_1_feature_bc_matrix.h5", "bytes": 1},
        {"name": "GSM2_PBMC_2_feature_bc_matrix.h5", "bytes": 1},
    ]
    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(
        geo, "list_suppl_files",
        lambda acc: [{"name": "GSE295129_RAW.tar", "bytes": 10}],
    )
    monkeypatch.setattr(geo, "series_sample_metadata", lambda acc: [])
    monkeypatch.setattr(geo, "remote_tar_members", lambda url: members)

    result = await dd.discover_dataset(path="GSE295129", session_id=session_id)

    assert "error" not in result
    assert result["format_counts"] == {"GEO archive (10x h5)": 2}
    df = pd.read_csv(await samples_table_path(session_id), sep="\t")
    assert sorted(df["Sample"]) == ["PBMC_1", "PBMC_2"]
    assert set(df["Format"]) == {"GEO archive (10x h5)"}


@pytest.mark.asyncio
async def test_prepare_and_reprepare_geo_tar_archive_with_10x_h5(
    session_id, monkeypatch, tmp_path
):
    """A *_RAW.tar of 10x .h5 files prepares to per-sample h5 paths and is idempotent."""
    import tarfile

    payload = tmp_path / "payload"
    payload.mkdir()
    for gsm, sample in (("GSM1", "PBMC_1"), ("GSM2", "PBMC_2")):
        _write_10x_h5(payload / f"{gsm}_{sample}_feature_bc_matrix.h5")

    tar = tmp_path / "GSE295129_RAW.tar"
    members = []
    with tarfile.open(tar, "w") as tf:
        for f in sorted(payload.iterdir()):
            tf.add(f, arcname=f.name)
            members.append({"name": f.name, "bytes": f.stat().st_size})

    monkeypatch.setattr(geo, "series_metadata", lambda acc: dict(META))
    monkeypatch.setattr(
        geo, "list_suppl_files",
        lambda acc: [{"name": tar.name, "bytes": tar.stat().st_size}],
    )
    monkeypatch.setattr(geo, "series_sample_metadata", lambda acc: [])
    monkeypatch.setattr(geo, "remote_tar_members", lambda url: members)

    def fake_download(dest, url):
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(tar, dest)
        return dest

    monkeypatch.setattr(geo, "download_to", fake_download)

    discovered = await dd.discover_dataset(path="GSE295129", session_id=session_id)
    assert discovered["format_counts"] == {"GEO archive (10x h5)": 2}

    result = await pd_mod.prepare_dataset(path="GSE295129", session_id=session_id)
    assert result["status"] == "success"
    assert result["prepared"] is True

    geo_root = (await workdir(session_id)) / "geo" / "GSE295129"
    for sample in ("PBMC_1", "PBMC_2"):
        h5 = geo_root / sample / "filtered_feature_bc_matrix.h5"
        assert h5.exists()
        assert geo.is_directly_loadable(str(h5))

    table = await samples_table_path(session_id)
    by = pd.read_csv(table, sep="\t").set_index("Sample")
    for sample in ("PBMC_1", "PBMC_2"):
        h5 = geo_root / sample / "filtered_feature_bc_matrix.h5"
        assert by.loc[sample, "RNAData"] == str(h5)
        assert by.loc[sample, "Format"] == "10x h5"

    # Idempotent re-call must not download or extract anything again.
    def fail_extract(*args, **kwargs):
        raise AssertionError("must not re-extract when samples are already prepared")

    monkeypatch.setattr(geo, "extract_tar_members", fail_extract)
    again = await pd_mod.prepare_dataset(
        path="GSE295129", session_id=session_id, force=False
    )
    assert again["status"] == "success"
    assert again["prepared"] is False

    # Archive-mode skip branch also passes prepared samples through.
    passed = await pd_mod._prepare_geo("GSE295129", session_id, force=False)
    assert passed["status"] == "success"
    assert {a["action"] for a in passed["actions"]} == {"passed_through"}
    for sample in ("PBMC_1", "PBMC_2"):
        h5 = geo_root / sample / "filtered_feature_bc_matrix.h5"
        assert {a["path"] for a in passed["actions"] if a["sample"] == sample} == {
            str(h5)
        }

    # The prepared root itself is recognised as a prepared layout (h5 in subdirs).
    layout = await pd_mod.prepare_dataset(path=str(geo_root), session_id=session_id)
    assert layout["status"] == "success"
    assert layout["prepared"] is False
    assert layout["dataset_path"] == str(geo_root)
    assert {a["action"] for a in layout["actions"]} == {"passed_through"}

    by = pd.read_csv(table, sep="\t").set_index("Sample")
    for sample in ("PBMC_1", "PBMC_2"):
        h5 = geo_root / sample / "filtered_feature_bc_matrix.h5"
        assert by.loc[sample, "RNAData"] == str(h5)
        assert by.loc[sample, "Format"] == "10x h5"
