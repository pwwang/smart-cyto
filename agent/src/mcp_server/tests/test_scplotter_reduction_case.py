"""`reduction` is resolved case-insensitively before the R call.

``CellDimPlot(reduction="UMAP")`` failed with ``The object does not have
reduction:UMAP`` although ``Reductions()`` returns ``umap``. The tool path
maps a case-only variant to the canonical name, errors when nothing matches,
and never guesses on ambiguity or when the lookup cannot run.
"""

import json

import pytest

from src.mcp_server import main

SESSION = "test-reduction-case"
PROBE = "smartcyto_reduction_names"
PLOT = "scplotter::CellDimPlot"


@pytest.fixture
def hermetic(monkeypatch, tmp_path):
    """No daemon and no session dirs: patch the two side-effecting calls."""
    async def fake_workdir(session_id):
        d = tmp_path / session_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(main, "workdir", fake_workdir)
    return monkeypatch


def _stub(monkeypatch, reductions, *, probe_error=None):
    """Record daemon calls; answer the reductions probe.

    Any other function (the plot itself) returns a plot path, so a dispatched
    call is visible in the recorded args.
    """
    calls = []

    async def fake_call_rfunction(*args, **kwargs):
        rfunction = kwargs.get("rfunction", args[0] if args else None)
        calls.append({"rfunction": rfunction, "args": kwargs.get("args")})
        if rfunction == PROBE:
            if probe_error is not None:
                raise probe_error
            return reductions
        return "plot:///tmp/plot.png"

    monkeypatch.setattr(main, "call_rfunction", fake_call_rfunction)
    return calls


def _plot_call(calls):
    return next(c for c in calls if c["rfunction"] == PLOT)


@pytest.mark.asyncio
async def test_case_variant_is_resolved_to_the_canonical_name(hermetic):
    calls = _stub(hermetic, ["pca", "umap"])

    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "UMAP"}),
        session_id=SESSION,
    )

    assert result["status"] == "success", result
    assert _plot_call(calls)["args"]["reduction"] == "umap"


@pytest.mark.asyncio
async def test_unknown_reduction_errors_and_never_reaches_r(hermetic):
    calls = _stub(hermetic, ["pca", "umap"])

    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "tsne"}),
        session_id=SESSION,
    )

    assert result["status"] == "error"
    assert "pca, umap" in result["content"]
    assert all(c["rfunction"] != PLOT for c in calls)


@pytest.mark.asyncio
async def test_canonical_reduction_is_passed_through_untouched(hermetic):
    calls = _stub(hermetic, ["pca", "umap"])

    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "umap"}),
        session_id=SESSION,
    )

    assert result["status"] == "success", result
    assert _plot_call(calls)["args"]["reduction"] == "umap"


@pytest.mark.asyncio
async def test_ambiguous_case_is_left_for_r_to_report(hermetic):
    calls = _stub(hermetic, ["umap", "UMAP"])

    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "Umap"}),
        session_id=SESSION,
    )

    assert result["status"] == "success", result
    assert _plot_call(calls)["args"]["reduction"] == "Umap"


@pytest.mark.asyncio
async def test_r_expression_reduction_is_untouched(hermetic):
    calls = _stub(hermetic, ["pca", "umap"])

    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "r:foo"}),
        session_id=SESSION,
    )

    assert result["status"] == "success", result
    assert _plot_call(calls)["args"]["reduction"] == "r:foo"
    assert all(c["rfunction"] != PROBE for c in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reductions,probe_error",
    [(None, None), (None, RuntimeError("probe failed"))],
    ids=["absent", "raising"],
)
async def test_probe_failure_never_fails_the_call(
    hermetic, reductions, probe_error
):
    calls = _stub(hermetic, reductions, probe_error=probe_error)

    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"group_by": "celltype", "reduction": "UMAP"}),
        session_id=SESSION,
    )

    assert result["status"] == "success", result
    assert _plot_call(calls)["args"]["reduction"] == "UMAP"
