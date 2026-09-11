"""The label-layout render failure should come back with an actionable hint.

scplotter cannot fit in-situ group labels on a small device (Smart-Cyto hit this
with 21 cell-type labels up to 84 characters at 700x700 and 1400x800). The R
message ("Viewport has zero dimension(s)") does not say what to change, so the
scplotter tool path appends the measured facts and the two known fixes.
"""

import json

import pytest

from src.mcp_server import main


def _raising(message):
    async def fake_call_rfunction(*args, **kwargs):
        raise RuntimeError(message)
    return fake_call_rfunction


@pytest.fixture
def hermetic(monkeypatch, tmp_path):
    """No daemon and no session dirs: patch the two side-effecting calls."""
    async def fake_workdir(session_id):
        d = tmp_path / session_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    monkeypatch.setattr(main, "workdir", fake_workdir)
    return monkeypatch


@pytest.mark.asyncio
async def test_label_layout_failure_explains_the_fix(hermetic):
    hermetic.setattr(
        main, "call_rfunction", _raising("Viewport has zero dimension(s)")
    )
    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps(
            {"reduction": "umap", "group_by": "celltype", "label": True}
        ),
        session_id="test-label-hint",
    )

    assert result["status"] == "error"
    content = result["content"]
    assert "Viewport has zero dimension" in content  # the original R message
    assert "label = FALSE" in content               # fix 1
    assert "devpars" in content                     # fix 2
    assert "'celltype'" in content                  # names the column it saw
    assert "label = TRUE" in content                # says the labels were asked for


@pytest.mark.asyncio
async def test_unrelated_r_errors_are_left_alone(hermetic):
    hermetic.setattr(main, "call_rfunction", _raising("object 'foo' not found"))
    result = await main.call_scplotter_function(
        function_name="CellDimPlot",
        params=json.dumps({"reduction": "umap", "group_by": "celltype"}),
        session_id="test-other-error",
    )

    assert result["status"] == "error"
    assert "object 'foo' not found" in result["content"]
    assert "label = FALSE" not in result["content"]
    assert "devpars" not in result["content"]
