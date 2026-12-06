"""Tests for the documented-argument guard.

The parser half runs without R; the tool-level half seeds a toy Seurat object
on a real daemon (like test_run_r_code) to prove a rejected call never
reaches R and a documented one still does.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server import main, seurat_prep
from src.mcp_server.param_guard import (
    check_params,
    documented_args,
    normalize,
    passthrough_args,
)
from src.mcp_server.utils import call_rfunction, workdir

PERSIST_R = Path(__file__).parent.parent / "seurat" / "seurat_persist.R"
CATALOGS = ("seurat", "scplotter")

# The two docs for our own pipeline steps list only their own knobs — the
# prep is one-shot (PCA) and the clustering is a separate call. Everything
# else in both catalogs has 5+.
FEW_ARG_DOCS = {
    ("seurat", "SeuratPrep"): 2,
    ("seurat", "SeuratCluster"): 4,
    ("seurat", "PerformSeuratQC"): 3,
}

# What each doc must document, spot-checked against the R signatures.
MUST_HAVE = [
    ("scplotter", "CellDimPlot", {"group_by", "reduction"}),
    ("seurat", "RunUMAP", {"dims", "reduction"}),
    ("seurat", "FindAllMarkers", {"only.pos", "min.pct", "logfc.threshold"}),
    ("seurat", "AddModuleScore", {"features"}),
    ("seurat", "SeuratPrep", {"npcs", "seed"}),
    ("seurat", "SeuratCluster", {"npcs", "resolutions", "run_umap", "seed"}),
]


@pytest.fixture(scope="module", autouse=True)
def scplotter_available():
    """Skip the tool-level tests if R, Seurat, scplotter or qs2 helpers are missing."""
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")
    result = subprocess.run(
        ["Rscript", "-e",
         "library(Seurat); library(scplotter); library(biopipen.utils)"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        pytest.skip(
            "Seurat/scplotter/biopipen.utils not installed: "
            + result.stderr.strip()[-300:]
        )


@pytest.fixture
def spy_daemon(monkeypatch):
    """Record daemon calls and refuse them — a rejected call must stay local."""
    calls = []

    async def _fake(*args, **kwargs):
        calls.append(kwargs.get("rfunction", args[0] if args else None))
        raise AssertionError("the daemon must not be called")

    monkeypatch.setattr(main, "call_rfunction", _fake)
    return calls


# -- the parser -------------------------------------------------------------


def _catalog_functions(catalog: str) -> set[str]:
    """Every function the catalog knows: its functions.json plus its .md docs."""
    base = Path(__file__).parent.parent / catalog
    with (base / "functions.json").open() as fh:
        names = set(json.load(fh))
    return names | {p.stem for p in base.glob("*.md")}


def test_every_catalog_function_documents_arguments():
    """No doc defeats the parser: each yields its argument list."""
    thin = []
    for catalog in CATALOGS:
        for name in sorted(_catalog_functions(catalog)):
            args = documented_args(catalog, name)
            assert args, f"{catalog}/{name}: no arguments parsed"
            minimum = FEW_ARG_DOCS.get((catalog, name), 5)
            if len(args) < minimum:
                thin.append(f"{catalog}/{name}={len(args)}")
    assert thin == [], f"docs the parser under-read: {thin}"


def test_must_have_arguments_are_documented():
    """The arguments the tools' callers rely on are in their doc's list."""
    missing = {}
    for catalog, name, expected in MUST_HAVE:
        absent = expected - documented_args(catalog, name)
        if absent:
            missing[f"{catalog}/{name}"] = sorted(absent)
    assert missing == {}, f"undocumented: {missing}"


def test_passthrough_arguments_warn_rather_than_error():
    """CellDimPlot documents its own two knobs, not plotthis' `...` extras.

    `label`, `width` and `height` are documented only as prose inside the
    `...` entry (they are forwarded to plotthis::DimPlot), so they must stay
    callable — a warning, never an error.
    """
    for key in ("label", "width", "height"):
        result = check_params("scplotter", "CellDimPlot", {key: True})
        assert result["errors"] == [], key
        assert len(result["warnings"]) == 1, key


# -- `...` prose passthroughs -----------------------------------------------


def test_markers_plot_x_cutoff_is_a_documented_passthrough():
    """The live bug: `x_cutoff` is documented in MarkersPlot's `...` prose.

    It is the log2FC cut on the x-axis — not a misspelling of `cutoff`.
    """
    assert check_params("scplotter", "MarkersPlot", {"x_cutoff": 0.5}) == {
        "errors": [],
        "warnings": [],
    }


def test_markers_plot_volcano_passthroughs_are_clean():
    for key, value in (
        ("nlabel", 10),
        ("label_by", "gene"),
        ("flip_negative", True),
        ("x_cutoff_name", "log2FC"),
    ):
        assert check_params("scplotter", "MarkersPlot", {key: value}) == {
            "errors": [],
            "warnings": [],
        }, key


def test_markers_plot_core_argument_stays_clean():
    assert check_params("scplotter", "MarkersPlot", {"cutoff": 0.05}) == {
        "errors": [],
        "warnings": [],
    }


def test_misspelling_of_a_passthrough_is_still_an_error():
    """A name that is neither core nor enumerated must not slip through."""
    result = check_params("scplotter", "MarkersPlot", {"cutof": 0.05})

    assert result["warnings"] == []
    assert len(result["errors"]) == 1
    assert "'cutoff'" in result["errors"][0]


def test_separator_typo_of_a_core_arg_still_errors_with_a_passthrough_doc():
    """MarkersPlot has passthroughs; CellDimPlot's typo check must not soften."""
    result = check_params("scplotter", "CellDimPlot", {"group.by": "celltype"})

    assert result["warnings"] == []
    assert len(result["errors"]) == 1
    assert "'group_by'" in result["errors"][0]


