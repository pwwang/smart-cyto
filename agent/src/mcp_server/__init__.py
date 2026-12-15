"""Simple MCP server providing utility tools for the smart-cyto agent.

Uses FastMCP with streamable HTTP transport. Tools are loaded by the
agent via langchain-mcp-adapters MultiServerMCPClient.

When imported in the MCP server subprocess (__is_mcp_server is set), the
client-side code (MultiServerMCPClient, get_tools) is skipped.
"""
from __future__ import annotations
from typing import TYPE_CHECKING

import os
import sys
import asyncio
import logging
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from langchain_mcp_adapters.interceptors import MCPToolCallRequest
from src import config as _config
from src.config import MCP_SERVER

_INITIAL_MCP_SERVER = MCP_SERVER

if TYPE_CHECKING:
    from langchain_mcp_adapters.client import MultiServerMCPClient

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# MCP tool interceptor — injects session_id from the LangGraph thread_id
# ---------------------------------------------------------------------------


async def _inject_session_id(
    request: MCPToolCallRequest,
    handler,
) -> str:
    """Inject ``session_id`` from the LangGraph runtime's thread_id.

    Resolution order:
    1. ``runtime.config.configurable.session_id`` — set by the parent agent
       when spawning an async subagent, so the subagent shares the parent's
       session-scoped data (sample table, working directory, etc.).
    2. ``runtime.execution_info.thread_id`` — the current graph run's
       thread_id.  Used when no explicit ``session_id`` is configured
       (e.g. the main agent).

    The interceptor ensures every MCP tool call receives the correct session
    identifier without the LLM needing to know or provide it.
    """
    thread_id = ""
    user_id = ""
    runtime = getattr(request, "runtime", None)
    if runtime is not None:
        # Check for parent session_id in config first (set when subagent is spawned)
        config = getattr(runtime, "config", None) or {}
        configurable = config.get("configurable", {}) if isinstance(config, dict) else {}
        thread_id = configurable.get("session_id", "")
        user_id = str(configurable.get("user_id") or "")

        if not thread_id:
            # Fall back to the current thread's thread_id
            exec_info = getattr(runtime, "execution_info", None)
            if exec_info is not None:
                thread_id = getattr(exec_info, "thread_id", "") or ""

    overrides: dict = {"args": {**request.args, "session_id": thread_id}}
    if user_id:
        overrides["headers"] = {**(request.headers or {}), "x-smart-cyto-user": user_id}
    modified = request.override(**overrides)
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
    from .prepare_dataset import mcp as pd_mcp
    from .visualize_sampletable import mcp as vs_mcp
    from .seurat_qc import mcp as sqc_mcp
    from .seurat_prep import mcp as sp_mcp
    mcp_servers: list[FastMCP] = [main_mcp, dd_mcp, pd_mcp, vs_mcp, sqc_mcp, sp_mcp]


def _mount_path_to_slug(mount_path: str):
    """Convert mount_path of an MCP server to a slug"""
    return mount_path.lstrip('/')


def _mcp_server_url() -> str:
    """Resolve SC_MCP_SERVER live while honoring monkeypatches of MCP_SERVER."""
    if MCP_SERVER != _INITIAL_MCP_SERVER:
        return MCP_SERVER.strip().rstrip("/")
    return os.environ.get("SC_MCP_SERVER", "").strip().rstrip("/")


def remote_base(mount_path: str = "/main") -> str | None:
    """Where a server's HTTP app lives when SC_MCP_SERVER is set, else None.

    The single place the ``{SC_MCP_SERVER}{mount_path}`` URL is built — the
    tools (``_connection``) and the agent's session-file proxy both use it.
    """
    base = _mcp_server_url()
    return f"{base}{mount_path}" if base else None


def _connection() -> dict:
    """Build the MCP connection config based on SC_MCP_SERVER env var.

    If SC_MCP_SERVER is set, use it as a streamable HTTP URL
    (the MCP server is running externally).
    Otherwise, use STDIO transport — the agent spawns the MCP
    server as a subprocess. Never consults SC_MCP_COMPUTE_MODE.
    """
    base = _mcp_server_url()
    if base:
        _log.info(f"[MCP] Using streamable HTTP transport: {base}")
        token = _config.mcp_token()
        entries: dict[str, dict] = {}
        for mcp in mcp_servers:
            entry: dict = {
                "transport": "streamable-http",
                "url": remote_base(mcp.settings.mount_path),
            }
            if token:
                entry["headers"] = {"Authorization": f"Bearer {token}"}
            entries[f"smart-cyto-{_mount_path_to_slug(mcp.settings.mount_path)}"] = entry
        return entries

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


def get_client() -> MultiServerMCPClient:
    """Lazily initialize the MultiServerMCPClient (skipped in MCP server subprocess)."""
    global _client
    if _client is None and not _IS_MCP_SERVER:
        from langchain_mcp_adapters.client import MultiServerMCPClient
        _client = MultiServerMCPClient(
            _connection(),
            tool_interceptors=[_inject_session_id],
        )

    return _client  # type: ignore


def get_tools(agent: str):
    """Get the tools for an MCP server.

    Runs at import time: every graph-import path (main agent, subagents)
    needs the tool schemas synchronously, so an asyncio.run here is the
    intended blocking entry point.
    """
    if _IS_MCP_SERVER:
        return []  # server-side: no tools to return
    client = get_client()
    if client is None:
        return []
    return asyncio.run(client.get_tools(server_name=agent))
