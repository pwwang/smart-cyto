"""Middleware that auto-generates a thread title after the first exchange.

Runs entirely outside the main agent's context — the agent never sees or
calls a title tool. The middleware observes the first user/assistant
message pair and generates a title via a lightweight LLM call.
"""

from __future__ import annotations

import asyncio
import logging
import threading

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage
from src.config import model

_log = logging.getLogger(__name__)


def _message_text(message) -> str:
    """Extract text blocks from a message's content (string or block list)."""
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(p for p in parts if p)
    return ""


class AutoTitleMiddleware(AgentMiddleware):
    """Auto-generate a 2-5 word thread title after the first user/assistant exchange."""

    @staticmethod
    def _first_exchange(messages: list) -> tuple[str, str] | None:
        """Return (user_msg, assistant_msg) if this is the first exchange, else None.

        The first exchange is exactly 1 real HumanMessage and 1 AIMessage with
        text content. Synthetic ``[auto]`` reconcile turns are ignored, and
        tool-call-only AIMessages do not count as text replies.
        """
        human_msgs = [
            m
            for m in messages
            if isinstance(m, HumanMessage)
            and not _message_text(m).lstrip().startswith("[auto]")
        ]
        ai_msgs = [
            m
            for m in messages
            if isinstance(m, AIMessage) and _message_text(m)
        ]
        if len(human_msgs) == 1 and len(ai_msgs) == 1:
            return _message_text(human_msgs[0]), _message_text(ai_msgs[0])
        return None

    def _generate_and_update_title(
        self, user_msg: str, assistant_msg: str, thread_id: str, user_id: str = "local"
    ) -> None:
        """Generate a title and persist via the SQLite sessions table (sync)."""
        # Ensure a session row exists (may have been created by the platform)
        from src.sqlite_checkpointer import get_session, upsert_session

        existing = get_session(thread_id)
        if existing and existing.get("name"):
            return  # already titled
        owner = existing["user_id"] if existing and existing.get("user_id") else user_id

        prompt = (
            "Generate a concise 2-5 word title for a conversation that starts with:\n\n"
            f"User: {user_msg[:200]}\n"
            f"Assistant: {assistant_msg[:200]}\n\n"
            "Title:"
        )
        try:
            response = model.invoke(prompt)
            title = str(response.content).strip()[:80]
            if title:
                upsert_session(thread_id, name=title, user_id=owner)
                _log.info("Auto-title set to %r for thread %s", title, thread_id)
            elif not existing:
                # Ensure a record exists even without a title
                upsert_session(thread_id, user_id=owner)
        except Exception:
            pass

    async def _agenerate_and_update_title(
        self, user_msg: str, assistant_msg: str, thread_id: str, user_id: str = "local"
    ) -> None:
        """Generate a title and persist via the SQLite sessions table (async)."""
        from src.sqlite_checkpointer import get_session, upsert_session

        existing = await asyncio.to_thread(get_session, thread_id)
        if existing and existing.get("name"):
            return
        owner = existing["user_id"] if existing and existing.get("user_id") else user_id

        prompt = (
            "Generate a concise 2-5 word title for a conversation that starts with:\n\n"
            f"User: {user_msg[:200]}\n"
            f"Assistant: {assistant_msg[:200]}\n\n"
            "Title:"
        )
        try:
            response = await model.ainvoke(prompt)
            title = str(response.content).strip()[:80]
            if title:
                await asyncio.to_thread(upsert_session, thread_id, title, owner)
                _log.info("Auto-title set to %r for thread %s", title, thread_id)
            elif not existing:
                await asyncio.to_thread(upsert_session, thread_id, None, owner)
        except Exception:
            pass

    @staticmethod
    def _extract_user_id(runtime) -> str:
        config = getattr(runtime, "config", None) or {}
        configurable = config.get("configurable", {}) if isinstance(config, dict) else {}
        return str(configurable.get("user_id") or "local")

    # -- hooks ----------------------------------------------------------------

    def after_model(self, state, runtime):
        messages = state.get("messages", [])
        pair = self._first_exchange(messages)
        if pair is None:
            return None
        exec_info = runtime.execution_info
        thread_id = exec_info.thread_id if exec_info else None
        if not thread_id:
            return None
        user_msg, assistant_msg = pair
        user_id = self._extract_user_id(runtime)
        threading.Thread(
            target=self._generate_and_update_title,
            args=(user_msg, assistant_msg, thread_id, user_id),
            daemon=True,
        ).start()
        return None

    async def aafter_model(self, state, runtime):
        messages = state.get("messages", [])
        pair = self._first_exchange(messages)
        if pair is None:
            return None
        exec_info = runtime.execution_info
        thread_id = exec_info.thread_id if exec_info else None
        if not thread_id:
            return None
        user_msg, assistant_msg = pair
        user_id = self._extract_user_id(runtime)
        asyncio.create_task(
            self._agenerate_and_update_title(user_msg, assistant_msg, thread_id, user_id)
        )
        return None
