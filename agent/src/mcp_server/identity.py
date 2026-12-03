"""Per-request user identity for MCP servers: ContextVar, root mapping, ASGI middleware, admin routes."""

from __future__ import annotations

import asyncio
import contextvars
import hmac
import json
import os
import shutil
from contextlib import contextmanager
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Iterator

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from src import users

_CURRENT_USER: contextvars.ContextVar[str] = contextvars.ContextVar(
    "_smart_cyto_user", default=users.LOCAL_USER_ID
)


def validate_user_id(user_id: str) -> str:
    """Validate ``user_id`` is a single safe path segment."""
    parts = Path(user_id).parts if user_id else ()
    if (
        not user_id
        or len(parts) != 1
        or parts[0] in (".", "..")
        or "/" in user_id
        or "\\" in user_id
        or "\x00" in user_id
    ):
        raise ValueError(f"Invalid user id: {user_id!r}")
    return user_id


#: Set by the stdio runner: the agent spawns the subprocess, so there is no
#: request header to carry the user id. Resolve it from the sessions table.
TRUST_SESSION_OWNER = False


def current_user() -> str:
    """Return the active request's user id (defaults to ``'local'``)."""
    return _CURRENT_USER.get() or users.LOCAL_USER_ID


def session_owner(session_id: str) -> str | None:
    """Return the validated owner of ``session_id``'s row, or ``None``."""
    try:
        from src.sqlite_checkpointer import get_session

        row = get_session(session_id)
        user_id = (row or {}).get("user_id")
        return validate_user_id(user_id) if user_id is not None else None
    except Exception:
        return None


def effective_user(session_id: str) -> str:
    """The user id that owns session_id's files: the caller's identity, or (stdio only,
    when the caller is local and TRUST_SESSION_OWNER is on) the session row's owner."""
    uid = current_user()
    if uid == users.LOCAL_USER_ID and TRUST_SESSION_OWNER:
        owner = session_owner(session_id)
        if owner is not None and owner != users.LOCAL_USER_ID:
            return owner
    return uid


@contextmanager
def as_user(user_id: str) -> Iterator[str]:
    """Temporarily bind ``current_user()`` to ``user_id``."""
    uid = validate_user_id(user_id) if user_id != users.LOCAL_USER_ID else users.LOCAL_USER_ID
    token = _CURRENT_USER.set(uid)
    try:
        yield uid
    finally:
        _CURRENT_USER.reset(token)


def user_root(user_id: str | None = None) -> Path:
    """Return the filesystem root for ``user_id`` (or ``current_user()``).

    ``local`` uses the legacy ``MCP_WORKDIR`` layout; every other user is
    isolated under ``MCP_WORKDIR/users/<user_id>``.
    """
    from src.mcp_server import utils

    base = Path(utils.MCP_WORKDIR)
    uid = user_id if user_id is not None else current_user()
    if uid == users.LOCAL_USER_ID:
        return base
    validate_user_id(uid)
    return base / "users" / uid


def _parse_cookie(header_value: str, name: str) -> str | None:
    if not header_value:
        return None
    jar = SimpleCookie()
    try:
        jar.load(header_value)
    except Exception:
        return None
    morsel = jar.get(name)
    return morsel.value if morsel is not None else None


def _extract_bearer(header_value: str) -> str | None:
    if not header_value:
        return None
    parts = header_value.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


