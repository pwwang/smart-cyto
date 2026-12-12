"""Instrumentation must not change the tool schema the agent sees."""

import asyncio

from src.mcp_server import main


def test_run_r_code_keeps_its_parameters():
    tools = asyncio.run(main.mcp.list_tools())
    by_name = {t.name: t for t in tools}
    assert set(by_name["run_r_code"].inputSchema["properties"]) == {"code", "session_id"}
    assert set(by_name["call_seurat_function"].inputSchema["properties"]) == {
        "function_name", "params", "session_id"
    }
