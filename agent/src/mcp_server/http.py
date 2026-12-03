"""``__main__`` runner shared by the five MCP servers.

Default is stdio — the transport the agent spawns as a subprocess. With
``--http`` (or ``SC_MCP_TRANSPORT=http``; ``SC_MCP_PORT`` / ``SC_MCP_HOST``
give the defaults) the same server runs over streamable HTTP instead, so the
agent can reach it at ``{SC_MCP_SERVER}{mount_path}``:

    python -m src.mcp_server.main --http --host 0.0.0.0 --port 8900
"""

from __future__ import annotations

import argparse
import os

from mcp.server.fastmcp import FastMCP


def run(mcp: FastMCP) -> None:
    parser = argparse.ArgumentParser(description=f"Run the {mcp.name} MCP server")
    parser.add_argument(
        "--http",
        action="store_true",
        default=os.environ.get("SC_MCP_TRANSPORT", "").strip().lower() == "http",
        help="serve streamable HTTP instead of stdio (or SC_MCP_TRANSPORT=http)",
    )
    parser.add_argument("--host", default=os.environ.get("SC_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("SC_MCP_PORT", "8900")))
    args = parser.parse_args()

    from src.mcp_server import identity

    if not args.http:
        # Trusted subprocess: no request header, resolve the user from the
        # session row instead (see identity.session_owner).
        identity.TRUST_SESSION_OWNER = True
        mcp.run(transport="stdio")
        return

    identity.install(mcp)
    mcp.settings.host = args.host
    mcp.settings.port = args.port
    mcp.run(transport="streamable-http")