async def _send_json(send, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class IdentityMiddleware:
    """Pure ASGI middleware resolving the caller's user id into ``_CURRENT_USER``."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or ""
        # Admin routes enforce their own x-sc-admin-token check.
        if "/admin/" in path:
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin1").lower(): v.decode("latin1")
            for k, v in (scope.get("headers") or [])
        }
        mode = users.auth_mode()
        uid: str | None = None

        if mode == "off":
            uid = users.LOCAL_USER_ID
        else:
            bearer = _extract_bearer(headers.get("authorization", ""))
            if bearer is not None:
                resolved = await asyncio.to_thread(users.resolve_token, bearer)
                if resolved is None:
                    await _send_json(send, 401, {"detail": "Invalid token"})
                    return
                uid = resolved["id"]
            elif (
                os.environ.get("SC_TRUST_AGENT_HEADER") == "1"
                and headers.get("x-smart-cyto-user", "").strip()
            ):
                candidate = headers["x-smart-cyto-user"].strip()
                try:
                    uid = validate_user_id(candidate)
                except ValueError:
                    await _send_json(send, 400, {"detail": "Invalid user header"})
                    return
            else:
                cookie_tok = _parse_cookie(headers.get("cookie", ""), users.SESSION_COOKIE)
                if cookie_tok:
                    resolved = await asyncio.to_thread(users.resolve_token, cookie_tok)
                    if resolved is not None:
                        uid = resolved["id"]
                    elif mode == "required":
                        await _send_json(send, 401, {"detail": "Invalid or expired session"})
                        return
                if uid is None:
                    if mode == "required":
                        await _send_json(send, 401, {"detail": "Authentication required"})
                        return
                    uid = users.LOCAL_USER_ID

        token = _CURRENT_USER.set(uid)
        try:
            await self.app(scope, receive, send)
        finally:
            _CURRENT_USER.reset(token)


def install(mcp: FastMCP) -> None:
    """Wrap ``mcp.streamable_http_app`` so HTTP requests always run through ``IdentityMiddleware``."""
    if getattr(mcp, "_sc_identity_installed", False):
        return
    orig = mcp.streamable_http_app

    def _wrapped():
        starlette_app = orig()
        starlette_app.add_middleware(IdentityMiddleware)
        return starlette_app

    mcp.streamable_http_app = _wrapped  # type: ignore[method-assign]
    mcp._sc_identity_installed = True  # type: ignore[attr-defined]


def _check_admin_token(request: Request) -> Response | None:
    expected = os.environ.get("SC_INTERNAL_TOKEN", "").strip()
    provided = request.headers.get("x-sc-admin-token", "")
    if not expected or not hmac.compare_digest(provided, expected):
        return JSONResponse({"detail": "Forbidden"}, status_code=403)
    return None


def register_admin_routes(mcp: FastMCP) -> None:
    """Register ``GET /main/admin/users`` and ``DELETE /main/admin/users/{id}``."""
    prefix = mcp.settings.mount_path.rstrip("/")

    @mcp.custom_route(prefix + "/admin/users", methods=["GET"])
    async def admin_list_users(request: Request) -> Response:
        denied = _check_admin_token(request)
        if denied is not None:
            return denied
        all_users = await asyncio.to_thread(users.list_users)
        return JSONResponse(all_users)

    @mcp.custom_route(prefix + "/admin/users/{user_id}", methods=["DELETE"])
    async def admin_delete_user(request: Request) -> Response:
        denied = _check_admin_token(request)
        if denied is not None:
            return denied
        user_id = request.path_params["user_id"]
        if user_id == users.LOCAL_USER_ID:
            return JSONResponse({"detail": "Cannot delete local user"}, status_code=400)
        try:
            validate_user_id(user_id)
        except ValueError:
            return JSONResponse({"detail": "Invalid user id"}, status_code=400)

        def _purge() -> tuple[bool, bool]:
            from src.mcp_server import utils

            deleted = users.delete_user(user_id)
            root = user_root(user_id)
            users_base = (Path(utils.MCP_WORKDIR) / "users").resolve()
            resolved_root = root.resolve()
            purged = False
            if resolved_root.exists() and resolved_root.is_relative_to(users_base):
                shutil.rmtree(resolved_root, ignore_errors=True)
                purged = True
            return deleted, purged

        deleted, purged = await asyncio.to_thread(_purge)
        if not deleted and not purged:
            return JSONResponse({"detail": "User not found"}, status_code=404)
        return JSONResponse({"ok": True, "deleted": user_id})
