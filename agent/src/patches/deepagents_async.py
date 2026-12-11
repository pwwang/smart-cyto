"""Monkey-patch deepagents ``AsyncSubAgentMiddleware`` so async subagents share
the parent agent's ``session_id`` (thread_id).

Without this patch, ``start_async_task`` creates a brand-new ``thread_id`` for
the subagent (via ``client.threads.create()``).  The ``_inject_session_id`` MCP
interceptor then injects that *subagent* thread_id as ``session_id`` into every
tool call — but session-scoped data (sample table, working directory, R daemon
DB) lives under the *parent* agent's thread_id, so the subagent can't find
anything.

This patch fixes it by:

1. Wrapping ``_ClientCache`` so every client's ``runs.create()`` injects a
   ``session_id`` from a context variable into the run ``config``.
2. Wrapping ``_build_async_subagent_tools`` so every tool sets that context
   variable from ``runtime.config["configurable"]["thread_id"]`` before the
   underlying tool function executes.

The result: when the subagent's tools run, ``_inject_session_id`` finds the
parent's ``session_id`` in ``runtime.config.configurable.session_id`` and uses
it — the subagent transparently shares the parent's session-scoped data.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import logging
from typing import Any

from langchain.tools import ToolRuntime

_log = logging.getLogger(__name__)

# Context variables carrying the parent agent's thread_id and user_id across
# tool → _ClientCache → runs.create boundaries.
_CURRENT_SESSION_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "_smart_cyto_session_id", default=""
)
_CURRENT_USER_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "_smart_cyto_user_id", default=""
)

# Guard so the patch is applied only once.
_applied = False


def apply_patch() -> None:
    """Apply the monkey-patch.  Idempotent — safe to call multiple times."""
    global _applied
    if _applied:
        return
    _applied = True

    import deepagents.middleware.async_subagents as _target

    # ------------------------------------------------------------------
    # 1. Wrap _ClientCache so every client has a patched runs.create
    # ------------------------------------------------------------------
    _ClientCache = _target._ClientCache
    _orig_cache_get_sync = _ClientCache.get_sync
    _orig_cache_get_async = _ClientCache.get_async

    def _patch_runs_client(runs: Any) -> None:
        """Replace ``runs.create`` (and ``acreate`` if present) with a version
        that injects ``session_id`` from the context variable into the run
        ``config``."""
        if getattr(runs, "_smart_cyto_patched", False):
            return

        _orig_create = runs.create

        if inspect.iscoroutinefunction(_orig_create):
            # Async client (LangGraphClient / AsyncRunsClient).
            async def _apatched_create(*args: Any, **kwargs: Any) -> Any:
                _inject_session_id(kwargs)
                return await _orig_create(*args, **kwargs)

            runs.create = _apatched_create
        else:
            # Sync client (SyncLangGraphClient / SyncRunsClient).
            def _patched_create(*args: Any, **kwargs: Any) -> Any:
                _inject_session_id(kwargs)
                return _orig_create(*args, **kwargs)

            runs.create = _patched_create

        runs._smart_cyto_patched = True  # type: ignore[attr-defined]

    def _patched_get_sync(self: Any, name: str) -> Any:
        client = _orig_cache_get_sync(self, name)
        _patch_runs_client(client.runs)
        return client

    def _patched_get_async(self: Any, name: str) -> Any:
        client = _orig_cache_get_async(self, name)
        _patch_runs_client(client.runs)
        return client

    _ClientCache.get_sync = _patched_get_sync  # type: ignore[method-assign]
    _ClientCache.get_async = _patched_get_async  # type: ignore[method-assign]

    # ------------------------------------------------------------------
    # 2. Wrap _build_async_subagent_tools so every tool sets the context
    #    variable from the parent's thread_id before executing.
    # ------------------------------------------------------------------
    _orig_build_tools = _target._build_async_subagent_tools

    def _patched_build_tools(agents: list[Any]) -> list[Any]:
        tools = _orig_build_tools(agents)
        return [_wrap_tool(t) for t in tools]

    _target._build_async_subagent_tools = _patched_build_tools

    _log.info("smart-cyto: deepagents async subagent session_id patch applied")


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------


def _inject_session_id(kwargs: dict[str, Any]) -> None:
    """Inject the context-var ``session_id`` and ``user_id`` into *kwargs* ``config`` if set."""
    session_id = _CURRENT_SESSION_ID.get()
    user_id = _CURRENT_USER_ID.get()
    if not session_id and not user_id:
        return
    config = dict(kwargs.get("config") or {})
    configurable = dict(config.get("configurable") or {})
    changed = False
    if session_id and "session_id" not in configurable:
        configurable["session_id"] = session_id
        changed = True
    if user_id and "user_id" not in configurable:
        configurable["user_id"] = user_id
        changed = True
    if changed:
        config["configurable"] = configurable
        kwargs["config"] = config


def _wrap_tool(tool: Any) -> Any:
    """Wrap a tool's ``func`` / ``coroutine`` to set the session-id context var
    from the parent's ``runtime.config`` before the original executes."""
    # StructuredTool stores the raw callables as .func and .coroutine.
    # We replace them with wrappers that inject the context var.
    if hasattr(tool, "func") and tool.func is not None:
        tool.func = _wrap_with_session_ctx(tool.func)
    if hasattr(tool, "coroutine") and tool.coroutine is not None:
        tool.coroutine = _wrap_with_session_ctx(tool.coroutine)
    # After launching an async subagent the parent's turn must end — control
    # goes back to the user and the server-side reconcile pass resumes the
    # parent once the task finishes. deepagents' `start_async_task` returns a
    # plain `Command` with no `goto`, so the ReAct loop re-enters the model to
    # poll. `create_agent`'s tools→model edge ignores `Command.goto`; it routes
    # to END only when every executed tool has `return_direct=True`. Set that
    # flag on the launch tool so the turn ends after the task is registered.
    if getattr(tool, "name", None) == "start_async_task":
        tool.return_direct = True
        # The parent (not the subagent) is where a duplicate clustering
        # request is decided, so the guard runs here on the launch itself.
        if getattr(tool, "func", None) is not None:
            tool.func = _guard_async_dispatch(tool.func)
        if getattr(tool, "coroutine", None) is not None:
            tool.coroutine = _guard_async_dispatch(tool.coroutine)
    return tool


