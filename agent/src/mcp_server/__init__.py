"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.

When imported in the MCP server subprocess (__is_mcp_server is set), the
client-side code (MultiServerMCPClient, get_tools) is skipped.
"""
import os
import sys
import asyncio
import logging
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from langchain_mcp_adapters.interceptors import MCPToolCallRequest
from src.config import MCP_SERVER

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# MCP tool interceptor — injects session_id from the LangGraph thread_id
# ---------------------------------------------------------------------------


async def _inject_session_id(
    request: MCPToolCallRequest,
    handler,
) -> str:
    """Inject ``session_id`` from the LangGraph runtime's thread_id.

    The thread_id originates from ``RunnableConfig.configurable.thread_id``
    and is exposed via ``runtime.execution_info.thread_id``.  This interceptor
    ensures every MCP tool call receives the correct session identifier
    without the LLM needing to know or provide it.
    """
    thread_id = ""
    runtime = getattr(request, "runtime", None)
    if runtime is not None:
        exec_info = getattr(runtime, "execution_info", None)
        if exec_info is not None:
            thread_id = getattr(exec_info, "thread_id", "") or ""

    modified = request.override(
        args={**request.args, "session_id": thread_id}
    )
    _log.info(
        f"Tool call ({modified.server_name}): {modified.name}, "
        f"Arguments: {modified.args}"
    )
    return await handler(modified)


# True when this module is imported inside the MCP server subprocess.
# The subprocess env includes __MCP_SERVER=1 set by _connection() below.
_IS_MCP_SERVER = os.environ.get("__MCP_SERVER") == "1"

# Server-side: lightweight import — just the FastMCP instance for mcp.run().
# Client-side: also imports config for MCP_SERVER URL detection.
if _IS_MCP_SERVER:
    # Don't import .main here — runpy needs to exec it as __main__.
    mcp_servers: list[FastMCP] = []
else:
    from .main import mcp as main_mcp
    from .discover_dataset import mcp as dd_mcp
    mcp_servers: list[FastMCP] = [main_mcp, dd_mcp]


def _mount_path_to_slug(mount_path: str):
    """Convert mount_path of an MCP server to a slug"""
    return mount_path.lstrip('/')


def _connection() -> dict:
    """Build the MCP connection config based on SC_MCP_SERVER env var.

    If SC_MCP_SERVER is set, use it as a streamable HTTP URL
    (the MCP server is running externally).
    Otherwise, use STDIO transport — the agent spawns the MCP
    server as a subprocess.
    """
    url = MCP_SERVER
    if url:
        _log.info(f"[MCP] Using streamable HTTP transport: {url}")
        return {
            f"smart-cyto-{_mount_path_to_slug(mcp.settings.mount_path)}": {
                "transport": "streamable-http",
                "url": f"{url}{mcp.settings.mount_path}",
            }
            for mcp in mcp_servers
        }

    # STDIO: run the MCP server as `python -m src.mcp_server.main` from the
    # agent/ directory so that `src` is discoverable as a Python package.
    # The MCP SDK's get_default_environment() only inherits a whitelist of
    # safe env vars, so we explicitly pass SC_* vars that config.py needs.
    agent_dir = str(Path(__file__).resolve().parent.parent.parent)
    env = {k: v for k, v in os.environ.items() if k.startswith("SC_")}
    env["__MCP_SERVER"] = "1"  # signal the subprocess to skip client init
    _log.info("[MCP] Using STDIO transport (subprocess)")
    return {
        f"smart-cyto-{_mount_path_to_slug(mcp.settings.mount_path)}": {
            "transport": "stdio",
            "command": sys.executable,
            "args": [
                "-m",
                f"src.mcp_server.{_mount_path_to_slug(mcp.settings.mount_path)}",
            ],
            "cwd": agent_dir,
            "env": env,
        } for mcp in mcp_servers
    }


_client = None


def _get_client():
    """Lazily initialize the MultiServerMCPClient (skipped in MCP server subprocess)."""
    global _client
    if _client is None and not _IS_MCP_SERVER:
        from langchain_mcp_adapters.client import MultiServerMCPClient
        _client = MultiServerMCPClient(
            _connection(),
            tool_interceptors=[_inject_session_id],
        )
    return _client


def get_tools(agent: str):
    """Get the tools for an MCP server."""
    if _IS_MCP_SERVER:
        return []  # server-side: no tools to return
    client = _get_client()
    if client is None:
        return []
    return asyncio.run(client.get_tools(server_name=agent))
