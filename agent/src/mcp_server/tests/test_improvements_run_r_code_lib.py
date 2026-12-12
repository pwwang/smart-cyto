"""Approved functions are sourced before a run_r_code snippet executes."""

import asyncio

import pytest

from src.mcp_server import main, utils
from src.improvements import paths


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    return tmp_path


def test_setup_sources_every_approved_function(root, monkeypatch):
    lib = paths.r_lib_dir("local")
    (lib / "abc.R").write_text("smartcyto_ufn_abc <- function(seurat_obj) seurat_obj\n")

    captured = {}

    async def fake(*args, **kwargs):
        captured.update(kwargs)
        return {"content": 0}

    monkeypatch.setattr(main, "call_rfunction", fake)
    asyncio.run(main.run_r_code(code="ncol(seurat_obj)", session_id="s1"))

    setup = captured["setup"]
    assert f"source('{lib / 'abc.R'}')" in setup
    assert setup.index("source(") < setup.index("smartcyto_reload_seurat")
