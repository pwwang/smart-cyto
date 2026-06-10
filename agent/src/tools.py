import httpx
from langchain.tools import tool
from src.config import MCP_SERVER


@tool
def check_mcp():
    """Check if the MCP server (SC_MCP_SERVER) is provided and alive"""
    url = MCP_SERVER
    if not url:
        return (
            "SC_MCP_SERVER is not configured, "
            "local MCP server using stdio transport will be used. "
            "This means the computaion and data must stay local."
        )

    response = httpx.get(url, timeout=5)
    if response.status_code < 500:
        return f"MCP server at {url} is alive (status {response.status_code})."
    else:
        raise ValueError(
            f"MCP server at {url} responded with error "
            f"(status {response.status_code})."
        )
