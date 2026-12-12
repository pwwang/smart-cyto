"""Wrap MCP tools so each call lands in the per-user journal."""

from __future__ import annotations

import functools
import inspect
import logging
import time

from src.mcp_server import identity
from src.improvements import detect, errors, journal

_log = logging.getLogger(__name__)


def _user_for(session_id: str) -> str:
    return identity.effective_user(session_id) if session_id else identity.current_user()


def _record(user_id, session_id, tool_name, bound, ok, error_class, error_text, started, result):
    """Journal one call; return any proposals the detectors just created."""
    try:
        code = str(bound.arguments.get("code") or "")
        function_name = str(bound.arguments.get("function_name") or "")
        args = {}
        raw_params = bound.arguments.get("params")
        if isinstance(raw_params, str) and raw_params:
            import json

            try:
                args = json.loads(raw_params)
            except Exception:
                args = {"_raw": raw_params[:500]}
        journal.record(
            user_id,
            session_id,
            tool_name,
            function_name=function_name,
            args=args,
            code=code,
            ok=ok,
            error_class=error_class,
            error_text=error_text,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return detect.on_call_recorded(user_id, session_id)
    except Exception:  # recording must never break a tool
        _log.warning("improvement journal failed for %s", tool_name, exc_info=True)
        return []


def recorded_tool(tool_name: str):
    """Journal a tool's arguments and outcome, then return the original result."""

    def decorator(fn):
        signature = inspect.signature(fn)

        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            bound = signature.bind_partial(*args, **kwargs)
            bound.apply_defaults()
            session_id = str(bound.arguments.get("session_id") or "")
            if not session_id:
                # Invalid input: the tool rejects it itself. Journaling would create
                # the account's improvement tree as a side effect of a bad call.
                return await fn(*args, **kwargs)
            user_id = _user_for(session_id)
            started = time.perf_counter()
            try:
                result = await fn(*args, **kwargs)
            except Exception as exc:
                _record(
                    user_id, session_id, tool_name, bound, False,
                    errors.classify(str(exc)), f"{type(exc).__name__}: {exc}", started, None,
                )
                raise
            ok = not (isinstance(result, dict) and result.get("status") in {"error", "disabled"})
            if ok:
                error_class, error_text = "", ""
            else:
                error_text = str(result.get("content") or result.get("error") or "")
                error_class = str(result.get("guard") or "") or errors.classify(error_text)
            created = _record(
                user_id, session_id, tool_name, bound, ok,
                error_class, error_text, started, result,
            )
            if created and ok and isinstance(result, dict):
                result = {
                    **result,
                    "improvements": [
                        {
                            "kind": p.get("kind"),
                            "key": p.get("key"),
                            "id": p.get("id"),
                            "artifact_dir": p.get("artifact_dir"),
                        }
                        for p in created
                    ],
                    "note": (
                        f"{len(created)} improvement proposal(s) recorded — "
                        "review with `list_improvements`."
                    ),
                }
            return result

        return wrapper

    return decorator
