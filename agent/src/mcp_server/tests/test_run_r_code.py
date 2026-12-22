"""Tests for the general guarded R-code tool (G10).

Needs R plus `Seurat` (and `biopipen.utils` for the qs2 path); skipped when
either is missing, like the rest of the suite skips without RSQLite/DBI.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from src.mcp_server import main
from src.mcp_server.utils import call_rfunction, workdir

PERSIST_R = Path(__file__).parent.parent / "seurat" / "seurat_persist.R"
RUN_CODE_R = Path(__file__).parent.parent / "seurat" / "run_code.R"

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module", autouse=True)
def seurat_available():
    """Skip if R, Seurat or biopipen.utils is missing."""
    if shutil.which("Rscript") is None:
        pytest.skip("Rscript not found on PATH")
    result = subprocess.run(
        ["Rscript", "-e",
         "library(Seurat); library(biopipen.utils); library(jsonlite)"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        pytest.skip(
            "Seurat/biopipen.utils not installed: " + result.stderr.strip()[-300:]
        )


@pytest.fixture
def spy_daemon(monkeypatch):
    """Record daemon calls and refuse them — a rejected snippet must stay local."""
    calls = []

    async def _fake(*args, **kwargs):
        calls.append(kwargs.get("rfunction", args[0] if args else None))
        raise AssertionError("the daemon must not be called")

    monkeypatch.setattr(main, "call_rfunction", _fake)
    return calls


def _seed_setup(qs2_file: Path) -> str:
    return (
        f"library(Seurat)\n"
        f"source('{PERSIST_R}')\n"
        f"source('{RUN_CODE_R}')\n"
        f"smartcyto_register_qs2('{qs2_file}')\n"
    )


async def _seed_object(session_id, n_genes=6, n_cells=8):
    """Put a small synthetic Seurat object in the session's R session."""
    qs2_file = (await workdir(session_id)) / "seurat_object.qs2"
    await call_rfunction(
        rfunction=".setup",
        args={"code": (
            f"counts <- matrix(1:{n_genes * n_cells}, nrow = {n_genes}, "
            f"ncol = {n_cells}, dimnames = list(paste0('g', 1:{n_genes}), "
            f"paste0('c', 1:{n_cells})))\n"
            "seurat_obj <- SeuratObject::CreateSeuratObject(counts)\n"
            # Two groups of 4 cells, so a metadata aggregation is a real table.
            "seurat_obj$Group <- rep(c('A', 'B'), each = 4)\n"
        )},
        tag="seurat_analysis",
        setup=_seed_setup(qs2_file),
        force_setup=True,
        session_id=session_id,
    )
    return qs2_file


# -- guards -----------------------------------------------------------------


async def test_denied_pattern_is_rejected_without_reaching_the_daemon(
    session_id, spy_daemon
):
    """A denied snippet is rejected by the Python guard and never enqueued."""
    result = await main.run_r_code(code='system("ls")', session_id=session_id)

    assert result["executed"] is False
    assert result["guard"] == "system("
    assert "not executed" in result["content"]
    assert spy_daemon == []


async def test_every_denied_category_is_rejected(session_id, spy_daemon):
    """One snippet per denied category — all rejected before the daemon."""
    snippets = [
        'system("ls")', 'system2("ls")', 'shell("ls")', 'pipe("ls")',
        'download.file("http://x", "f")', 'url("http://x")',
        'socketConnection("x")', 'install.packages("x")', 'dyn.load("x.so")',
        'quit()', 'q()', 'setwd("/tmp")', 'unlink("/tmp/x")',
        'file.remove("/tmp/x")', 'file.rename("a", "b")',
        'writeLines("x", "f")', 'write.csv(df, "f.csv")', 'saveRDS(obj, "f")',
        'Sys.setenv(FOO = "1")', 'options(digits = 3)',
        'eval(parse(text = "1+1"))', 'parse(text = "1+1")',
        "`system`('ls')", 'base:::system("ls")', 'Rscript -e "1"',
        'source("/etc/passwd")', 'assign("x", 1, envir = .GlobalEnv)',
        'read.csv("./meta.tsv")', 'readRDS("/tmp/x.rds")', '.smartcyto_qs2_file',
        "x <<- 1", 'x[[1]] <- 2', 'y[1] <- 2',
    ]
    for snippet in snippets:
        result = await main.run_r_code(code=snippet, session_id=session_id)
        assert result["executed"] is False, snippet
        assert result["guard"], snippet
    assert spy_daemon == []


async def test_de_cluster_markers_is_delegated_not_run(session_id, spy_daemon):
    """DE entry points belong to differential_agent, not an ad-hoc snippet."""
    result = await main.run_r_code(
        code="FindAllMarkers(seurat_obj)", session_id=session_id
    )

    assert result["executed"] is False
    assert result["guard"] == "delegation"
    assert "FindAllMarkers" in result["error"]
    assert "differential_agent" in result["error"]
    assert spy_daemon == []


