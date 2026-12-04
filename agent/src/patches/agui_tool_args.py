"""Make the AG-UI → LangChain message builder emit dict tool-call args.

``ag_ui_langgraph.utils.agui_messages_to_langchain`` is the one place the
adapter builds ``AIMessage(... tool_calls=[...])`` from the AG-UI wire format.
There, a tool call's ``arguments`` is a JSON string; a client that concatenated
two JSON objects into it makes ``json.loads`` raise (``Extra data``) and the
whole request dies. If it arrives as a JSON string literal instead, ``args``
comes back as a ``str`` and ``AIMessage`` validation fails.

Two small hooks, applied to the already-imported modules, keep construction
from ever producing a non-dict ``args``:

1. The module's ``json`` is replaced with a proxy whose ``loads`` applies the
   normalisation rule to a tool call's arguments string (``utils.py`` uses
   ``json.loads`` for nothing else).
2. Its ``AIMessage`` is wrapped to normalise ``tool_calls[*]["args"]``.

``LangGraphAgent.langgraph_default_merge_state`` is also wrapped to normalise
the checkpoint messages it repairs, so an old thread's concatenated args keep
their first object instead of degrading to ``{}``.
"""

from __future__ import annotations

import functools
import json as _json
import logging
from typing import Any

from src.tool_call_args import normalize_messages, normalize_tool_call_args

logger = logging.getLogger(__name__)

_applied = False


class _ToolArgJson:
    """``json`` module proxy: normalise tool-call argument strings on load."""

    def __getattr__(self, name: str) -> Any:
        return getattr(_json, name)

    def loads(self, s: Any, *args: Any, **kwargs: Any) -> Any:
        # ``utils.py`` calls ``json.loads`` only for a tool call's arguments
        # string, so the normalisation rule applies directly.
        if isinstance(s, str):
            return normalize_tool_call_args(s)
        return _json.loads(s, *args, **kwargs)


def _normalizing_aimessage(original: Any) -> Any:
    """Wrap an ``AIMessage`` class so string tool-call args become dicts."""

    def _AIMessage(*args: Any, **kwargs: Any) -> Any:
        calls = kwargs.get("tool_calls")
        if calls:
            kwargs["tool_calls"] = [
                {
                    **call,
                    "args": normalize_tool_call_args(
                        call.get("args"), tool=call.get("name")
                    ),
                }
                for call in calls
            ]
        return original(*args, **kwargs)

    _AIMessage._smartcyto_normalized = True  # type: ignore[attr-defined]
    return _AIMessage


def apply_patch() -> None:
    """Apply the monkey-patches. Idempotent — safe to call multiple times."""
    global _applied
    if _applied:
        return
    _applied = True

    try:
        import ag_ui_langgraph.agent as agui_agent
        import ag_ui_langgraph.utils as agui_utils
    except ImportError:  # pragma: no cover - dependency is present in practice
        logger.debug("ag_ui_langgraph not installed; tool-arg patch skipped")
        return

    if not isinstance(getattr(agui_utils, "json", None), _ToolArgJson):
        agui_utils.json = _ToolArgJson()  # type: ignore[assignment]

    if not getattr(agui_utils.AIMessage, "_smartcyto_normalized", False):
        agui_utils.AIMessage = _normalizing_aimessage(agui_utils.AIMessage)  # type: ignore[assignment]

    merge = agui_agent.LangGraphAgent.langgraph_default_merge_state
    if not getattr(merge, "_smartcyto_normalized", False):

        @functools.wraps(merge)
        def _merge_state(self: Any, state: Any, messages: Any, input: Any) -> Any:
            # Repair the checkpoint messages first: their string args become
            # dicts, so the original repair keeps the first object instead of
            # resetting it to {} on a json.loads failure.
            normalize_messages((state or {}).get("messages"))
            merged = merge(self, state, messages, input)
            normalize_messages(merged.get("messages"))
            return merged

        _merge_state._smartcyto_normalized = True  # type: ignore[attr-defined]
        agui_agent.LangGraphAgent.langgraph_default_merge_state = _merge_state  # type: ignore[assignment]
