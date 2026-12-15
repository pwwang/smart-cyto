"""Single-origin HTTP hub hosting all six Smart-Cyto MCP servers."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hmac
import logging
import os
import socket
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from src import config, users
from src.mcp_server import identity, slurm, utils

_log = logging.getLogger(__name__)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_REAPER_INTERVAL_SECONDS = 60.0


def _default_servers() -> list[FastMCP]:
    from src.mcp_server import (
        discover_dataset,
        main,
        prepare_dataset,
        seurat_prep,
        seurat_qc,
        visualize_sampletable,
    )

    return [
        main.mcp,
        discover_dataset.mcp,
        prepare_dataset.mcp,
        visualize_sampletable.mcp,
        seurat_qc.mcp,
        seurat_prep.mcp,
    ]


def _configure_transport_security(mcp_inst: FastMCP, bind_host: str) -> None:
    allowed = [
        host.strip()
        for host in os.environ.get("SC_MCP_ALLOWED_HOSTS", "").split(",")
        if host.strip()
    ]
    if allowed:
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed,
        )
    elif bind_host not in _LOOPBACK_HOSTS:
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    else:
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
            allowed_origins=[
                "http://127.0.0.1:*",
                "http://localhost:*",
                "http://[::1]:*",
            ],
        )
    mcp_inst.settings.transport_security = security


async def _reap_idle_cluster_daemons(idle_minutes: int) -> None:
    cutoff = time.time() - idle_minutes * 60
    for db_path, entry in list(utils._DAEMON_REGISTRY.items()):
        job_id = entry.get("slurm_job_id")
        if not job_id:
            continue
        try:
            last_active = Path(db_path).stat().st_mtime
        except OSError:
            last_active = 0.0
        if last_active > cutoff:
            continue
        if await slurm.cancel_job(job_id):
            utils._DAEMON_REGISTRY.pop(db_path, None)
            _log.info("reaped idle cluster daemon %s (job %s)", db_path, job_id)


async def _reaper_loop(idle_minutes: int) -> None:
    interval = min(_REAPER_INTERVAL_SECONDS, max(1.0, idle_minutes * 60 / 2))
    while True:
        try:
            await _reap_idle_cluster_daemons(idle_minutes)
        except Exception:  # pragma: no cover - background reaper never crashes hub
            _log.exception("idle-daemon reaper pass failed")
        await asyncio.sleep(interval)


def build_hub_app(
    *, bind_host: str = "127.0.0.1", servers: list[FastMCP] | None = None
) -> Starlette:
    servers = list(servers) if servers is not None else _default_servers()
    entries: list[tuple[str, Starlette]] = []
    for mcp_inst in servers:
        mcp_inst.settings.streamable_http_path = mcp_inst.settings.mount_path
        identity.install(mcp_inst)
        _configure_transport_security(mcp_inst, bind_host)
        # A session manager can only run once; reset it so a rebuild gets a
        # fresh manager configured with the current transport security.
        mcp_inst._session_manager = None
        child_app = mcp_inst.streamable_http_app()
        entries.append((mcp_inst.settings.mount_path.rstrip("/"), child_app))

    entries.sort(key=lambda entry: len(entry[0]), reverse=True)
    started_at = time.monotonic()
    state = {"started_at": started_at, "last_request_at": started_at}

    async def health(request: Request) -> JSONResponse:
        if users.auth_mode() == "required":
            authorized = False
            expected = os.environ.get("SC_INTERNAL_TOKEN", "").strip()
            if expected and hmac.compare_digest(
                request.headers.get("x-sc-admin-token", ""), expected
            ):
                authorized = True
            if not authorized:
                bearer = identity._extract_bearer(
                    request.headers.get("authorization", "")
                )
                if bearer:
                    authorized = (
                        await asyncio.to_thread(users.resolve_token, bearer)
                    ) is not None
            if not authorized and os.environ.get("SC_TRUST_AGENT_HEADER") == "1":
                candidate = request.headers.get("x-smart-cyto-user", "").strip()
                if candidate:
                    try:
                        identity.validate_user_id(candidate)
                    except ValueError:
                        candidate = ""
                    authorized = bool(candidate)
            if not authorized:
                return JSONResponse(
                    {"detail": "Authentication required"}, status_code=401
                )

        active_daemons, users_active = await utils.active_daemon_counts_async()
        now = time.monotonic()
        return JSONResponse(
            {
                "status": "ok",
                "hostname": socket.gethostname(),
                "pid": os.getpid(),
                "uptime_s": round(now - state["started_at"], 3),
                "compute_mode": config.mcp_compute_mode(),
                "active_daemons": active_daemons,
                "users_active": users_active,
                "last_request_age_s": round(now - state["last_request_at"], 3),
                "mounts": [mcp_inst.settings.mount_path for mcp_inst in servers],
            }
        )

    class _Dispatcher:
        async def __call__(self, scope, receive, send) -> None:
            path = scope.get("path", "")
            for prefix, child_app in entries:
                if path == prefix or path.startswith(prefix + "/"):
                    state["last_request_at"] = time.monotonic()
                    await child_app(scope, receive, send)
                    return
            response = JSONResponse({"detail": "Not Found"}, status_code=404)
            await response(scope, receive, send)

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for mcp_inst in servers:
                await stack.enter_async_context(mcp_inst.session_manager.run())
            reaper: asyncio.Task | None = None
            if config.mcp_compute_mode() == "cluster" and config.hub_idle_minutes() > 0:
                reaper = asyncio.create_task(_reaper_loop(config.hub_idle_minutes()))
            try:
                yield
            finally:
                if reaper is not None:
                    reaper.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await reaper

    return Starlette(
        routes=[
            Route("/health", endpoint=health, methods=["GET"]),
            Route("/{path:path}", endpoint=_Dispatcher()),
        ],
        lifespan=lifespan,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the shared Smart-Cyto MCP hub")
    parser.add_argument("--host", default=config.mcp_bind_host())
    parser.add_argument("--port", type=int, default=config.mcp_bind_port())
    args = parser.parse_args(argv)

    missing = []
    if not args.host:
        missing.append("SC_MCP_BIND_HOST (--host)")
    if args.port is None:
        missing.append("SC_MCP_BIND_PORT (--port)")
    if missing:
        print(
            "ERROR: missing required hub bind configuration: " + ", ".join(missing),
            file=sys.stderr,
        )
        raise SystemExit(2)

    uvicorn.run(build_hub_app(bind_host=args.host), host=args.host, port=args.port)