@pytest.mark.parametrize(
    "snippet",
    [
        'FindMarkers(seurat_obj, ident.1 = "A", ident.2 = "B")',
        "FindConservedMarkers(seurat_obj, ident.1 = 'A')",
        'RunSeuratDEAnalysis("A", "B")',
        'RunEnrichment(list = c("g1", "g2"))',
        'enrichit(seurat_obj, ident = "Group")',
    ],
)
async def test_every_de_entry_point_is_delegated(
    session_id, spy_daemon, snippet
):
    result = await main.run_r_code(code=snippet, session_id=session_id)

    assert result["executed"] is False
    assert result["guard"] == "delegation"
    assert "differential_agent" in result["error"]
    assert spy_daemon == []


async def test_security_denial_wins_over_delegation(session_id, spy_daemon):
    """Order check: the security guard is checked first and names its pattern."""
    result = await main.run_r_code(
        code='system("ls"); FindMarkers(seurat_obj)', session_id=session_id
    )

    assert result["executed"] is False
    assert result["guard"] == "system("
    assert spy_daemon == []


async def test_disabled_by_env_short_circuits(session_id, spy_daemon, monkeypatch):
    """SC_ALLOW_R_CODE=false disables the tool without touching the daemon."""
    monkeypatch.setenv("SC_ALLOW_R_CODE", "false")

    result = await main.run_r_code(code="ncol(seurat_obj)", session_id=session_id)

    assert result["status"] == "disabled"
    assert result["executed"] is False
    assert result["guard"] == "SC_ALLOW_R_CODE"
    assert "SC_ALLOW_R_CODE" in result["content"]
    assert spy_daemon == []


async def test_empty_and_oversized_snippets_are_rejected(session_id, spy_daemon):
    """The length cap and the non-empty check run before anything else."""
    empty = await main.run_r_code(code="   ", session_id=session_id)
    assert empty["executed"] is False and empty["guard"] == "empty"

    oversized = await main.run_r_code(code="x" * 4001, session_id=session_id)
    assert oversized["executed"] is False and oversized["guard"] == "too_long"

    assert spy_daemon == []


async def test_missing_session_id_is_rejected(spy_daemon):
    result = await main.run_r_code(code="ncol(seurat_obj)", session_id="")
    assert result["executed"] is False
    assert spy_daemon == []


_NEW_WRITER_SNIPPETS = [
    'data.table::fwrite(df, "x.csv")',
    'fwrite(df, "x.csv")',
    'readr::write_csv(df, "x.csv")',
    'write_csv2(df, "x.csv")',
    'write_tsv(df, "x.tsv")',
    'write_delim(df, "x.txt")',
    'write_excel_csv(df, "x.csv")',
    'write_excel_csv2(df, "x.csv")',
    'write_lines(c("a"), "x.txt")',
    'write_file("a", "x.txt")',
    'write.csv2(df, "x.csv")',
    'write.delim(df, "x.txt")',
    'write.xlsx(df, "x.xlsx")',
    'write.ftable(ft, "x.txt")',
    'write(x, "f")',
    'writeBin(raw(1), "f")',
    'writeChar("a", "f")',
    'save(x, file="f")',
    'save.image()',
    'dump("x")',
    'dput(x, "f")',
    'sink("f")',
    'dir.create("d")',
    'file.create("f")',
    'file.copy("a", "b")',
    'file.symlink("a", "b")',
    'file.link("a", "b")',
    'file.append("a", "b")',
    'cat("hi", file="f")',
    'qsave(obj, "f")',
    'qs_save(obj, "f")',
    'qs2::qs_save(obj, "f")',
]


async def test_new_writer_patterns_rejected_by_python_guard(session_id, spy_daemon):
    """P2: fwrite and all other file writers are blocked before the daemon."""
    for snippet in _NEW_WRITER_SNIPPETS:
        result = await main.run_r_code(code=snippet, session_id=session_id)
        assert result["executed"] is False, snippet
        assert result["guard"], snippet
        assert "write_artifact" in result["content"], snippet
    assert spy_daemon == []


