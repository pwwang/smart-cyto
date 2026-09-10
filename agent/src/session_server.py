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
import os
import uuid
from datetime import datetime, timezone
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
# GET /artifacts/{session_id} — list the files a session has generated
# ---------------------------------------------------------------------------

# How far below the session root the walk goes. Artifacts sit at the root
# (samples.tsv, seurat_object.qs2) or one directory down (the daemon's
# `{tag}-output/` plot directories); three leaves room for a nested run
# without letting the walk wander.
MAX_ARTIFACT_DEPTH = 3

# Extension → kind. Anything unlisted is `internal` (the SQLite job queue and
# its journals, qdrant stores, stray files) — what the UI tucks away.
_ARTIFACT_KINDS = {
    ".png": "plot",
    ".svg": "plot",
    ".jpg": "plot",
    ".jpeg": "plot",
    ".pdf": "plot",
    ".csv": "table",
    ".tsv": "table",
    ".xlsx": "table",
    ".qs2": "object",
    ".rds": "object",
    ".h5ad": "object",
    ".html": "report",
    ".json": "data",
    ".log": "log",
    ".txt": "log",
}


def classify_artifact(name: str) -> str:
    """Map a filename to its artifact kind (see `_ARTIFACT_KINDS`)."""
    return _ARTIFACT_KINDS.get(Path(name).suffix.lower(), "internal")


def session_directory(session_id: str) -> Path:
    """The per-session directory the MCP tools write into.

    Mirrors ``mcp_server.utils.workdir`` — same root, same layout, no second
    naming scheme. The id arrives as a path segment, so anything that could
    climb out of ``.smart-cyto`` is refused before it is joined on.
    """
    parts = Path(session_id).parts
    if len(parts) != 1 or parts[0] in (".", ".."):
        raise HTTPException(404, "Session not found")
    return Path(MCP_WORKDIR) / ".smart-cyto" / session_id


def collect_artifacts(session_dir: Path) -> list[dict]:
    """Walk a session directory and describe every file it holds.

    Filenames are not fixed beyond `seurat_object.qs2`/`.json`: the plot
    directory is named after the daemon tag, the QC report is written beside
    the plots, and new tools add new files. So the listing is the walk plus a
    classification, never a hardcoded file list.
    """
    root = Path(session_dir)
    if not root.is_dir():
        return []
    root = root.resolve()
    artifacts: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        if len(current.relative_to(root).parts) >= MAX_ARTIFACT_DEPTH:
            dirnames[:] = []  # depth cap — do not descend further
        for filename in filenames:
            try:
                path = (current / filename).resolve()
                # Same containment rule /resource/ serves under, tightened to
                # the session root — which is also what drops a symlink
                # pointing outside the session.
                if not path.is_file() or not _is_allowed_resource(path):
                    continue
                if not path.is_relative_to(root):
                    continue
                rel = path.relative_to(root)
                if len(rel.parts) > MAX_ARTIFACT_DEPTH:
                    continue
                stat = path.stat()
            except OSError:
                continue  # raced a write or a delete — skip, never fail the listing
            artifacts.append(
                {
                    "name": path.name,
                    "rel_path": str(rel),
                    "url": "/resource/" + str(path).lstrip("/"),
                    "kind": classify_artifact(path.name),
                    "ext": path.suffix.lower(),
                    "size": stat.st_size,
                    "mtime": datetime.fromtimestamp(
                        stat.st_mtime, timezone.utc
                    ).isoformat(),
                }
            )
    # Newest first — the artifact just written is the interesting one. ISO-8601
    # UTC sorts lexicographically, so the mtime string orders correctly.
    artifacts.sort(key=lambda a: (a["mtime"], a["rel_path"]), reverse=True)
    return artifacts


@app.get("/artifacts/{session_id}")
async def handle_list_artifacts(session_id: str):
    session_dir = session_directory(session_id)
    return JSONResponse(await asyncio.to_thread(collect_artifacts, session_dir))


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
