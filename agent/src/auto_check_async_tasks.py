"""Async task status helpers for the server-side reconciliation pass.

The parent agent's turn ends immediately after ``start_async_task``; it does
not poll before each model call.  ``session_server.py`` instead reconciles
finished tasks and resumes the parent once, so these helpers resolve the
status update it applies.
"""

from datetime import datetime, timezone

OPEN_STATUSES = ("running", "pending")


def updated_task(task: dict, new_status: str) -> dict:
    """The task entry with its new status and timestamp."""
    return {
        **task,
        "status": new_status,
        "last_updated_at": datetime.now(timezone.utc).isoformat(),
    }
