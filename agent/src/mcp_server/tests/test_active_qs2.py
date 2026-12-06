"""Pure-Python regression tests for active Seurat qs2/sidecar resolution.

When ``subset_seurat_object`` writes ``seurat_object_subset.qs2`` and
``seurat_object_subset.json``, the full ``seurat_object.qs2`` remains untouched
on disk while the subset becomes the active object for status reporting,
downstream stages, daemon reloads, report assembly and literature context.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src.mcp_server import literature, main, seurat_prep, seurat_qc, utils
from src.mcp_server.utils import workdir


@pytest.fixture(scope="session", autouse=True)
def r_available():
    """Pure-Python suite: do not require Rscript or spawn R daemons."""
    yield


def _touch(path: Path, data: bytes | str, mtime: float) -> Path:
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data)
    os.utime(path, (mtime, mtime))
    return path


FULL_SIDECAR = {
    "stage": "prepared",
    "saved_at": "2026-12-05T10:00:00Z",
    "n_cells": 30927,
    "n_features": 25000,
    "reductions": ["pca"],
    "commands": ["LoadSeuratSamples", "PerformSeuratQC"],
    "has_clusters": False,
    "has_celltype": False,
    "n_celltypes": 0,
}

SUBSET_SIDECAR = {
    "stage": "subset",
    "saved_at": "2026-12-05T10:05:00Z",
    "n_cells": 9620,
    "n_features": 25000,
    "reductions": ["pca"],
    "commands": ["LoadSeuratSamples", "PerformSeuratQC", "SubsetSeuratObject"],
    "has_clusters": False,
    "has_celltype": False,
    "n_celltypes": 0,
}


# ---------------------------------------------------------------------------
# 1. Shared active-object resolver
# ---------------------------------------------------------------------------


def test_active_qs2_path_resolution(tmp_path):
    full = tmp_path / "seurat_object.qs2"
    sub = tmp_path / "seurat_object_subset.qs2"

    # Neither exists -> default full path.
    assert utils.active_qs2_path(tmp_path) == full

    # Only full exists -> full.
    _touch(full, b"full", 1000.0)
    assert utils.active_qs2_path(tmp_path) == full

    # Subset strictly newer than full -> subset.
    _touch(sub, b"sub", 2000.0)
    assert utils.active_qs2_path(tmp_path) == sub

    # Subset equal mtime to full -> subset.
    _touch(sub, b"sub", 1000.0)
    assert utils.active_qs2_path(tmp_path) == sub

    # Full strictly newer than subset -> full.
    _touch(full, b"full2", 3000.0)
    assert utils.active_qs2_path(tmp_path) == full

    # Only subset exists -> subset.
    full.unlink()
    assert utils.active_qs2_path(tmp_path) == sub


def test_active_sidecar_path_resolution(tmp_path):
    full_qs2 = tmp_path / "seurat_object.qs2"
    sub_qs2 = tmp_path / "seurat_object_subset.qs2"
    full_json = tmp_path / "seurat_object.json"
    sub_json = tmp_path / "seurat_object_subset.json"

    # Neither qs2 nor json -> default full json.
    assert utils.active_sidecar_path(tmp_path) == full_json

    # JSON-only fixtures (no .qs2 files present).
    _touch(full_json, json.dumps(FULL_SIDECAR), 1000.0)
    assert utils.active_sidecar_path(tmp_path) == full_json

    _touch(sub_json, json.dumps(SUBSET_SIDECAR), 2000.0)
    assert utils.active_sidecar_path(tmp_path) == sub_json

    _touch(sub_json, json.dumps(SUBSET_SIDECAR), 1000.0)
    assert utils.active_sidecar_path(tmp_path) == sub_json

    _touch(full_json, json.dumps(FULL_SIDECAR), 3000.0)
    assert utils.active_sidecar_path(tmp_path) == full_json

    full_json.unlink()
    assert utils.active_sidecar_path(tmp_path) == sub_json

    # When .qs2 files exist, sidecar follows active_qs2_path.
    _touch(full_qs2, b"full", 5000.0)
    _touch(sub_qs2, b"sub", 4000.0)
    assert utils.active_sidecar_path(tmp_path) == full_json

    _touch(sub_qs2, b"sub2", 6000.0)
    assert utils.active_sidecar_path(tmp_path) == sub_json


# ---------------------------------------------------------------------------
# 2. get_seurat_object_status
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_status_not_found_keeps_existing_message(session_id):
    result = await main.get_seurat_object_status(session_id=session_id)
    assert result["status"] == "not_found"
    assert "No seurat_object.qs2 for this session yet." in result["content"]


@pytest.mark.asyncio
async def test_status_reports_full_object_when_no_subset(session_id):
    wdir = await workdir(session_id)
    _touch(wdir / "seurat_object.qs2", b"x" * 2048, 1000.0)
    _touch(wdir / "seurat_object.json", json.dumps(FULL_SIDECAR), 1000.0)

    result = await main.get_seurat_object_status(session_id=session_id)

    assert result["status"] == "found"
    assert result["is_subset"] is False
    assert result["active_file"] == "seurat_object.qs2"
    assert result["n_cells"] == 30927
    assert result["n_features"] == 25000
    assert result["stage"] == "prepared"
    assert result["commands"] == ["LoadSeuratSamples", "PerformSeuratQC"]
    assert "seurat_object.qs2" in result["content"]
    assert "30,927" in result["content"]


@pytest.mark.asyncio
async def test_status_reports_subset_when_newer_than_full(session_id):
    wdir = await workdir(session_id)
    _touch(wdir / "seurat_object.qs2", b"x" * 4096, 1000.0)
    _touch(wdir / "seurat_object.json", json.dumps(FULL_SIDECAR), 1000.0)
    _touch(wdir / "seurat_object_subset.qs2", b"y" * 1024, 2000.0)
    _touch(wdir / "seurat_object_subset.json", json.dumps(SUBSET_SIDECAR), 2000.0)

    result = await main.get_seurat_object_status(session_id=session_id)

    assert result["status"] == "found"
    assert result["is_subset"] is True
    assert result["active_file"] == "seurat_object_subset.qs2"
    assert result["n_cells"] == 9620
    assert result["n_features"] == 25000
    assert result["stage"] == "subset"
    assert "SubsetSeuratObject" in result["commands"]
    assert "seurat_object_subset.qs2" in result["content"]
    assert "seurat_object.qs2" in result["content"]
    assert "9,620" in result["content"]


# ---------------------------------------------------------------------------
# 3. Downstream wiring: reports, literature, main.py, seurat_prep.py, seurat_qc.py
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_build_report_reads_subset_sidecar_when_newer(session_id):
    wdir = await workdir(session_id)
    _touch(wdir / "seurat_object.json", json.dumps(FULL_SIDECAR), 1000.0)
    _touch(wdir / "seurat_object_subset.json", json.dumps(SUBSET_SIDECAR), 2000.0)

    result = await main.build_report(session_id=session_id)

    assert result["status"] == "success"
    html = Path(result["content"]["report_path"]).read_text()
    assert "9620" in html
    assert "SubsetSeuratObject" in html
    assert "seurat_object_subset.json" in html
    assert "30927" not in html


@pytest.mark.asyncio
async def test_get_insight_context_reads_subset_sidecar_when_newer(session_id):
    wdir = await workdir(session_id)
    _touch(wdir / "seurat_object.json", json.dumps(FULL_SIDECAR), 1000.0)
    _touch(wdir / "seurat_object_subset.json", json.dumps(SUBSET_SIDECAR), 2000.0)

    result = await literature.get_insight_context(session_id=session_id)

    assert result["status"] == "success"
    sidecar = result["content"]["sidecar"]
    assert sidecar["available"] is True
    assert sidecar["source"] == "seurat_object_subset.json"
    assert sidecar["n_cells"] == 9620
    assert "SubsetSeuratObject" in sidecar["commands"]
    assert "seurat_object_subset.json" in result["content"]["available_artifacts"]


@pytest.mark.asyncio
async def test_main_tools_use_subset_qs2_when_active(session_id, monkeypatch):
    wdir = await workdir(session_id)
    full = _touch(wdir / "seurat_object.qs2", b"full", 1000.0)
    sub = _touch(wdir / "seurat_object_subset.qs2", b"sub", 2000.0)

    recorded: list[dict] = []

    async def fake_call_rfunction(rfunction, args, **kwargs):
        recorded.append({"rfunction": rfunction, "args": args, "setup": kwargs.get("setup", "")})
        if rfunction == "smartcyto_mutate_meta":
            return {"summary": {}, "active_idents": [], "commands": ["MutateSeuratMeta"]}
        if rfunction == "smartcyto_subset_seurat":
            return {
                "subset": True,
                "n_cells_before": 30927,
                "n_cells": 9620,
                "subset_file": str(sub),
                "commands": ["SubsetSeuratObject"],
            }
        return {"ok": True}

    monkeypatch.setattr(main, "call_rfunction", fake_call_rfunction)

    # call_seurat_function -> subset
    recorded.clear()
    res = await main.call_seurat_function(
        function_name="subset", params='{"idents": "A"}', session_id=session_id
    )
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]

    # run_r_code -> subset
    recorded.clear()
    res = await main.run_r_code(code="ncol(seurat_obj)", session_id=session_id)
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]

    # mutate_meta -> subset (both setup and args["qs2_file"])
    recorded.clear()
    res = await main.mutate_meta(mutaters='{"x": "1"}', session_id=session_id)
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert recorded[0]["args"]["qs2_file"] == str(sub)
    assert f"'{full}'" not in recorded[0]["setup"]

    # call_scplotter_function -> subset
    recorded.clear()
    res = await main.call_scplotter_function(
        function_name="CellDimPlot", params="{}", session_id=session_id
    )
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]

    # subset_seurat_object -> still draws from full object when present
    recorded.clear()
    res = await main.subset_seurat_object(
        session_id=session_id, n_per_sample=500, seed=1
    )
    assert res["status"] == "success"
    assert str(full) in recorded[0]["setup"]
    assert recorded[0]["args"]["qs2_file"] == str(full)


@pytest.mark.asyncio
async def test_seurat_prep_tools_use_subset_qs2_when_active(session_id, monkeypatch):
    wdir = await workdir(session_id)
    full = _touch(wdir / "seurat_object.qs2", b"full", 1000.0)
    sub = _touch(wdir / "seurat_object_subset.qs2", b"sub", 2000.0)

    recorded: list[dict] = []

    async def fake_call_rfunction(rfunction, args, **kwargs):
        recorded.append({"rfunction": rfunction, "args": args, "setup": kwargs.get("setup", "")})
        if rfunction == "smartcyto_get_cluster_markers":
            return {"clusters": [{"cluster": "0", "genes": ["CD3D"]}], "n_clusters": 1}
        if rfunction == "smartcyto_set_cell_types":
            return {"modified": True, "persisted": True, "message": f"saved to {sub}"}
        if rfunction == "smartcyto_celltype_result":
            return {"column": "celltype", "counts": {"T cells": 10}, "commands": []}
        if rfunction == ".setup":
            return None
        if rfunction == "identity":
            return {"output_path": str(wdir / "out.csv"), "commands": [], "n_rows": 1}
        return {"ok": True, "commands": []}

    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call_rfunction)

    # 1. run_seurat_prep
    recorded.clear()
    res = await seurat_prep.run_seurat_prep(session_id=session_id)
    assert res["status"] == "success"
    assert recorded[0]["args"]["qs2_file"] == str(sub)
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]

    # 2. run_seurat_clustering
    recorded.clear()
    res = await seurat_prep.run_seurat_clustering(session_id=session_id)
    assert res["status"] == "success"
    assert recorded[0]["args"]["qs2_file"] == str(sub)
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]

    # 3. get_cluster_markers
    recorded.clear()
    res = await seurat_prep.get_cluster_markers(session_id=session_id)
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]

    # 4. set_cell_types
    recorded.clear()
    res = await seurat_prep.set_cell_types(
        assignments='{"0": "T cells"}', session_id=session_id
    )
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]

    # 5. run_de
    recorded.clear()
    res = await seurat_prep.run_de(
        session_id=session_id, params='{"group_by": "group"}'
    )
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert str(sub) in recorded[0]["args"]["code"]
    assert f"'{full}'" not in recorded[0]["setup"]
    assert str(full) not in recorded[0]["args"]["code"]

    # 6. run_enrichment
    recorded.clear()
    res = await seurat_prep.run_enrichment(
        session_id=session_id,
        params='{"userlist": ["CD3D"], "dbs": {"T": ["CD3D"]}}',
    )
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert str(sub) in recorded[0]["args"]["code"]
    assert f"'{full}'" not in recorded[0]["setup"]
    assert str(full) not in recorded[0]["args"]["code"]


@pytest.mark.asyncio
async def test_load_seurat_unlinks_stale_subset_files(session_id, monkeypatch):
    wdir = await workdir(session_id)
    (wdir / "samples.tsv").write_text("Sample\tRNAData\tFormat\ns1\t/data/s1\t10X\n")
    stale_qs2 = _touch(wdir / "seurat_object_subset.qs2", b"stale", 5000.0)
    stale_json = _touch(wdir / "seurat_object_subset.json", json.dumps(SUBSET_SIDECAR), 5000.0)

    async def fake_call_stage(sid, rfunction, args, setup, **kwargs):
        Path(args["qs2_file"]).write_bytes(b"fresh-full")
        return {"loaded": True, "n_samples": 1, "n_cells": 500, "n_features": 200}, None

    monkeypatch.setattr(seurat_qc, "_call_stage", fake_call_stage)

    res = await seurat_qc.load_seurat(session_id=session_id)

    assert res["status"] == "success"
    assert res["persisted"] is True
    assert (wdir / "seurat_object.qs2").exists()
    assert not stale_qs2.exists()
    assert not stale_json.exists()


@pytest.mark.asyncio
async def test_seurat_qc_stages_use_subset_qs2_when_active(session_id, monkeypatch):
    wdir = await workdir(session_id)
    full = _touch(wdir / "seurat_object.qs2", b"full", 1000.0)
    sub = _touch(wdir / "seurat_object_subset.qs2", b"sub", 2000.0)

    recorded: list[dict] = []

    async def fake_call_stage(sid, rfunction, args, setup, **kwargs):
        recorded.append({"rfunction": rfunction, "args": args, "setup": setup})
        return {"commands": []}, None

    async def fake_call_rfunction(rfunction, args, **kwargs):
        recorded.append({"rfunction": rfunction, "args": args, "setup": kwargs.get("setup", "")})
        return {"Sample": ["s1"], "n_cells": [10]}

    monkeypatch.setattr(seurat_qc, "_call_stage", fake_call_stage)
    monkeypatch.setattr(seurat_qc, "call_rfunction", fake_call_rfunction)

    for fn in (
        seurat_qc.run_qc,
        seurat_qc.run_contam_correction,
        seurat_qc.run_doublet_detection,
    ):
        recorded.clear()
        res = await fn(session_id=session_id)
        assert res["status"] == "success"
        assert recorded[0]["args"]["qs2_file"] == str(sub)
        assert str(sub) in recorded[0]["setup"]
        assert f"'{full}'" not in recorded[0]["setup"]

    recorded.clear()
    res = await seurat_qc.run_qc_report(session_id=session_id)
    assert res["status"] == "success"
    assert str(sub) in recorded[0]["setup"]
    assert f"'{full}'" not in recorded[0]["setup"]


def test_r_helpers_support_subset_persistence():
    seurat_dir = Path(__file__).parent.parent / "seurat"
    persist_r = (seurat_dir / "seurat_persist.R").read_text()
    run_code_r = (seurat_dir / "run_code.R").read_text()
    subset_r = (seurat_dir / "subset.R").read_text()

    assert 'sub("seurat_object(_subset)?\\\\.qs2$", "seurat_analysis.log", qs2_file)' in persist_r
    assert 'sub("seurat_object(_subset)?\\\\.qs2$", "seurat_analysis.log", qs2_file)' in run_code_r
    assert ".smartcyto_loaded_qs2_file" in persist_r
    assert "smartcyto_register_qs2(subset_file)" in subset_r
