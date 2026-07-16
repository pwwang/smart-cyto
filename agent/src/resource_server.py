"""FastAPI app providing endpoints for UI to display/download remote-hosted MCP server-end resources

Mounted by langgraph.json via ``"http": {"resource_app": "./src/resource_server.py:app}``.
"""
from __future__ import annotations

import io
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.exceptions import HTTPException
from src.mcp_server import get_client

app = FastAPI(title="Resource Server", version="0.1.0")


@app.get("/resource/{path:path}")
async def handle_get_resource(path: str):
    # The URL path may not have a leading / (e.g. /resource/home/.../4.png).
    # Restore the absolute filesystem path for the MCP resource URI.
    if not path.startswith("/"):
        path = "/" + path
    client = get_client()
    blobs = await client.get_resources(
        "smart-cyto-visualize_sampletable",
        uris=[f"plots://{path}"]
    )

    if not blobs:
        raise HTTPException(404, "Resource not found")

    data = blobs[0].as_bytes()

    return StreamingResponse(
        io.BytesIO(data),
        media_type=blobs[0].mimetype or "application/octet-stream"
    )
