"""Session artifacts, served from wherever the files live.

The agent host and the MCP servers deploy separately, so the session files
(qs2, plots, tables, reports) live on the MCP server's disk. This module is
the single source of truth for reading them: the listing walk, the preview,
the ``/resource`` containment rule, and the HTTP routes that mirror the
agent's endpoints byte-for-byte when the agent proxies here (``SC_MCP_SERVER``
set). The agent runs the same logic locally when it is not.

Registered from ``main`` only — the main server owns the artifacts.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response

from src.config import WORKDIR
from src.mcp_server import identity, utils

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


class ArtifactError(Exception):
    """A refusal with an HTTP status — the routes answer with it verbatim."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def classify_artifact(name: str) -> str:
    """Map a filename to its artifact kind (see `_ARTIFACT_KINDS`)."""
    return _ARTIFACT_KINDS.get(Path(name).suffix.lower(), "internal")


def is_allowed_resource(file_path: Path, uid: str | None = None) -> bool:
    """Only files under the active user's own root may be served.

    Named users are confined to ``MCP_WORKDIR/users/<user_id>``; ``local`` uses
    the legacy ``MCP_WORKDIR`` (excluding ``users/``) or ``WORKDIR``.
    """
    resolved = file_path.resolve()
    uid = uid if uid is not None else identity.current_user()
    if uid != "local":
        return resolved.is_relative_to(identity.user_root(uid).resolve())
    mcp_root = Path(utils.MCP_WORKDIR).resolve()
    if resolved.is_relative_to(mcp_root):
        return not resolved.is_relative_to(mcp_root / "users")
    return resolved.is_relative_to(Path(WORKDIR).resolve())


def _session_belongs_to_other_user(session_id: str, uid: str) -> bool:
    """Return True if ``session_id`` has a row in the local sessions DB owned by another user."""
    try:
        from src.sqlite_checkpointer import _db_path, get_session

        if not Path(_db_path()).is_file():
            return False
        row = get_session(session_id)
        return row is not None and row.get("user_id") not in (None, uid)
    except Exception:
        return False


def session_directory(session_id: str) -> Path:
    """The per-session directory the MCP tools write into (never created).

    The id arrives as a path segment, so anything that could climb out of
    ``.smart-cyto`` or belongs to a different user is refused before joining.
    """
    try:
        utils.validate_session_id(session_id)
    except ValueError:
        raise ArtifactError(404, "Session not found") from None
    uid = identity.effective_user(session_id)
    if _session_belongs_to_other_user(session_id, uid):
        raise ArtifactError(404, "Session not found")
    return identity.user_root(uid) / ".smart-cyto" / session_id


def collect_artifacts(session_dir: Path, uid: str | None = None) -> list[dict]:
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
                if not path.is_file() or not is_allowed_resource(path, uid):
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


def list_artifacts(session_id: str) -> list[dict]:
    """The session's artifact listing; an unknown session lists nothing."""
    root = session_directory(session_id)
    return collect_artifacts(root, identity.effective_user(session_id))


def has_artifacts(session_id: str) -> bool:
    """Whether the session has anything on disk (a transcript's artifacts).

    Presence of the directory alone is not enough — an empty one is what a
    session that never ran anything leaves behind. Only the top level is
    looked at: one entry is all the caller needs.
    """
    try:
        return next(session_directory(session_id).iterdir(), None) is not None
    except (OSError, ArtifactError):
        # Missing, unreadable, or an id that cannot address a session
        # directory ("a/b", "..") — a session with nothing on disk.
        return False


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
        raise ArtifactError(400, "Invalid path")
    session_dir = session_directory(session_id).resolve()
    path = (session_dir / rel_path).resolve()
    if not path.is_relative_to(session_dir):
        raise ArtifactError(400, "Invalid path")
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


def read_preview(session_id: str, rel_path: str) -> dict:
    """The session's preview for `rel_path`; a missing file is a 404."""
    target = _preview_path(session_id, rel_path)
    if not target.is_file():
        raise ArtifactError(404, "Artifact not found")
    return _preview(target, rel_path)


def _preview(path: Path, rel_path: str) -> dict:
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


def _migrated_resource(file_path: Path, uid: str) -> Path | None:
    """The named user's copy of a legacy ``local`` resource path, if any.

    Sessions created before per-user isolation carry ``/resource/.../.smart-cyto/
    <session_id>/...`` links written under ``local``'s root. When the session
    and its directory move into ``users/<uid>``, the transcript keeps the old
    URL, so the relative path is looked up under the caller's own root. The
    legacy path must address one session directory (no ``..``), and it must
    not be a session owned by someone else; everything else is left alone.
    """
    if ".." in file_path.parts:
        return None
    legacy_root = Path(os.path.normpath(Path(utils.MCP_WORKDIR) / ".smart-cyto"))
    try:
        rel = Path(os.path.normpath(file_path)).relative_to(legacy_root)
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) < 2 or parts[0] in (".", ".."):
        return None
    session_id, rest = parts[0], parts[1:]
    if _session_belongs_to_other_user(session_id, uid):
        return None

    sessions_root = identity.user_root(uid) / ".smart-cyto"
    candidate = (sessions_root / session_id / Path(*rest)).resolve()
    if (
        is_allowed_resource(candidate)
        and candidate.is_file()
        and candidate.is_relative_to((sessions_root / session_id).resolve())
    ):
        return candidate
    return None


#: Prefix of the session-relative /resource form a report embeds
#: (``/resource/.smart-cyto/<session_id>/<file>``). It resolves on any host,
#: unlike an absolute filesystem path.
_SESSION_RELATIVE_PREFIX = ".smart-cyto/"


