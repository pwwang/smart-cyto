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
import csv
import io
import json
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


def _session_has_files(session_id: str) -> bool:
    """Whether the session has anything on disk (a transcript's artifacts).

    Presence of the directory alone is not enough — an empty one is what a
    session that never ran anything leaves behind. Only the top level is
    looked at: one entry is all the caller needs, and the walk that lists
    them already exists at ``/artifacts/{session_id}``.
    """
    try:
        return next(session_directory(session_id).iterdir(), None) is not None
    except OSError:
        return False  # missing, unreadable, or not a directory
    except HTTPException:
        # An id that cannot address a session directory (a multi-part or ".."
        # one — POST /sessions accepts an explicit thread_id) is a row with
        # nothing on disk, not a reason to fail the whole listing.
        return False


@app.get("/sessions")
async def handle_list_sessions(request: Request):
    limit = int(request.query_params.get("limit", 50))
    offset = int(request.query_params.get("offset", 0))

    def _list() -> list[dict]:
        # A session driven straight through the platform API never bumps
        # updated_at, so its row alone can't say whether it is empty. The
        # filesystem can — and the UI needs that to tell an unused row from
        # a real session whose transcript it cannot load.
        rows = list_sessions(limit=limit, offset=offset)
        for row in rows:
            row["has_files"] = _session_has_files(row["thread_id"])
        return rows

    return JSONResponse(await asyncio.to_thread(_list))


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
    ".md": "markdown",
    ".markdown": "markdown",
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
# GET /artifacts/{session_id}/preview?path=<rel_path> — the head of one artifact
# ---------------------------------------------------------------------------

# Read budget. A preview is a glance, never the file: whatever its size, at
# most this many bytes come off disk.
PREVIEW_MAX_BYTES = 64 * 1024

# Table previews carry at most this many data rows (the header is extra), so
# the 18k-row marker table comes back as a screenshot-sized document.
PREVIEW_MAX_ROWS = 50

# Kinds whose bytes are text the browser can show. `plot` renders from its
# `url` (the panel already does that) and `object`/`internal` are the big
# binary files — qs2, RDS, the SQLite queue — so none of the three is read.
_PREVIEWABLE_KINDS = {"table", "report", "data", "log", "markdown"}

_TABLE_DELIMITERS = {".csv": ",", ".tsv": "\t"}


def _preview_path(session_id: str, rel_path: str) -> Path:
    """Resolve a listing `rel_path` against the session root, or refuse it.

    The path arrives from the browser, so it is treated as hostile: absolute
    paths, any `..` segment, and anything resolving outside the session are
    refused before the filesystem is touched. Like the listing, containment is
    checked on the **resolved** path — that is what drops a symlink pointing
    out of the session.
    """
    parts = Path(rel_path).parts
    if not rel_path or Path(rel_path).is_absolute() or ".." in parts:
        raise HTTPException(400, "Invalid path")
    session_dir = session_directory(session_id).resolve()
    path = (session_dir / rel_path).resolve()
    if not path.is_relative_to(session_dir):
        raise HTTPException(400, "Invalid path")
    return path


def _pretty_json(text: str) -> str:
    """Pretty-print a JSON head, or leave it raw when it does not parse.

    A head cut by the byte cap never parses, which is the common case for the
    big files — the raw text is the honest answer there.
    """
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except ValueError:
        return text


def _parse_table(
    text: str, suffix: str, cut: bool
) -> tuple[list[str], list[list[str]], int]:
    """Split a table head into (header, rows, data rows present in the head).

    Parsing is `csv.reader` with the delimiter chosen by extension, so
    RFC-4180 quoting and embedded delimiters are handled by the stdlib rather
    than by a split on the raw text. What it is *not* is a full CSV parser
    over the whole file: the head is what was read, so a quoted field spanning
    the byte cap arrives unterminated — that raises, and the naive fallback
    below keeps the rows that did parse.
    """
    delimiter = _TABLE_DELIMITERS.get(suffix, ",")
    try:
        parsed = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error:
        parsed = [line.split(delimiter) for line in text.splitlines()]
    if cut and parsed:
        parsed.pop()  # the byte cap cut this row mid-field — show no half row
    header = parsed[0] if parsed else []
    body = parsed[1:]
    return header, body, len(body)


def preview_artifact(path: Path, rel_path: str) -> dict:
    """Describe the head of one artifact, in the shape its kind calls for.

    Never reads more than `PREVIEW_MAX_BYTES` off disk, and refuses the
    binary-looking kinds without reading them at all — the 382 MB qs2 is the
    case that rule exists for.
    """
    size = path.stat().st_size
    kind = classify_artifact(path.name)
    base = {
        "previewable": False,
        "kind": kind,
        "rel_path": rel_path.replace(os.sep, "/"),
        "size": size,
        "total_size": size,
        "mime": mimetypes.guess_type(path.name)[0],
        "truncated": False,
        "bytes_read": 0,
        "lines_shown": 0,
    }
    if kind not in _PREVIEWABLE_KINDS:
        return {**base, "reason": "unsupported"}

    with path.open("rb") as handle:
        head = handle.read(PREVIEW_MAX_BYTES)
    bytes_read = len(head)
    by_bytes = bytes_read < size
    # A NUL byte, or a byte no UTF-8 sequence produces: not text, and not
    # something to hand the browser as such.
    if b"\x00" in head:
        return {**base, "bytes_read": bytes_read, "reason": "binary"}
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError:
        return {**base, "bytes_read": bytes_read, "reason": "binary"}

    result = {
        **base,
        "previewable": True,
        "truncated": by_bytes,
        "bytes_read": bytes_read,
    }
    if kind == "table":
        header, body, data_lines = _parse_table(text, path.suffix.lower(), by_bytes)
        rows = body[:PREVIEW_MAX_ROWS]
        result.update(
            columns=header,
            rows=rows,
            # A line of a table is the header plus one data row.
            lines_shown=len(rows) + (1 if header else 0),
            truncated=by_bytes or len(rows) < data_lines,
        )
        if not by_bytes:
            result["total_lines"] = data_lines + (1 if header else 0)
    else:
        if kind == "data":
            text = _pretty_json(text)
        lines = text.splitlines()
        result.update(text=text, lines_shown=len(lines))
        if not by_bytes:
            # Counted only because the whole file is already in hand — a
            # preview never scans to the end just to report a line count.
            result["total_lines"] = len(lines)
    return result


@app.get("/artifacts/{session_id}/preview")
async def handle_preview_artifact(session_id: str, path: str = ""):
    def _read() -> dict:
        # Both the validation and the read go through the thread, like every
        # other filesystem call here: `langgraph dev` wraps the app in
        # blockbuster, and `Path.resolve()` is a blocking `os.readlink` the
        # moment a path component is a symlink.
        target = _preview_path(session_id, path)
        if not target.is_file():
            raise HTTPException(404, "Artifact not found")
        return preview_artifact(target, path)

    return JSONResponse(await asyncio.to_thread(_read))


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
