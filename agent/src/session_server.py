"""FastAPI app providing checkpointer-backed session endpoints.

Mounted by langgraph.json via ``"http": {"app": "./src/session_server.py:app"}``.
The Next.js sessions API proxies to these endpoints instead of the platform's
/threads endpoints, because thread metadata in the platform's in-memory store
is lost on restart.

SQLite calls are blocking so we delegate them to a thread pool via
``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import mimetypes
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from src.config import MCP_WORKDIR, WORKDIR
from src.sqlite_checkpointer import (
    delete_session,
    get_session,
    list_sessions,
    upsert_session,
)

app = FastAPI(title="Session Server", version="0.1.0")


# ---------------------------------------------------------------------------
# GET /sessions — list sessions
# ---------------------------------------------------------------------------


@app.get("/sessions")
async def handle_list_sessions(request: Request):
    limit = int(request.query_params.get("limit", 50))
    offset = int(request.query_params.get("offset", 0))
    return JSONResponse(await asyncio.to_thread(list_sessions, limit=limit, offset=offset))


# ---------------------------------------------------------------------------
# POST /sessions — create a new session (thread)
# ---------------------------------------------------------------------------


@app.post("/sessions")
async def handle_create_session(request: Request):
    body = await request.json() if await request.body() else {}
    thread_id = body.get("thread_id") or str(uuid.uuid4())
    name = _extract_name(body)

    def _create():
        return upsert_session(thread_id, name=name)

    session = await asyncio.to_thread(_create)
    return JSONResponse(session, status_code=201)


# ---------------------------------------------------------------------------
# GET /sessions/{thread_id} — get a single session
# ---------------------------------------------------------------------------


@app.get("/sessions/{thread_id}")
async def handle_get_session(thread_id: str):
    session = await asyncio.to_thread(get_session, thread_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse(session)


# ---------------------------------------------------------------------------
# PATCH /sessions/{thread_id} — update session metadata (e.g. name)
# ---------------------------------------------------------------------------


@app.patch("/sessions/{thread_id}")
async def handle_update_session(thread_id: str, request: Request):
    body = await request.json() if await request.body() else {}
    name = _extract_name(body)

    def _update():
        session = get_session(thread_id)
        if session is None:
            return upsert_session(thread_id, name=name)
        return upsert_session(thread_id, name=name)

    session = await asyncio.to_thread(_update)
    return JSONResponse(session)


# ---------------------------------------------------------------------------
# DELETE /sessions/{thread_id} — delete a session
# ---------------------------------------------------------------------------


@app.delete("/sessions/{thread_id}")
async def handle_delete_session(thread_id: str):
    ok = await asyncio.to_thread(delete_session, thread_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------------------
# GET /resource/{path:path} — serve MCP resources (plots, etc.)
# ---------------------------------------------------------------------------


def _is_allowed_resource(file_path: Path) -> bool:
    """Plots and data live under the working directory or the MCP data dir.

    Restricting to these two trees prevents the endpoint from serving
    arbitrary files from the agent host (e.g. /resource/etc/passwd).
    """
    resolved = file_path.resolve()
    return resolved.is_relative_to(Path(WORKDIR).resolve()) or resolved.is_relative_to(
        Path(MCP_WORKDIR).resolve()
    )


@app.get("/resource/{path:path}")
async def handle_get_resource(path: str):
    # The URL path may not have a leading / (e.g. /resource/home/.../4.png).
    # Restore the absolute filesystem path.
    if not path.startswith("/"):
        path = "/" + path
    file_path = Path(path)
    if not _is_allowed_resource(file_path):
        raise HTTPException(403, "Forbidden")
    if not file_path.is_file():
        raise HTTPException(404, "Resource not found")
    media_type, _ = mimetypes.guess_type(str(file_path))
    return FileResponse(
        file_path,
        media_type=media_type or "application/octet-stream",
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_name(body: dict) -> str | None:
    """Extract 'name' from {name: ...} or {metadata: {name: ...}}."""
    if "name" in body and body["name"] is not None:
        return str(body["name"])
    if isinstance(body.get("metadata"), dict):
        name = body["metadata"].get("name")
        if name is not None:
            return str(name)
    return None