def test_new_writer_patterns_rejected_by_r_guard():
    """Defense in depth: smartcyto_run_code_denied matches every new writer."""
    import json

    r_expr = (
        f"source('{RUN_CODE_R}'); "
        "snippets <- jsonlite::fromJSON(readLines('stdin', warn = FALSE)); "
        "out <- lapply(snippets, function(s) unname(smartcyto_run_code_denied(s))); "
        "cat(jsonlite::toJSON(out, auto_unbox = FALSE))"
    )
    proc = subprocess.run(
        ["Rscript", "-e", r_expr],
        input=json.dumps(_NEW_WRITER_SNIPPETS),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    results = json.loads(proc.stdout)
    missed = [
        snippet for snippet, hits in zip(_NEW_WRITER_SNIPPETS, results) if not hits
    ]
    assert missed == [], f"R guard missed: {missed}"

    allowed = [
        'cat("hello from cat\\n")',
        'cat(paste("a", "b"), "\\n")',
        'print(1:3)',
        'table(seurat_obj$Group)',
        'overwrite_flag <- TRUE; overwrite_flag',
        'autosave <- 1; autosave',
    ]
    proc_ok = subprocess.run(
        ["Rscript", "-e", r_expr],
        input=json.dumps(allowed),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr
    ok_results = json.loads(proc_ok.stdout)
    false_pos = [
        (snippet, hits) for snippet, hits in zip(allowed, ok_results) if hits
    ]
    assert false_pos == [], f"R guard false positives: {false_pos}"


async def test_r_side_recheck_rejects_fwrite_via_daemon(session_id):
    """Defense in depth: bypassing Python guard with data.table::fwrite still fails."""
    qs2_file = await _seed_object(session_id)
    setup = _seed_setup(qs2_file)

    with pytest.raises(RuntimeError) as exc:
        await call_rfunction(
            rfunction="smartcyto_run_code",
            args={"code": 'data.table::fwrite(data.frame(a = 1), "x.csv")'},
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
        )
    assert "guard" in str(exc.value)


async def test_r_side_recheck_rejects_a_direct_call(session_id):
    """Defense in depth: the R helper re-checks, so bypassing the tool is denied."""
    qs2_file = await _seed_object(session_id)
    setup = _seed_setup(qs2_file)

    with pytest.raises(RuntimeError) as exc:
        await call_rfunction(
            rfunction="smartcyto_run_code",
            # The assignment would run first if the snippet were evaluated.
            args={"code": 'guard_marker <- 1; unlink("/tmp/x")'},
            tag="seurat_analysis",
            setup=setup,
            force_setup=True,
            session_id=session_id,
        )
    assert "guard" in str(exc.value)

    # Nothing from the rejected snippet ran — not even the assignment.
    assert await call_rfunction(
        rfunction="smartcyto_run_code",
        args={"code": 'exists("guard_marker")'},
        tag="seurat_analysis",
        setup=setup,
        force_setup=True,
        session_id=session_id,
    ) is False


# -- accepted snippets ------------------------------------------------------


async def test_accepted_snippet_returns_a_value(session_id):
    """A read-only snippet executes and its return value comes back."""
    await _seed_object(session_id)

    result = await main.run_r_code(code="ncol(seurat_obj)", session_id=session_id)

    assert result["status"] == "success"
    assert result["executed"] is True
    assert result["content"] == 8
    assert result["object_modified"] is False


async def test_metadata_aggregation_returns_a_table(session_id):
    """The G10 scenario: summarise a metadata column — no catalog function fits."""
    await _seed_object(session_id)

    result = await main.run_r_code(
        code=(
            "aggregate(nCount_RNA ~ Group, data = seurat_obj@meta.data, "
            "FUN = mean)"
        ),
        session_id=session_id,
    )

    assert result["executed"] is True
    table = result["content"]
    # matrix(1:48, nrow = 6): column sums 21, 57, 93, 129 | 165, 201, 237, 273
    assert [row["Group"] for row in table] == ["A", "B"]
    assert [row["nCount_RNA"] for row in table] == [75, 219]


async def test_plain_snippet_still_runs(session_id):
    """No regression: the delegation guard only catches DE entry points."""
    await _seed_object(session_id)

    result = await main.run_r_code(
        code="table(seurat_obj$Group)", session_id=session_id
    )

    assert result["status"] == "success"
    assert result["executed"] is True


async def test_average_expression_still_runs(session_id):
    """Summarising existing data is legitimate — not a DE stage."""
    await _seed_object(session_id)

    result = await main.run_r_code(
        code='as.data.frame(AverageExpression(seurat_obj, group.by = "Group")$RNA)',
        session_id=session_id,
    )

    assert result["status"] == "success"
    assert result["executed"] is True


async def test_snippet_returning_the_object_autosaves(session_id):
    """A snippet returning the Seurat object takes the daemon's capture path."""
    qs2_file = await _seed_object(session_id)

    result = await main.run_r_code(
        code="seurat_obj$flag <- 'set'; seurat_obj", session_id=session_id
    )

    assert result["executed"] is True
    assert result["object_modified"] is True
    assert result["persisted"] is True
    assert qs2_file.exists()


async def test_cat_and_print_stdout_returned_when_snippet_returns_null(session_id):
    """cat()/print() return NULL, so stdout is the snippet's only output."""
    cat_result = await main.run_r_code(
        code='cat("hello from cat\\n")', session_id=session_id
    )
    assert cat_result["status"] == "success"
    assert cat_result["executed"] is True
    assert cat_result["content"] == "hello from cat"

    print_result = await main.run_r_code(
        code='print("hello from print")', session_id=session_id
    )
    assert print_result["status"] == "success"
    assert "hello from print" in print_result["content"]

    value_result = await main.run_r_code(
        code="c(1, 2, 3)", session_id=session_id
    )
    assert value_result["status"] == "success"
    assert value_result["content"] == [1, 2, 3]
