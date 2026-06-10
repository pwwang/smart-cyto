"""Middleware that auto-generates a thread title after the first exchange.

Runs entirely outside the main agent's context — the agent never sees or
calls a title tool. The middleware observes the first user/assistant
message pair and generates a title via a lightweight LLM call.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.chat_models import init_chat_model
from langchain_core.messages import AIMessage, HumanMessage
from langgraph_sdk import get_client, get_sync_client

_log = logging.getLogger(__name__)


class AutoTitleMiddleware(AgentMiddleware):
    """Auto-generate a 2-5 word thread title after the first user/assistant exchange."""

    def __init__(self, deployment_url: str | None = None):
        super().__init__()
        self.deployment_url = (
            deployment_url
            or os.environ.get("AGENT_URL")
            or os.environ.get("LANGGRAPH_DEPLOYMENT_URL")
            or "http://localhost:8123"
        )
        self._title_model = None

    def _get_title_model(self):
        if self._title_model is None:
            kwargs: dict[str, Any] = {}
            kwargs["model"] = os.environ.get("SC_LLM_MODEL", "gpt-4.1-mini")
            if os.environ.get("SC_LLM_PROVIDER"):
                kwargs["model_provider"] = os.environ.get("SC_LLM_PROVIDER")
            if os.environ.get("SC_LLM_BASE_URL"):
                kwargs["base_url"] = os.environ.get("SC_LLM_BASE_URL")
            if os.environ.get("SC_LLM_API_KEY"):
                kwargs["api_key"] = os.environ.get("SC_LLM_API_KEY")
            self._title_model = init_chat_model(**kwargs)
        return self._title_model

    @staticmethod
    def _first_exchange(messages: list) -> tuple[str, str] | None:
        """Return (user_msg, assistant_msg) if this is the first exchange, else None.

        The first exchange is exactly 1 HumanMessage and 1 AIMessage with
        text content. Since LangGraph accumulates messages across turns,
        this condition is only satisfied after the very first response.
        """
        human_msgs = [m for m in messages if isinstance(m, HumanMessage)]
        ai_msgs = [m for m in messages if isinstance(m, AIMessage) and m.content]
        if len(human_msgs) == 1 and len(ai_msgs) == 1:
            return str(human_msgs[0].content), str(ai_msgs[0].content)
        return None

    def _thread_already_titled(self, thread_id: str) -> bool:
        """Check whether the thread already has a name in its metadata."""
        try:
            client = get_sync_client(url=self.deployment_url)
            thread = client.threads.get(thread_id)
            metadata = (thread.get("metadata") or {}) if isinstance(thread, dict) else {}
            return bool(metadata.get("name"))
        except Exception:
            return False

    async def _athread_already_titled(self, thread_id: str) -> bool:
        """Async: check whether the thread already has a name in its metadata."""
        try:
            client = get_client(url=self.deployment_url)
            thread = await client.threads.get(thread_id)
            metadata = (thread.get("metadata") or {}) if isinstance(thread, dict) else {}
            return bool(metadata.get("name"))
        except Exception:
            return False

    def _generate_and_update_title(
        self, user_msg: str, assistant_msg: str, thread_id: str
    ) -> None:
        """Generate a title and update the thread metadata (sync, runs in background thread)."""
        if self._thread_already_titled(thread_id):
            return
        model = self._get_title_model()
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
                client = get_sync_client(url=self.deployment_url)
                client.threads.update(thread_id, metadata={"name": title})
                _log.info("Auto-title set to %r for thread %s", title, thread_id)
        except Exception:
            pass  # Best-effort: never break the agent over title failures

    async def _agenerate_and_update_title(
        self, user_msg: str, assistant_msg: str, thread_id: str
    ) -> None:
        """Generate a title and update the thread metadata (async, fire-and-forget)."""
        if await self._athread_already_titled(thread_id):
            return
        model = self._get_title_model()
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
                client = get_client(url=self.deployment_url)
                await client.threads.update(thread_id, metadata={"name": title})
                _log.info("Auto-title set to %r for thread %s", title, thread_id)
        except Exception:
            pass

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
        threading.Thread(
            target=self._generate_and_update_title,
            args=(user_msg, assistant_msg, thread_id),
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
        asyncio.create_task(
            self._agenerate_and_update_title(user_msg, assistant_msg, thread_id)
        )
        return None
