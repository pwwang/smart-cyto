"""Entrypoint for the token CLI (`python -m src.mcp_token`)."""

import os

os.environ["__MCP_SERVER"] = "1"

from src.mcp_server.token_cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
