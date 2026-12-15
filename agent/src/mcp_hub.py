"""Entrypoint for the single-origin MCP hub (`python -m src.mcp_hub`)."""

import os

os.environ["__MCP_SERVER"] = "1"

from src.mcp_server.hub import main  # noqa: E402

if __name__ == "__main__":
    main()
