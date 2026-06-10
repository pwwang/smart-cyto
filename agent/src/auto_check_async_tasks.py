"""Middleware that auto-polls running async subagent tasks before each model call.

Updates state["async_tasks"] with live statuses from the LangGraph server so the
frontend always sees current subagent status without manual LLM intervention.
"""

import os
from datetime import datetime, timezone

from langchain.agents.middleware.types import AgentMiddleware
from langgraph_sdk import get_client, get_sync_client


class AutoCheckAsyncTasksMiddleware(AgentMiddleware):
    def __init__(self, deployment_url: str | None = None):
        super().__init__()
        self.deployment_url = deployment_url or os.environ.get(
            "AGENT_URL"
        ) or os.environ.get("LANGGRAPH_DEPLOYMENT_URL") or "http://localhost:8123"
        self._async_client = None
        self._sync_client = None

    def _get_async_client(self):
        if self._async_client is None:
            self._async_client = get_client(url=self.deployment_url)
        return self._async_client

    def _get_sync_client(self):
        if self._sync_client is None:
            self._sync_client = get_sync_client(url=self.deployment_url)
        return self._sync_client

    def _check_running_tasks(self, state: dict) -> dict | None:
        """Check all running async tasks and return updated entries."""
        tasks: dict = state.get("async_tasks") or {}
        if not tasks:
            return None

        client = self._get_sync_client()
        updated = {}
        for task_id, task in tasks.items():
            if task.get("status") not in ("running", "pending"):
                continue
            try:
                run = client.runs.get(
                    thread_id=task["thread_id"], run_id=task["run_id"]
                )
                new_status = run["status"]
                if new_status != task["status"]:
                    updated[task_id] = {
                        **task,
                        "status": new_status,
                        "last_updated_at": datetime.now(timezone.utc).isoformat(),
                    }
            except Exception:
                pass

        return {"async_tasks": updated} if updated else None

    async def _acheck_running_tasks(self, state: dict) -> dict | None:
        """Check all running async tasks (async version)."""
        tasks: dict = state.get("async_tasks") or {}
        if not tasks:
            return None

        client = self._get_async_client()
        updated = {}
        for task_id, task in tasks.items():
            if task.get("status") not in ("running", "pending"):
                continue
            try:
                run = await client.runs.get(
                    thread_id=task["thread_id"], run_id=task["run_id"]
                )
                new_status = run["status"]
                if new_status != task["status"]:
                    updated[task_id] = {
                        **task,
                        "status": new_status,
                        "last_updated_at": datetime.now(timezone.utc).isoformat(),
                    }
            except Exception:
                pass

        return {"async_tasks": updated} if updated else None

    def before_model(self, state, runtime):
        return self._check_running_tasks(state)

    async def abefore_model(self, state, runtime):
        return await self._acheck_running_tasks(state)