def test_passthrough_args_reads_the_common_arguments_prose():
    found = passthrough_args("scplotter", "MarkersPlot")
    assert {
        "x_cutoff",
        "nlabel",
        "label_by",
        "color_by",
        "flip_negative",
        "x_cutoff_name",
    } <= found
    # `Key parameters include:` bullets are not an enumeration of accepted
    # names — CellDimPlot keeps warning for those.
    assert passthrough_args("scplotter", "CellDimPlot") == set()


def test_unknown_function_and_missing_doc_never_raise():
    """An unknown name returns an empty set — the guard is a hint, not a wall."""
    assert documented_args("seurat", "NoSuchFunction") == set()
    assert documented_args("nope", "NoSuchFunction") == set()
    assert check_params("seurat", "NoSuchFunction", {"whatever": 1}) == {
        "errors": [],
        "warnings": [],
    }


def test_normalize_treats_separators_as_equivalent():
    assert normalize("group.by") == normalize("group_by") == normalize("Group-By")


# -- typo detection ---------------------------------------------------------


def test_separator_typo_is_an_error_naming_the_documented_spelling():
    """The observed bug: scplotter's `group_by` called as Seurat's `group.by`."""
    result = check_params("scplotter", "CellDimPlot", {"group.by": "celltype"})

    assert result["warnings"] == []
    assert len(result["errors"]) == 1
    assert "'group_by'" in result["errors"][0]
    assert "run_r_code" in result["errors"][0]


def test_near_miss_is_an_error_naming_the_documented_spelling():
    result = check_params("seurat", "SeuratPrep", {"n_pcs": 30})

    assert result["warnings"] == []
    assert len(result["errors"]) == 1
    assert "'npcs'" in result["errors"][0]


def test_prep_no_longer_documents_the_clustering_arguments():
    """`resolutions` / `run_umap` moved to the clustering step's doc.

    The prep's own doc does not list them, so they are a warning, not an
    error — and R rejects the call anyway (the function has no `...`).
    """
    assert check_params(
        "seurat", "SeuratPrep", {"resolutions": [0.5], "run_umap": False}
    )["warnings"] != []
    assert check_params(
        "seurat", "SeuratCluster", {"resolutions": [0.5], "run_umap": False}
    ) == {"errors": [], "warnings": []}


def test_undocumented_argument_warns_with_the_documented_list():
    result = check_params("scplotter", "CellDimPlot", {"legend.position": "top"})

    assert result["errors"] == []
    assert len(result["warnings"]) == 1
    assert "forwarded to R" in result["warnings"][0]
    assert "group_by" in result["warnings"][0]  # the list it can self-correct from


def test_documented_arguments_pass_cleanly():
    """`group.by` is right for Seurat and wrong for scplotter — same guard."""
    assert check_params(
        "seurat",
        "FindAllMarkers",
        {"group.by": "celltype", "only.pos": True, "min.pct": 0.25},
    ) == {"errors": [], "warnings": []}


