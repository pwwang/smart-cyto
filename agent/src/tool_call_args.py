"""Normalise tool-call ``args`` to dictionaries.

A tool call's ``args`` is a dict in LangChain's ``AIMessage``. Some providers
and frontends emit the JSON arguments twice into one string — concatenated
objects such as ``{"path": "/a"}{"path": "/b"}``. Stored in a checkpoint, that
string fails ``AIMessage`` validation on every read, and
``GET /threads/<id>/state`` returns 400 forever.

The rule applied here:

* an already-valid dict is returned unchanged;
* the first JSON object in the string is kept — that is the object the tool
  was invoked with — and any trailing payload is discarded with a warning;
* anything else becomes ``{}`` (logged).

Nothing here raises, and nothing returns a string.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Sequence

logger = logging.getLogger(__name__)

_DECODER = json.JSONDecoder()


def normalize_tool_call_args(args: Any, *, tool: str | None = None) -> dict:
    """Return ``args`` as a dict, keeping the first JSON object when concatenated."""
    if isinstance(args, dict):
        return args
    if not isinstance(args, str):
        logger.warning(
            "tool call %r: args are %s, not a JSON object; using {}",
            tool,
            type(args).__name__,
        )
        return {}

    text = args.strip()
    if not text:
        return {}

    try:
        parsed, end = _DECODER.raw_decode(text)
    except ValueError as exc:
        logger.warning(
            "tool call %r: args are not valid JSON (%s); using {}: %r",
            tool,
            exc,
            text[:200],
        )
        return {}

    if not isinstance(parsed, dict):
        logger.warning(
            "tool call %r: args decoded to %s, not a JSON object; using {}",
            tool,
            type(parsed).__name__,
        )
        return {}

    remainder = text[end:].strip()
    if remainder:
        logger.warning(
            "tool call %r: discarded trailing payload after the first JSON "
            "object: %r",
            tool,
            remainder[:200],
        )
    return parsed


def normalize_message(message: Any) -> Any:
    """Normalise one message's tool calls in place (dict or ``BaseMessage``)."""
    if isinstance(message, dict):
        calls = message.get("tool_calls")
    else:
        calls = getattr(message, "tool_calls", None)
    if not isinstance(calls, list):
        return message

    for call in calls:
        if not isinstance(call, dict) or isinstance(call.get("args"), dict):
            continue
        if "args" in call:
            call["args"] = normalize_tool_call_args(
                call["args"], tool=call.get("name")
            )
    return message


def normalize_messages(messages: Any) -> Any:
    """Normalise every message in ``messages`` in place; returns the input."""
    if isinstance(messages, Sequence) and not isinstance(messages, (str, bytes)):
        for message in messages:
            normalize_message(message)
    else:
        normalize_message(messages)
    return messages
