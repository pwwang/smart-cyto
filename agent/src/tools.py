import os

import httpx
from langchain.tools import tool
from src import config
from src.config import MCP_SERVER

_INITIAL_MCP_SERVER = MCP_SERVER


def _mcp_server_url() -> str:
    """Resolve SC_MCP_SERVER live while honoring monkeypatches of MCP_SERVER."""
    if MCP_SERVER != _INITIAL_MCP_SERVER:
        return MCP_SERVER.strip().rstrip("/")
    return os.environ.get("SC_MCP_SERVER", "").strip().rstrip("/")


@tool
def check_mcp():
    """Check if the MCP server (SC_MCP_SERVER) is provided and alive"""
    url = _mcp_server_url()
    if not url:
        return (
            "SC_MCP_SERVER is not configured, "
            "local MCP server using stdio transport will be used. "
            "This means the computaion and data must stay local."
        )

    headers: dict[str, str] = {}
    token = config.mcp_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    response = httpx.get(f"{url}/health", headers=headers, timeout=5)
    if response.status_code == 200:
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("hostname"):
            return (
                f"MCP hub at {url} is alive: hostname={data.get('hostname')} "
                f"compute_mode={data.get('compute_mode')} "
                f"uptime_s={data.get('uptime_s')} "
                f"active_daemons={data.get('active_daemons')}."
            )
    if response.status_code in (401, 403):
        raise ValueError(
            f"MCP server at {url} authentication failed "
            f"(status {response.status_code}); check SC_MCP_TOKEN."
        )
    if response.status_code == 404:
        response = httpx.get(url, headers=headers, timeout=5)
        if response.status_code in (401, 403):
            raise ValueError(
                f"MCP server at {url} authentication failed "
                f"(status {response.status_code}); check SC_MCP_TOKEN."
            )
    if response.status_code < 500:
        return f"MCP server at {url} is alive (status {response.status_code})."
    else:
        raise ValueError(
            f"MCP server at {url} responded with error "
            f"(status {response.status_code})."
        )