def _guard_async_dispatch(fn: Any) -> Any:
    """Wrap ``start_async_task`` so a duplicate clustering dispatch is refused.

    The underlying launch is never called when the guard blocks — the parent
    gets the tool-shaped error instead, and no subagent run is created.
    """
    if getattr(fn, "_smart_cyto_dispatch_guarded", False):
        return fn

    def _blocked(args: tuple, kwargs: dict) -> dict | None:
        from src.mcp_server.clustering_dispatch import duplicate_clustering_dispatch

        runtime = _find_runtime(args, kwargs)
        if runtime is None:
            return None
        description = kwargs.get("description") or (args[0] if args else "")
        subagent_type = kwargs.get("subagent_type") or (
            args[1] if len(args) > 1 else ""
        )
        if not isinstance(description, str) or not isinstance(subagent_type, str):
            return None
        thread_id, _ = _extract_context_ids(runtime)
        return duplicate_clustering_dispatch(subagent_type, description, thread_id)

    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
            blocked = _blocked(args, kwargs)
            if blocked is not None:
                return blocked
            return await fn(*args, **kwargs)

        _async_wrapper._smart_cyto_dispatch_guarded = True  # type: ignore[attr-defined]
        return _async_wrapper

    @functools.wraps(fn)
    def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        blocked = _blocked(args, kwargs)
        if blocked is not None:
            return blocked
        return fn(*args, **kwargs)

    _sync_wrapper._smart_cyto_dispatch_guarded = True  # type: ignore[attr-defined]
    return _sync_wrapper


def _wrap_with_session_ctx(fn: Any) -> Any:
    """Return a wrapper that sets ``_CURRENT_SESSION_ID`` and ``_CURRENT_USER_ID``
    from the ``ToolRuntime`` argument before calling *fn*.

    Uses ``functools.wraps`` to preserve *fn*'s ``__annotations__`` so that
    ``ToolNode._get_all_injected_args`` still discovers the ``runtime``
    parameter and injects the ``ToolRuntime``.
    """
    if getattr(fn, "_smart_cyto_wrapped", False):
        return fn

    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:
            runtime = _find_runtime(args, kwargs)
            token = None
            user_token = None
            if runtime is not None:
                tid, uid = _extract_context_ids(runtime)
                if tid:
                    token = _CURRENT_SESSION_ID.set(tid)
                if uid:
                    user_token = _CURRENT_USER_ID.set(uid)
            try:
                return await fn(*args, **kwargs)
            finally:
                if token is not None:
                    _CURRENT_SESSION_ID.reset(token)
                if user_token is not None:
                    _CURRENT_USER_ID.reset(user_token)

        _async_wrapper._smart_cyto_wrapped = True  # type: ignore[attr-defined]
        return _async_wrapper

    @functools.wraps(fn)
    def _sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        runtime = _find_runtime(args, kwargs)
        token = None
        user_token = None
        if runtime is not None:
            tid, uid = _extract_context_ids(runtime)
            if tid:
                token = _CURRENT_SESSION_ID.set(tid)
            if uid:
                user_token = _CURRENT_USER_ID.set(uid)
        try:
            return fn(*args, **kwargs)
        finally:
            if token is not None:
                _CURRENT_SESSION_ID.reset(token)
            if user_token is not None:
                _CURRENT_USER_ID.reset(user_token)

    _sync_wrapper._smart_cyto_wrapped = True  # type: ignore[attr-defined]
    return _sync_wrapper


def _find_runtime(args: tuple, kwargs: dict) -> ToolRuntime | None:
    """Find a ``ToolRuntime`` instance in the positional or keyword arguments."""
    for arg in args:
        if isinstance(arg, ToolRuntime):
            return arg
    for val in kwargs.values():
        if isinstance(val, ToolRuntime):
            return val
    return None


def _extract_context_ids(runtime: ToolRuntime) -> tuple[str, str]:
    """Extract the parent agent's (thread_id, user_id) from a ``ToolRuntime``."""
    config = getattr(runtime, "config", None) or {}
    configurable = config.get("configurable", {}) if isinstance(config, dict) else {}
    return configurable.get("thread_id", ""), str(configurable.get("user_id") or "")