# -- tool level -------------------------------------------------------------


async def _seed_toy_object(session_id) -> Path:
    """Put a small clustered-looking Seurat object in the session's R session."""
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    await call_rfunction(
        rfunction=".setup",
        args={"code": (
            "counts <- matrix(1:(6 * 8), nrow = 6, ncol = 8, "
            "dimnames = list(paste0('g', 1:6), paste0('c', 1:8)))\n"
            "seurat_obj <- SeuratObject::CreateSeuratObject(counts)\n"
            "seurat_obj$celltype <- rep(c('T cell', 'B cell'), each = 4)\n"
            "emb <- cbind(UMAP_1 = rep(0, 8), UMAP_2 = rep(0, 8))\n"
            "rownames(emb) <- colnames(seurat_obj)\n"
            "seurat_obj[['umap']] <- SeuratObject::CreateDimReducObject(\n"
            "    embeddings = emb, key = 'UMAP_', assay = 'RNA')\n"
            # Persist it too, so the tools' mtime-guarded reload has the file
            # a real session would have.
            f"smartcyto_save_seurat('{qs2_file}', stage = 'loaded')\n"
        )},
        tag="seurat_analysis",
        setup=(
            f"library(Seurat)\n"
            f"source('{PERSIST_R}')\n"
            f"smartcyto_register_qs2('{qs2_file}')\n"
        ),
        force_setup=True,
        session_id=session_id,
    )
    return qs2_file


@pytest.mark.asyncio
async def test_scplotter_typo_is_rejected_without_reaching_the_daemon(
    session_id, spy_daemon
):
    """The observed bug, at the tool: rejected with the fix, no R involved."""
    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group.by": "celltype"}),
        session_id=session_id,
    )

    assert result["status"] == "error"
    assert result["guard"] == "unknown_argument"
    assert "group_by" in result["content"]
    assert spy_daemon == []


@pytest.mark.asyncio
async def test_seurat_typo_is_rejected_without_reaching_the_daemon(
    session_id, spy_daemon
):
    """A near-miss on SeuratCluster's `resolutions` is caught before R sees it."""
    result = await seurat_prep.run_seurat_clustering(
        session_id=session_id, params=json.dumps({"resolution": 0.5})
    )

    assert result["status"] == "error"
    assert result["guard"] == "unknown_argument"
    assert "resolutions" in result["content"]
    assert spy_daemon == []


@pytest.mark.asyncio
async def test_documented_call_runs_and_undocumented_one_only_warns(session_id):
    """The guard must not block a real call — and must report what it can't check."""
    qs2_file = await _seed_toy_object(session_id)

    ok = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "umap"}),
        session_id=session_id,
    )
    assert ok["status"] == "success", ok
    assert str(ok["content"]).startswith("/resource/")
    assert "warnings" not in ok

    warned = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "umap",
                           "pt_alpha": 0.5}),
        session_id=session_id,
    )
    assert warned["status"] == "success", warned
    assert len(warned["warnings"]) == 1
    assert "pt_alpha" in warned["warnings"][0]

    # The object survived both plots — nothing was modified or lost.
    assert qs2_file.exists()


# -- tool-level arguments ---------------------------------------------------


def test_devpars_is_accepted_by_every_scplotter_function():
    """`devpars` is a tool argument (daemon.R honours it), not an R one.

    It is documented in the tool's footnote, consumed by the daemon and
    removed before the R call — so it must be neither an error nor a warning.
    """
    for function_name in ("CellStatPlot", "MarkersPlot", "CellDimPlot"):
        assert check_params(
            "scplotter", function_name, {"devpars": {"width": 8, "height": 5}}
        ) == {"errors": [], "warnings": []}, function_name


def test_unknown_scplotter_argument_still_warns():
    result = check_params("scplotter", "CellStatPlot", {"palettez": "x"})

    assert result["errors"] == []
    assert len(result["warnings"]) == 1
    assert "palettez" in result["warnings"][0]


def test_devpars_is_not_a_seurat_tool_argument():
    """The special case is scplotter-only: Seurat functions never see it."""
    result = check_params(
        "seurat", "FindAllMarkers", {"devpars": {"width": 8, "height": 5}}
    )

    assert result["errors"] == []
    assert len(result["warnings"]) == 1
    assert "devpars" in result["warnings"][0]
