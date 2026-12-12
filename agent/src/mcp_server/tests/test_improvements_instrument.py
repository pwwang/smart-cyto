"""recorded_tool preserves the signature and journals the outcome."""

import asyncio

import pytest

from src.mcp_server import utils
from src.improvements import detect, instrument, journal


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "MCP_WORKDIR", str(tmp_path))
    detect._LAST_SCAN.clear()
    return tmp_path


def test_a_successful_call_is_recorded(root):
    @instrument.recorded_tool("demo_tool")
    async def demo(code: str = "", session_id: str = "") -> dict:
        return {"status": "success", "content": 1}

    asyncio.run(demo(code="ncol(seurat_obj)", session_id="s1"))
    row = journal.calls("local")[0]
    assert row["tool"] == "demo_tool"
    assert row["ok"] == 1
    assert row["code_norm"] == "ncol(seurat_obj)"


def test_a_failed_call_records_the_guard_class(root):
    @instrument.recorded_tool("demo_tool")
    async def demo(function_name: str = "", session_id: str = "") -> dict:
        return {"status": "error", "guard": "unknown_argument", "content": "unused argument"}

    asyncio.run(demo(function_name="FindClusters", session_id="s1"))
    row = journal.calls("local")[0]
    assert row["ok"] == 0
    assert row["error_class"] == "unknown_argument"
    assert row["function_name"] == "FindClusters"


def test_an_exception_is_recorded_and_re_raised(root):
    @instrument.recorded_tool("demo_tool")
    async def demo(session_id: str = "") -> dict:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        asyncio.run(demo(session_id="s1"))
    assert journal.calls("local")[0]["ok"] == 0


def test_the_original_signature_survives(root):
    import inspect

    @instrument.recorded_tool("demo_tool")
    async def demo(code: str = "", session_id: str = "") -> dict:
        """Docstring."""
        return {}

    assert list(inspect.signature(demo).parameters) == ["code", "session_id"]
    assert demo.__doc__ == "Docstring."


def test_a_call_without_a_session_creates_nothing(root):
    @instrument.recorded_tool("demo_tool")
    async def demo(code: str = "", session_id: str = "") -> dict:
        return {"status": "error", "content": "`session_id` is required."}

    asyncio.run(demo(code="ncol(seurat_obj)"))

    assert not (root / ".smart-cyto" / "improvements" / "improvements.db").exists()
