"""Pure-Python regression tests for the DE/enrichment fixes.

These lock four live failures from the GSE350921 run:

1. Parallel ``run_de`` / ``run_enrichment`` calls shared one ``.GlobalEnv``
   result variable, so the last contrast won every read-back.
2. ``top_n`` was emitted inside ``jsonlite::fromJSON`` (which has no such
   argument) and was ignored for ``from:`` / ``file:`` inputs.
3. Contrast DE tables had no ``de:`` enrichment input, and a ``file:``
   database was read as gene lines instead of a GMT path.
4. ``list_enrichment_gene_sets`` hid enrichit's built-in databases.
"""

from __future__ import annotations

import json
import re

import pytest

from src.mcp_server import seurat_prep


@pytest.fixture(scope="session", autouse=True)
def r_available():
    """Pure-Python suite: do not require Rscript or spawn R daemons."""
    yield


def _install_tools(monkeypatch, tmp_path):
    """Add a session object and record every R call without touching R."""
    (tmp_path / "seurat_object.qs2").write_bytes(b"")
    recorded: list[dict] = []

    async def fake_workdir(_session_id):
        return tmp_path

    async def fake_call(rfunction, args, **kwargs):
        recorded.append(
            {"rfunction": rfunction, "args": args, "setup": kwargs.get("setup", "")}
        )
        if rfunction == ".setup":
            return None
        if rfunction == "identity":
            return {
                "output_path": str(tmp_path / "differential-output" / "de.csv"),
                "groups": ["A"],
                "n_rows": 1,
                "top_genes": {},
                "commands": [],
            }
        return {"ok": True}

    monkeypatch.setattr(seurat_prep, "workdir", fake_workdir)
    monkeypatch.setattr(seurat_prep, "call_rfunction", fake_call)
    return recorded


def _setup_code(recorded: list[dict]) -> str:
    return next(r["args"]["code"] for r in recorded if r["rfunction"] == ".setup")


def _read_expr(recorded: list[dict]) -> str:
    return next(r["args"]["x"] for r in recorded if r["rfunction"] == "identity")


def _userlist_expr(code: str) -> str:
    return code.split("userlist = ", 1)[1].split(",\n    dbs =", 1)[0]


@pytest.mark.asyncio
async def test_run_de_uses_a_distinct_scratch_variable_per_call(tmp_path, monkeypatch):
    recorded = _install_tools(monkeypatch, tmp_path)
    params = json.dumps({"group_by": "group"})
    assigned, read = [], []

    for _ in range(2):
        recorded.clear()
        result = await seurat_prep.run_de(session_id="s", params=params)
        assert result["status"] == "success", result
        code = _setup_code(recorded)
        expression = _read_expr(recorded)
        match = re.search(r"(\S+) <- smartcyto_de\(", code)
        assert match, code
        assigned.append(match.group(1))
        assert assigned[-1] != "de_result"
        assert expression.startswith("r:") and assigned[-1] in expression
        # The scratch name is cleaned up in the same evaluation that reads it.
        assert "rm(" in expression

    assert len(set(assigned)) == 2, assigned


@pytest.mark.asyncio
async def test_run_enrichment_uses_a_distinct_scratch_variable_per_call(
    tmp_path, monkeypatch
):
    recorded = _install_tools(monkeypatch, tmp_path)
    params = json.dumps({"userlist": ["CD3D"], "dbs": {"T": ["CD3D"]}})
    assigned, read = [], []

    for _ in range(2):
        recorded.clear()
        result = await seurat_prep.run_enrichment(session_id="s", params=params)
        assert result["status"] == "success", result
        code = _setup_code(recorded)
        expression = _read_expr(recorded)
        match = re.search(r"(\S+) <- smartcyto_enrichment\(", code)
        assert match, code
        assigned.append(match.group(1))
        assert assigned[-1] != "enrichment_result"
        assert expression.startswith("r:") and assigned[-1] in expression
        assert "rm(" in expression

    assert len(set(assigned)) == 2, assigned


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "userlist",
    [
        ["g1", "g2"],
        "from:A",
        "file:/tmp/genes.txt",
        "de:de.A_vs_B.csv",
    ],
)
async def test_top_n_wraps_every_userlist_source_with_head(
    tmp_path, monkeypatch, userlist
):
    recorded = _install_tools(monkeypatch, tmp_path)
    result = await seurat_prep.run_enrichment(
        session_id="s",
        params=json.dumps({"userlist": userlist, "dbs": {"T": ["g1"]}}),
        top_n=50,
    )
    assert result["status"] == "success", result
    code = _setup_code(recorded)
    expression = _userlist_expr(code)

    assert "top_n = 50" not in code
    assert expression.startswith("utils::head("), expression
    assert expression.endswith(", 50)"), expression


@pytest.mark.asyncio
async def test_de_input_reads_a_contrast_table_and_filters_down(tmp_path, monkeypatch):
    recorded = _install_tools(monkeypatch, tmp_path)
    result = await seurat_prep.run_enrichment(
        session_id="s",
        params=json.dumps(
            {
                "userlist": "de:de.Olg@A_vs_B.csv:down",
                "dbs": {"T": ["g1"]},
            }
        ),
        top_n=20,
    )
    assert result["status"] == "success", result
    expression = _userlist_expr(_setup_code(recorded))

    path = tmp_path / "differential-output" / "de.Olg@A_vs_B.csv"
    assert str(path) in expression
    assert "p_val_adj < 0.05" in expression
    assert "avg_log2FC < -0.5" in expression
    assert "order(" in expression
    assert expression.startswith("utils::head(") and expression.endswith(", 20)")


@pytest.mark.asyncio
async def test_de_input_rejects_path_traversal(tmp_path, monkeypatch):
    _install_tools(monkeypatch, tmp_path)
    result = await seurat_prep.run_enrichment(
        session_id="s",
        params=json.dumps(
            {"userlist": "de:../escape.csv", "dbs": {"T": ["g1"]}}
        ),
    )
    assert result["status"] == "error"
    assert "differential-output" in result["content"]


@pytest.mark.asyncio
async def test_dbs_file_stays_a_gmt_path_while_a_name_passes_through(
    tmp_path, monkeypatch
):
    recorded = _install_tools(monkeypatch, tmp_path)

    await seurat_prep.run_enrichment(
        session_id="s",
        params=json.dumps({"userlist": ["g1"], "dbs": "file:/tmp/sets.gmt"}),
    )
    code = _setup_code(recorded)
    assert 'dbs = "/tmp/sets.gmt"' in code
    assert "readLines" not in code

    recorded.clear()
    await seurat_prep.run_enrichment(
        session_id="s",
        params=json.dumps(
            {"userlist": ["g1"], "dbs": "GO_Biological_Process_2025"}
        ),
    )
    code = _setup_code(recorded)
    assert "GO_Biological_Process_2025" in code
    assert "jsonlite::fromJSON" in code


def test_list_enrichment_gene_sets_includes_enrichit_builtins():
    names = seurat_prep.list_enrichment_gene_sets()
    assert "GO_Biological_Process_2025" in names
    assert "KEGG_2021_Human" in names
    assert names == sorted(names)
    assert len(names) == len(set(names))