def resource_file(path: str) -> Path:
    """The file ``/resource/{path}`` names, or the refusal matching it.

    Two forms are accepted. An absolute filesystem path (``home/.../x.png``)
    is the historical form and only resolves on a host that shares the
    filesystem with the app. A session-relative form
    (``.smart-cyto/<session_id>/<file>``) is what a report embeds, and it
    resolves on any host because it is anchored to the active user's root.
    """
    if path.startswith(_SESSION_RELATIVE_PREFIX):
        rest = path[len(_SESSION_RELATIVE_PREFIX):]
        session_id, _, rel = rest.partition("/")
        if not session_id or not rel:
            raise ArtifactError(404, "Resource not found")
        # Refuse a climbing or absolute segment outright. Checking containment
        # against the *user root* is not enough: ``sess-1/../../secret.txt``
        # leaves the session but is still inside the user's own root, so a
        # root-level check would serve a sibling session's file.
        rel_path = Path(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ArtifactError(403, "Forbidden")
        base = session_directory(session_id)
        file_path = base / rel_path
        if not file_path.resolve().is_relative_to(base.resolve()):
            raise ArtifactError(403, "Forbidden")
        if not is_allowed_resource(file_path):
            raise ArtifactError(403, "Forbidden")
        if not file_path.is_file():
            raise ArtifactError(404, "Resource not found")
        return file_path

    # The URL path may not have a leading / (e.g. /resource/home/.../4.png).
    # Restore the absolute filesystem path.
    if not path.startswith("/"):
        path = "/" + path
    file_path = Path(path)
    if not is_allowed_resource(file_path):
        uid = identity.current_user()
        if uid != "local":
            migrated = _migrated_resource(file_path, uid)
            if migrated is not None:
                return migrated
        raise ArtifactError(403, "Forbidden")
    if not file_path.is_file():
        raise ArtifactError(404, "Resource not found")
    return file_path


def file_response(file_path: Path, head: bool = False) -> FileResponse:
    """A file streamed from disk (never buffered), ranged like FileResponse.

    ``head`` answers a HEAD: the same status and headers, no body read.
    """
    media_type, _ = mimetypes.guess_type(str(file_path))
    response = FileResponse(
        file_path,
        media_type=media_type or "application/octet-stream",
    )
    if head:
        response.method = "HEAD"
    return response


# ---------------------------------------------------------------------------
# Tools — the JSON shapes of the agent's endpoints
# ---------------------------------------------------------------------------


def register_tools(mcp: FastMCP) -> None:
    """Register the artifact tools on ``mcp``."""

    @mcp.tool()
    async def list_artifacts_tool(session_id: str = "") -> list[dict]:
        """List the files a session has generated.

        Args:
            session_id: Session ID provided in your task description.

        Returns:
            One entry per file — ``name``, ``rel_path``, ``url`` (a
            ``/resource/`` path), ``kind``, ``ext``, ``size``, ``mtime``.
        """
        return await asyncio.to_thread(list_artifacts, session_id)

    @mcp.tool()
    async def preview_artifact(session_id: str = "", path: str = "") -> dict:
        """Describe the head of one of a session's artifacts.

        Args:
            session_id: Session ID provided in your task description.
            path: The artifact's ``rel_path`` from ``list_artifacts_tool``.

        Returns:
            The preview: a table's ``columns``/``rows``, a text file's head
            ``text``, or ``previewable: false`` with a ``reason``.
        """
        try:
            return await asyncio.to_thread(read_preview, session_id, path)
        except ArtifactError as e:
            return {"error": e.detail, "status": e.status_code}


# ---------------------------------------------------------------------------
# HTTP routes — what the agent proxies to when it runs remotely
# ---------------------------------------------------------------------------


def register_routes(mcp: FastMCP) -> None:
    """Register ``/resource`` and ``/artifacts`` on ``mcp``'s HTTP app."""
    # A custom route's path is absolute in the server's app, not relative to
    # its mount_path, so the routes carry it themselves: the agent reaches
    # them at ``{SC_MCP_SERVER}/main/...`` — the same base as the tools.
    prefix = mcp.settings.mount_path.rstrip("/")

    @mcp.custom_route(prefix + "/resource/{path:path}", methods=["GET", "HEAD"])
    async def resource(request: Request) -> Response:
        try:
            path: Path = await asyncio.to_thread(resource_file, request.path_params["path"])
            return file_response(path, head=request.method == "HEAD")
        except ArtifactError as e:
            return Response(e.detail, status_code=e.status_code)

    @mcp.custom_route(prefix + "/artifacts/{session_id}", methods=["GET"])
    async def artifacts(request: Request) -> Response:
        try:
            listing = await asyncio.to_thread(list_artifacts, request.path_params["session_id"])
            return JSONResponse(listing)
        except ArtifactError as e:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code)

    @mcp.custom_route(prefix + "/artifacts/{session_id}/exists", methods=["GET"])
    async def artifacts_exists(request: Request) -> Response:
        has_files = await asyncio.to_thread(has_artifacts, request.path_params["session_id"])
        return JSONResponse({"has_files": has_files})

    @mcp.custom_route(prefix + "/artifacts/{session_id}/preview", methods=["GET"])
    async def preview(request: Request) -> Response:
        try:
            # Both the validation and the read run off the event loop, like
            # every other filesystem call (`Path.resolve()` blocks the moment
            # a path component is a symlink).
            body = await asyncio.to_thread(
                read_preview, request.path_params["session_id"],
                request.query_params.get("path", ""),
            )
            return JSONResponse(body)
        except ArtifactError as e:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code)


def register(mcp: FastMCP) -> None:
    identity.install(mcp)
    register_tools(mcp)
    register_routes(mcp)
