"""FastAPI app providing checkpointer-backed session endpoints.

Mounted by langgraph.json via ``"http": {"app": "./src/session_server.py:app"}``.
The Next.js sessions API proxies to these endpoints instead of the platform's
/threads endpoints, because thread metadata in the platform's in-memory store
is lost on restart.

SQLite calls are blocking so we delegate them to a thread pool via
``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import hmac
import inspect
import json
import logging
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from langgraph_sdk import get_client
from starlette.background import BackgroundTask
from src import users
from src import config
from src.auto_check_async_tasks import OPEN_STATUSES, updated_task
from src.config import AGENT_URL
from src.mcp_server import MCP_SERVER
from src.mcp_server import artifacts
from src.mcp_server import identity
from src.mcp_server import remote_base
from src.sqlite_checkpointer import (
    _db_path,
    delete_session,
    get_session,
    list_sessions,
    upsert_session,
)

# The session files live on the MCP server when one is configured: the three
# file endpoints below and `_session_has_files` forward there, and the local
# disk is never read. The artifact logic itself is `mcp_server.artifacts`.
REMOTE = remote_base()

# Response headers a proxied reply keeps. The body framing (`content-length`,
# `transfer-encoding`) is the agent's own, so the stream is its to measure.
_PROXIED_HEADERS = ("content-type", "accept-ranges", "content-range",
                    "content-disposition", "etag", "last-modified")

logger = logging.getLogger(__name__)

# A finished subagent's task is otherwise closed only before the parent's
# next model call — and the parent ends right after dispatching. This pass
# closes it on the parent thread instead, so a finished pipeline never shows
# as pending, and resumes the parent once when it is idle.
RECONCILE_INTERVAL = 15

# A runaway valve, not a budget: the progress guard (a resume only when the
# thread's messages grew since the last one) is what stops a loop. Past this
# the pass logs and stops resuming, so a genuinely broken graph cannot spin.
MAX_AUTO_RESUMES = 1000

# The todos trigger is for a stalled *live* run. A thread with unfinished todos
# from days ago is history: resuming it runs the model for a session the user
# walked away from. Only a recently updated thread is considered.
TODO_RESUME_WINDOW = timedelta(minutes=60)


def _recent(thread: dict) -> bool:
    """Whether the thread was updated inside `TODO_RESUME_WINDOW`."""
    stamp = thread.get("updated_at")
    if not stamp:
        return False
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - when <= TODO_RESUME_WINDOW

# The progress guard's sidecar table, in the checkpointer's own file: each
# thread's message count at its last auto-resume. (A state write's metadata
# cannot carry it — `update_state` here takes no metadata and the checkpoint's
# own keys are LangGraph's.)
_PROGRESS_TABLE = "reconcile_progress"

# The pass writes a close in the same `update_state` write that marks it, so a
# crash after the write cannot close it again. A task that closed with
# `cancelled` is marked like any other (it is bookkeeping-complete) but never
# resumed: that status is the user's "stop".
_EVENTS_KEY = "reconcile"
_CLOSED, _NOTIFIED, _SKIPPED = "closed", "resumed", "skipped"

# Task statuses that end a task. `cancelled` is one of them, but it is the
# user's "stop" — it closes the task and never resumes the parent.
_TERMINAL_STATUSES = frozenset(OPEN_STATUSES) | {"success", "error", "timeout",
                                                "interrupted", "cancelled"}

# The node this pass's `async_tasks` writes name as their author.
#
# `async_tasks` has more than one writer — its tools (`start_async_task` /
# `check_async_task`). When the checkpoint's `versions_seen` ties
# two nodes, LangGraph cannot infer which one a write came from and refuses it
# with "Ambiguous update, specify as_node". `tools` is a node every agent
# graph here has, and its writers pass any graph channel, so naming it applies
# the write here whatever produced the state.
_STATE_WRITER = "tools"

# Threads whose write has already been warned about — each one is logged once
# per process, not once per pass.
_warned_threads: set[str] = set()

# (thread, message count) pairs whose todo stall was logged — see `_stall_logged`.
_todo_logged: set[tuple[str, int]] = set()

# Per-thread reconcile cache: thread_id -> (marker, open task snapshot).
# `marker` is `(state_updated_at, updated_at)` from the search row; the snapshot
# maps each open task id to `(subagent thread_id, run_id)`. An unchanged thread
# skips the full state read unless one of its open tasks has finished.
_reconciled: dict[str, tuple[tuple, dict[str, tuple]]] = {}


async def _all_open(client, snapshot: dict[str, tuple]) -> bool:
    """Whether every remembered open task's run is still in `OPEN_STATUSES`."""
    for thread_id, run_id in snapshot.values():
        run = await client.runs.get(thread_id=thread_id, run_id=run_id)
        if run["status"] not in OPEN_STATUSES:
            return False
    return True


def should_resume_parent(
    task_before: dict,
    task_after: dict,
    parent_status: str | None,
    open_tasks: Iterable[dict],
    auto_resumes: int,
    progressed: bool = True,
) -> tuple[bool, str]:
    """Whether a just-closed task should start a continuation run on its parent.

    Returns ``(True, "")`` or ``(False, reason)``. Conditions, all required:
    the task was open, is now terminal, and is not `cancelled`; its parent is
    idle; no other task of the parent is still open; this thread has fewer
    than `MAX_AUTO_RESUMES` resumes so far; `progressed` — its messages grew
    since the last auto-resume.
    """
    if task_before.get("status") not in OPEN_STATUSES or (
        task_after.get("status") not in _TERMINAL_STATUSES
    ):
        return False, "not closed this pass"
    if task_after["status"] == "cancelled":
        return False, "cancelled by the user — stop, do not resume"
    if parent_status != "idle":
        return False, f"parent is {parent_status or 'missing'}, not idle"
    if any(t.get("status") in OPEN_STATUSES for t in open_tasks):
        return False, "parent has another open task"
    if auto_resumes >= MAX_AUTO_RESUMES:
        return False, f"resume cap reached ({auto_resumes})"
    if not progressed:
        return False, "no message since the last auto-resume"
    return True, ""


def _events(task: dict) -> dict:
    """The task's record of its closes: close key (task id, then run id) → state."""
    return (task.get(_EVENTS_KEY) or {}).get("events") or {}


def _close_key(task: dict) -> str:
    # The run id: a task re-run by `update_async_task` is a new close, the same
    # task id closing twice would not be.
    return task.get("run_id") or task["task_id"]


def _marked(task: dict, state: str) -> dict:
    """The task with its current close marked — earlier closes kept."""
    return {**task, _EVENTS_KEY: {"events": {**_events(task), _close_key(task): state}}}


def _payloads(db_path: str) -> list[dict]:
    """Every `async_tasks` write the checkpointer kept, in write order.

    That table is each thread's history of the channel — the one place a close
    whose checkpoint does not carry `values` can be read back.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        # The namespace is part of the key, so the scan (which leaves
        # `checkpoint_ns` out because so many rows are per-node) is safe: a
        # subgraph has a namespace of its own.
        clusters = conn.execute(
            "SELECT DISTINCT thread_id, checkpoint_ns, checkpoint_id, task_id, idx "
            "FROM writes WHERE channel = 'async_tasks'"
        ).fetchall()
        out = []
        for thread_id, ns, checkpoint_id, task_id, idx in clusters:
            (value,) = conn.execute(
                "SELECT value FROM writes WHERE thread_id = ? AND checkpoint_ns = ? "
                "AND checkpoint_id = ? AND task_id = ? AND idx = ? "
                "AND channel = 'async_tasks' ORDER BY rowid DESC LIMIT 1",
                (thread_id, ns, checkpoint_id, task_id, idx),
            ).fetchone()
            if isinstance(value, dict):
                out.append({"thread_id": thread_id, "value": value})
        return out
    finally:
        conn.close()


def _merge(tasks: dict, update: dict) -> dict:
    """The reducer's merge, over copies — never mutate `tasks`."""
    merged = dict(tasks)
    for task_id, task_update in update.items():
        merged[task_id] = {**merged.get(task_id, {}), **task_update}
    return merged


def _replayed(values: dict, history: list[dict], thread_id: str) -> dict:
    """The thread's `async_tasks` with every write merged onto `values`."""
    tasks = values.get("async_tasks") or {}
    for write in history:
        if write["thread_id"] == thread_id:
            tasks = _merge(tasks, write["value"])
    return tasks


async def _replayed_async(db_path: str, values: dict, thread_id: str) -> dict:
    try:
        history = await asyncio.to_thread(_payloads, db_path)
    except (sqlite3.Error, OSError) as e:
        logger.warning("async reconcile: cannot read the checkpoint history: %s", e)
        history = []
    return _replayed(values, history, thread_id)


def _task_message(task_id: str, status: str) -> str:
    return (
        f"[auto] Subagent task {task_id[:8]} finished with status "
        f"'{status}'. Check its result and continue with the next "
        "step, or report the failure."
    )


def _unfinished(todo) -> bool:
    """A todo in any of the shapes a graph writes: `status` not `completed`, or
    a boolean `done` that is false."""
    if not isinstance(todo, dict):
        return False
    if "status" in todo:
        return str(todo["status"]).lower() != "completed"
    return todo.get("done") is False


def _messages(values: dict) -> list:
    """The thread's messages as a list (a snapshot channel is not one)."""
    messages = values.get("messages")
    if messages is None:
        return []
    return messages.tolist() if hasattr(messages, "tolist") else list(messages)


def _waiting_on_user(messages: list) -> bool:
    """Whether the thread's last message is a tool call nothing answered —
    `ask_user_question` is the usual one, and its answer is the user's move."""
    for message in reversed(messages):
        role = getattr(message, "type", None) or (
            message.get("type") or message.get("role") if isinstance(message, dict) else None
        )
        # A tool result answers the call before it: skip it, or every turn that
        # ended after a write_todos looks like an unanswered question.
        if role == "tool":
            continue
        calls = getattr(message, "tool_calls", None)
        if calls is None and isinstance(message, dict):
            calls = message.get("tool_calls")
        if calls:
            return True
        if role in ("human", "user"):
            return False
        # The first non-tool message is an assistant turn with no calls: a
        # finished turn, not a question.
        return False
    return False


def _progress_read(db_path: str, thread_id: str) -> int | None:
    """The message count recorded at the thread's last auto-resume — None
    before the first one, or when the file/table does not exist yet."""
    if not Path(db_path).exists():
        return None
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
            (_PROGRESS_TABLE,),
        ).fetchone()
        if not exists:
            return None
        row = conn.execute(
            f"SELECT n_messages FROM {_PROGRESS_TABLE} WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _progress_write(db_path: str, thread_id: str, count: int) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        with conn:
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS {_PROGRESS_TABLE} "
                "(thread_id TEXT PRIMARY KEY, n_messages INTEGER NOT NULL)"
            )
            conn.execute(
                f"INSERT INTO {_PROGRESS_TABLE} (thread_id, n_messages) VALUES (?, ?) "
                "ON CONFLICT(thread_id) DO UPDATE SET n_messages = excluded.n_messages",
                (thread_id, count),
            )
    finally:
        conn.close()


async def _read_state(client, thread_id: str) -> tuple[dict, dict]:
    """The thread's `get_state` by value, with JSON-safe `values`.

    Deserialized state carries LangChain message objects (the SDK's response
    is plain dicts), so everything is copied through the API's JSON form —
    which is also the form the tests can drive.
    """
    state = json.loads(json.dumps(await client.threads.get_state(thread_id),
                                  default=_json_default))
    return state, state.get("values") or {}


def _json_default(o):
    if hasattr(o, "model_dump"):
        try:
            return o.model_dump(exclude_none=True)
        except Exception:
            pass
    if hasattr(o, "tolist"):
        return o.tolist()
    # Nested containers may hold objects still (a converter state carries types).
    return json.loads(json.dumps(o, default=str))


def _stall_logged(thread_id: str, count: int) -> bool:
    """Whether to log a stalled thread — once per message count, so the next
    stall after the user's message speaks again."""
    if (thread_id, count) in _todo_logged:
        return False
    if len(_todo_logged) >= 10_000:
        _todo_logged.clear()
    _todo_logged.add((thread_id, count))
    return True


def _last_human_text(messages: list) -> str:
    """The text of the most recent human message, or '' when there is none."""
    for message in reversed(messages):
        role = getattr(message, "type", None) or (
            message.get("type") or message.get("role") if isinstance(message, dict) else None
        )
        if role in ("human", "user"):
            content = getattr(message, "content", None)
            if content is None and isinstance(message, dict):
                content = message.get("content")
            if isinstance(content, list):
                return " ".join(
                    str(x.get("text", "")) for x in content if isinstance(x, dict)
                )
            return str(content or "")
    return ""


def _no_resume_reason(
    values: dict, assistant_id, auto_resumes: int, progressed: bool
) -> str | None:
    """Why a thread with no open task must not be resumed for its todos, or
    None when it should: it has unfinished todos, no unanswered tool call, and
    the same gates a task close passes."""
    todos = values.get("todos")
    if todos is None:
        return "no todos"
    if not any(_unfinished(t) for t in todos):
        return "every todo is completed"
    if _waiting_on_user(_messages(values)):
        return "waiting for the user"
    # A todos-resume must follow a real user turn. Chaining one off `[auto]`
    # lets the agent invent follow-up work and resume itself forever — the
    # message count keeps growing, so the progress guard alone cannot stop it.
    if _last_human_text(_messages(values)).startswith("[auto]"):
        return "the last turn was itself an auto-resume — the user must speak"
    if assistant_id is None:
        return "no assistant to resume with"
    if auto_resumes >= MAX_AUTO_RESUMES:
        return f"resume cap reached ({auto_resumes})"
    if not progressed:
        return "no message since the last auto-resume"
    return None


async def _resume_parent(
    client, db_path: str, thread: dict, assistant_id, count: int, content: str
) -> bool:
    """Start one continuation run on an idle parent; record it as that resume.

    Returns whether a run was created. The create is the part that can fail
    (logged, never raised: a failed resume must not abort the pass). The
    progress record goes first, so a crash before the create leaves the thread
    marked as resumed — never resumed twice — where the reverse could.
    """
    thread_id = thread["thread_id"]
    try:
        await asyncio.to_thread(_progress_write, db_path, thread_id, count)
        await client.runs.create(
            thread_id=thread_id,
            assistant_id=assistant_id,
            input={"messages": [{"type": "human", "content": content}]},
        )
    except Exception as e:
        logger.warning(
            "async reconcile: cannot resume thread %s: %s",
            thread_id, str(e).splitlines()[0][:300],
        )
        return False
    logger.info("async reconcile: resumed %s: %s", thread_id, content)
    return True


async def _reconcile_once(client, db_path: str = _db_path()) -> int:
    """Close finished async tasks on every idle parent thread; return how many.

    A parent whose own thread is busy is skipped; the next pass sees it idle.
    Every thread's failure is contained: warned once, skipped from then on.
    Closes are durable first (one write, with their marks), the parent is
    resumed second, so a crash at any point never resumes a task twice.
    """
    closed = 0
    offset = 0
    seen: set[str] = set()
    while True:
        threads = await client.threads.search(
            limit=100, offset=offset, sort_by="updated_at", sort_order="desc",
            select=["thread_id", "status", "metadata", "updated_at",
                    "state_updated_at"],
        )
        for thread in threads:
            thread_id = thread["thread_id"]
            seen.add(thread_id)
            if thread.get("status") == "busy":
                _reconciled.pop(thread_id, None)
                continue
            # A suggestion thread carries a forwarded copy of the parent's
            # `async_tasks`, not tasks of its own, and its graph has no node
            # that writes the channel. There is nothing to reconcile there.
            if (thread.get("metadata") or {}).get("graph_id") == "suggest_agent":
                _reconciled.pop(thread_id, None)
                continue
            marker = (thread.get("state_updated_at"), thread.get("updated_at"))
            try:
                cached = _reconciled.get(thread_id)
                if cached is not None and cached[0] == marker:
                    snapshot = cached[1]
                    # No open tasks, or every one is still running: the thread's
                    # state is unchanged, so there is nothing this pass to do.
                    if not snapshot or await _all_open(client, snapshot):
                        continue
                state, values = await _read_state(client, thread_id)
                # The assistant that ran the parent last, as its checkpoint names
                # it — the thread itself need not carry one. That write carries the
                # last auto-resume's marks, so it is read before this pass writes.
                assistant_id = (state.get("metadata") or {}).get(
                    "assistant_id"
                ) or thread.get("metadata", {}).get("graph_id")
                # A snapshot, not the server's object: a client that returns a live
                # mapping would otherwise see this pass's own close and report the
                # task as "already closed" when deciding to resume.
                raw = {tid: dict(task) for tid, task in
                       (values.get("async_tasks") or {}).items()}
                updates = {}
                for task_id, task in raw.items():
                    if task.get("status") not in OPEN_STATUSES:
                        continue
                    status = (await client.runs.get(
                        thread_id=task["thread_id"], run_id=task["run_id"]
                    ))["status"]
                    if status not in OPEN_STATUSES:
                        updates[task_id] = updated_task(task, status)
                marked = {tid: _marked(t, _CLOSED) for tid, t in updates.items()}
                if marked:
                    # The one write: the closes, and their mark. It goes first.
                    await client.threads.update_state(
                        thread_id, {"async_tasks": marked}, checkpoint_id=None,
                        as_node=_STATE_WRITER,
                    )
                tasks = _merge(raw, marked)
                # The in-memory merge: raw state + this pass's closes. Replaying
                # the checkpoint table adds a sqlite dependency and, when the
                # history cannot be read, silently drops the close marks that
                # decide a resume.
                after = tasks
                count = len(_messages(values))
                recorded = await asyncio.to_thread(_progress_read, db_path, thread_id)
                progressed = recorded is None or count > recorded
                auto_resumes = sum(
                    v == _NOTIFIED for t in after.values() for v in _events(t).values()
                )
                resumed = False
                closed_this_pass = False
                for task_id, task in after.items():
                    # A close without a mark was made by the parent's own run
                    # (it closed while the parent still ran) — no turn ended.
                    if _events(task).get(_close_key(task)) != _CLOSED or task.get(
                        "status") not in _TERMINAL_STATUSES:
                        continue
                    # The PRE-write entry: `tasks` already carries this pass's close,
                    # so reading it here would make the task look closed-for-ages
                    # and `should_resume_parent` would never fire.
                    before = raw.get(task_id, {})
                    open_tasks = [
                        t for tid, t in after.items()
                        if tid != task_id and t.get("status") in OPEN_STATUSES
                    ]
                    ok, reason = should_resume_parent(
                        before, task, thread.get("status"), open_tasks,
                        auto_resumes, progressed,
                    )
                    resumed_ok = ok and await _resume_parent(
                        client, db_path, thread, assistant_id, count,
                        _task_message(task_id, task["status"]),
                    )
                    closed_this_pass = closed_this_pass or ok
                    if not ok:
                        logger.debug("async reconcile: %s not resumed — %s",
                                     str(task_id)[:8], reason)
                    # Anything but a created run leaves the close closed and
                    # no longer resumable: a failed create is not retried.
                    settled = _NOTIFIED if resumed_ok else _SKIPPED
                    await client.threads.update_state(
                        thread_id,
                        {"async_tasks": {task_id: _marked(task, settled)}},
                        checkpoint_id=None,
                        as_node=_STATE_WRITER,
                    )
                    tasks[task_id] = _marked({**before, **task}, settled)
                    resumed = resumed or resumed_ok
                if marked and await _shows(client, thread_id, after):
                    closed += len(marked)
                # The second trigger: a turn that ended with no task open and
                # todos unfinished — nothing would ever resume it. A close
                # that could not resume yet is left to the next pass, not
                # taken over here.
                if (thread.get("status") == "idle" and not resumed
                        and _recent(thread)
                        and not closed_this_pass
                        and not any(t.get("status") in OPEN_STATUSES
                                    for t in after.values())):
                    reason = _no_resume_reason(
                        values, assistant_id, auto_resumes, progressed
                    )
                    if reason is None:
                        resumed = await _resume_parent(
                            client, db_path, thread, assistant_id, count,
                            "[auto] You still have unfinished todos. Continue "
                            "with the next one.",
                        )
                    elif (reason != "no todos" and not progressed
                          and _stall_logged(thread_id, count)):
                        # Once per message count — a user's message re-arms it.
                        logger.info(
                            "async reconcile: %s has unfinished todos but was "
                            "not resumed — %s", thread_id, reason
                        )
                _reconciled[thread_id] = (
                    marker,
                    {tid: (t.get("thread_id"), t.get("run_id"))
                     for tid, t in after.items()
                     if t.get("status") in OPEN_STATUSES},
                )
            except Exception as e:
                # A failed visit must not leave a half result cached.
                _reconciled.pop(thread_id, None)
                if thread_id not in _warned_threads:
                    _warned_threads.add(thread_id)
                    logger.warning(
                        "async reconcile: thread %s cannot be reconciled: %s",
                        thread_id, str(e).splitlines()[0][:300],
                    )
        if len(threads) < 100:
            break
        offset += len(threads)
    for thread_id in list(_reconciled):
        if thread_id not in seen:
            del _reconciled[thread_id]
    return closed


async def _shows(client, thread_id: str, tasks: dict) -> bool:
    """Whether the thread's state now reads back with these closes in it."""
    try:
        state = await client.threads.get_state(thread_id)
    except Exception:
        return False
    shown = (state.get("values") or {}).get("async_tasks") or {}
    return all(shown.get(tid, {}).get("status") == t.get("status")
               for tid, t in tasks.items())


_INTERNAL_SECRET = secrets.token_hex(16)
_PUBLIC_PATHS = frozenset(
    {
        "/auth/register",
        "/auth/login",
        "/auth/logout",
        "/ok",
        "/info",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/metrics",
    }
)
_THREAD_PATH_RE = re.compile(r"^/threads/([^/]+)(?:/|$)")
_RESOURCE_SESSION_RE = re.compile(r"(?:^|/)\.smart-cyto/([^/]+)(?:/|$)")
_RESOURCE_USER_RE = re.compile(r"(?:^|/)users/([^/]+)(?:/|$)")


_LOCAL_USER_DICT = {
    "id": users.LOCAL_USER_ID,
    "username": users.LOCAL_USER_ID,
    "role": "user",
    "created_at": None,
    "disabled": False,
}


def _is_internal_request(scope: dict, headers: dict[str, str]) -> bool:
    if scope.get("root_path") == "/noauth":
        return True
    provided = headers.get("x-sc-internal", "")
    if provided and hmac.compare_digest(provided, _INTERNAL_SECRET):
        return True
    env_tok = os.environ.get("SC_INTERNAL_TOKEN", "").strip()
    if env_tok and provided and hmac.compare_digest(provided, env_tok):
        return True
    return False


class _AuthMiddleware:
    """Resolve user identity per request and guard LangGraph ``/threads/{id}`` ownership."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path") or ""
        headers = {
            k.decode("latin1").lower(): v.decode("latin1")
            for k, v in (scope.get("headers") or [])
        }

        if path in _PUBLIC_PATHS or _is_internal_request(scope, headers):
            await self.app(scope, receive, send)
            return

        mode = users.auth_mode()
        user: dict | None = None

        if mode == "off":
            user = dict(_LOCAL_USER_DICT)
        else:
            bearer = identity._extract_bearer(headers.get("authorization", ""))
            if bearer is not None:
                user = await asyncio.to_thread(users.resolve_token, bearer)
                if user is None:
                    await identity._send_json(send, 401, {"detail": "Invalid token"})
                    return
            else:
                cookie_tok = identity._parse_cookie(
                    headers.get("cookie", ""), users.SESSION_COOKIE
                )
                if cookie_tok:
                    user = await asyncio.to_thread(users.resolve_token, cookie_tok)
                    if user is None and mode == "required":
                        await identity._send_json(
                            send, 401, {"detail": "Invalid or expired session"}
                        )
                        return
                if user is None:
                    if mode == "required":
                        await identity._send_json(
                            send, 401, {"detail": "Authentication required"}
                        )
                        return
                    user = dict(_LOCAL_USER_DICT)

        # Refuse access to any /threads/{id}... owned by a different user.
        m = _THREAD_PATH_RE.match(path)
        if m and m.group(1) != "search":
            tid = m.group(1)
            row = await asyncio.to_thread(get_session, tid)
            if row is not None and row.get("user_id") != user["id"]:
                await identity._send_json(send, 404, {"detail": "Session not found"})
                return

        scope.setdefault("state", {})["user"] = user
        token = identity._CURRENT_USER.set(user["id"])
        try:
            await self.app(scope, receive, send)
        finally:
            identity._CURRENT_USER.reset(token)


async def _reconcile_forever() -> None:
    client = get_client(url=AGENT_URL, headers={"x-sc-internal": _INTERNAL_SECRET})
    while True:
        try:
            closed = await _reconcile_once(client)
            if closed:
                logger.info("async reconcile: closed %d task(s)", closed)
        except Exception as e:
            logger.warning("async reconcile pass failed: %s", e)
        await asyncio.sleep(RECONCILE_INTERVAL)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_reconcile_forever())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="Session Server", version="0.1.0", lifespan=lifespan)
app.add_middleware(_AuthMiddleware)


def _request_user(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if user is None:
        return users.ensure_local_user()
    return user


def _request_user_id(request: Request) -> str:
    return _request_user(request)["id"]


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=users.SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
    )


async def _assert_session_owner(session_id: str, user_id: str) -> None:
    """Raise 404 if ``session_id`` exists in the sessions table for another user."""
    row = await asyncio.to_thread(get_session, session_id)
    if row is not None and row.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail="Session not found")


# ---------------------------------------------------------------------------
# Auth routes: /auth/register, /auth/login, /auth/logout, /auth/me
# ---------------------------------------------------------------------------


@app.post("/auth/register")
async def handle_register(request: Request):
    if not users.allow_signup():
        raise HTTPException(status_code=403, detail="Signup is disabled")
    body = await request.json() if await request.body() else {}
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    try:
        user = await asyncio.to_thread(users.create_user, username, password)
    except ValueError as e:
        msg = str(e)
        status = 409 if "already exists" in msg.lower() else 400
        raise HTTPException(status_code=status, detail=msg)
    token = await asyncio.to_thread(users.issue_token, user["id"], "session")
    resp = JSONResponse({"token": token, "user": user}, status_code=201)
    _set_session_cookie(resp, token)
    return resp


@app.post("/auth/login")
async def handle_login(request: Request):
    body = await request.json() if await request.body() else {}
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    user = await asyncio.to_thread(users.authenticate, username, password)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = await asyncio.to_thread(users.issue_token, user["id"], "session")
    resp = JSONResponse({"token": token, "user": user})
    _set_session_cookie(resp, token)
    return resp


@app.post("/auth/logout")
async def handle_logout(request: Request):
    tok = identity._extract_bearer(request.headers.get("authorization", ""))
    if not tok:
        tok = request.cookies.get(users.SESSION_COOKIE)
    if tok:
        await asyncio.to_thread(users.revoke_token, tok)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(key=users.SESSION_COOKIE, path="/")
    return resp


@app.get("/auth/me")
async def handle_auth_me(request: Request):
    user = _request_user(request)
    if user.get("id") == users.LOCAL_USER_ID:
        user = await asyncio.to_thread(users.ensure_local_user)
    return JSONResponse(user)


# ---------------------------------------------------------------------------
# GET /sessions — list sessions
# ---------------------------------------------------------------------------


def _session_has_files(session_id: str) -> bool:
    """Whether the session has anything on disk (a transcript's artifacts).

    Presence of the directory alone is not enough — an empty one is what a
    session that never ran anything leaves behind. Only the top level is
    looked at: one entry is all the caller needs, and the walk that lists
    them already exists at ``/artifacts/{session_id}``.
    """
    try:
        return next(artifacts.session_directory(session_id).iterdir(), None) is not None
    except OSError:
        return False  # missing, unreadable, or not a directory
    except artifacts.ArtifactError:
        # An id that cannot address a session directory (a multi-part or ".."
        # one — POST /sessions accepts an explicit thread_id) is a row with
        # nothing on disk, not a reason to fail the whole listing.
        return False


def _remote_identity_headers(request: Request | None, user_id: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    token = config.mcp_token()
    if token:
        headers["authorization"] = f"Bearer {token}"
        if os.environ.get("SC_TRUST_AGENT_HEADER") == "1" and user_id:
            headers["x-smart-cyto-user"] = user_id
        return headers
    if request is not None:
        auth = request.headers.get("authorization")
        if auth:
            headers["authorization"] = auth
    if user_id:
        headers["x-smart-cyto-user"] = user_id
    return headers


_PROBE_TIMEOUT_S = 2.0
_PROBE_CONCURRENCY = 32


async def _probe_has_files_remote(
    session_id: str,
    request: Request | None = None,
    user_id: str = users.LOCAL_USER_ID,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, bool]:
    """Return ``(has_files, unreachable)`` for one remote existence probe.

    Hits ``GET {REMOTE}/artifacts/{session_id}/exists`` first (a cheap
    top-level ``iterdir()`` check returning ``{"has_files": bool}``). When the
    hub answers ``404`` or ``405`` (for instance, before the hub is
    redeployed), falls back to ``GET {REMOTE}/artifacts/{session_id}`` on the
    same client.

    ``unreachable`` is True when either request fails before any HTTP response
    (connection error, timeout) — the signal that the hub is down. Any other
    non-200 answer or malformed JSON is just "no files", not an unreachable
    hub.
    """
    if client is None:
        async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as local_client:
            return await _probe_has_files_remote(
                session_id, request, user_id, client=local_client
            )
    try:
        headers = _remote_identity_headers(request, user_id)
        # wait_for bounds the probe even when a transport ignores the
        # client timeout (e.g. a stalled stub).
        res = await asyncio.wait_for(
            client.get(f"{REMOTE}/artifacts/{session_id}/exists", headers=headers),
            timeout=_PROBE_TIMEOUT_S,
        )
    except Exception:
        return False, True
    if res.status_code == 200:
        try:
            body = res.json()
        except Exception:
            return False, False
        if isinstance(body, dict) and "has_files" in body:
            return bool(body["has_files"]), False
        return False, False
    if res.status_code in (404, 405):
        try:
            fallback = await asyncio.wait_for(
                client.get(f"{REMOTE}/artifacts/{session_id}", headers=headers),
                timeout=_PROBE_TIMEOUT_S,
            )
        except Exception:
            return False, True
        if fallback.status_code != 200:
            return False, False
        try:
            return bool(fallback.json()), False
        except Exception:
            return False, False
    return False, False


async def _session_has_files_remote(
    session_id: str,
    request: Request | None = None,
    user_id: str = users.LOCAL_USER_ID,
) -> bool:
    """`_session_has_files` on the MCP server, via ``/exists`` with listing fallback.

    Queries ``/artifacts/{session_id}/exists`` (falling back to the full
    listing on ``404``/``405``); a failed request is said to have no files.
    """
    has_files, _unreachable = await _probe_has_files_remote(
        session_id, request, user_id
    )
    return has_files


@app.get("/sessions")
async def handle_list_sessions(request: Request):
    limit = int(request.query_params.get("limit", 50))
    offset = int(request.query_params.get("offset", 0))
    user_id = _request_user_id(request)
    archived_param = request.query_params.get("archived")
    archived = (
        None
        if archived_param is None
        else archived_param.lower() not in ("0", "false", "no")
    )

    def _list() -> list[dict]:
        # A session driven straight through the platform API never bumps
        # updated_at, so its row alone can't say whether it is empty. The
        # filesystem can — and the UI needs that to tell an unused row from
        # a real session whose transcript it cannot load.
        kwargs: dict = {"limit": limit, "offset": offset}
        params = inspect.signature(list_sessions).parameters
        if "user_id" in params:
            kwargs["user_id"] = user_id
        if "archived" in params:
            kwargs["archived"] = archived
        return list_sessions(**kwargs)

    rows = await asyncio.to_thread(_list)
    if not rows:
        return JSONResponse(rows)
    sem = asyncio.Semaphore(_PROBE_CONCURRENCY)

    if REMOTE:
        async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as client:
            # Probe the first row alone: if that fails at the transport level the
            # hub is unreachable, and the rest get False without spawning a
            # timeout's worth of requests. The state is per-request, so the next
            # /sessions call probes again once the hub is back.
            first = rows[0]
            has_files, unreachable = await _probe_has_files_remote(
                first["thread_id"], request, user_id, client=client
            )
            first["has_files"] = has_files
            if unreachable:
                for row in rows[1:]:
                    row["has_files"] = False
                return JSONResponse(rows)

            stop = False

            async def probe(row: dict) -> None:
                nonlocal stop
                async with sem:
                    if stop:
                        row["has_files"] = False
                        return
                    has_files, unreachable = await _probe_has_files_remote(
                        row["thread_id"], request, user_id, client=client
                    )
                    row["has_files"] = has_files
                    if unreachable:
                        stop = True

            await asyncio.gather(*(probe(row) for row in rows[1:]))
    else:
        async def probe_local(row: dict) -> None:
            async with sem:
                row["has_files"] = await asyncio.to_thread(
                    _session_has_files, row["thread_id"]
                )

        await asyncio.gather(*(probe_local(row) for row in rows))
    return JSONResponse(rows)


# ---------------------------------------------------------------------------
# POST /sessions — create a new session (thread)
# ---------------------------------------------------------------------------


@app.post("/sessions")
async def handle_create_session(request: Request):
    body = await request.json() if await request.body() else {}
    thread_id = body.get("thread_id") or str(uuid.uuid4())
    name = _extract_name(body)
    user_id = _request_user_id(request)

    def _create():
        return upsert_session(thread_id, name=name, user_id=user_id)

    try:
        session = await asyncio.to_thread(_create)
    except PermissionError:
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse(session, status_code=201)


# ---------------------------------------------------------------------------
# GET /sessions/{thread_id} — get a single session
# ---------------------------------------------------------------------------


@app.get("/sessions/{thread_id}")
async def handle_get_session(thread_id: str, request: Request):
    user_id = _request_user_id(request)
    session = await asyncio.to_thread(get_session, thread_id, user_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse(session)


# ---------------------------------------------------------------------------
# PATCH /sessions/{thread_id} — update session metadata (e.g. name)
# ---------------------------------------------------------------------------


@app.patch("/sessions/{thread_id}")
async def handle_update_session(thread_id: str, request: Request):
    body = await request.json() if await request.body() else {}
    name = _extract_name(body)
    archived = body.get("archived")
    if archived is not None:
        archived = bool(archived)
    user_id = _request_user_id(request)

    def _update():
        existing = get_session(thread_id, user_id=user_id)
        if existing is None:
            return None
        return upsert_session(
            thread_id, name=name, user_id=user_id, archived=archived
        )

    session = await asyncio.to_thread(_update)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse(session)


# ---------------------------------------------------------------------------
# DELETE /sessions/{thread_id} — delete a session
# ---------------------------------------------------------------------------


@app.delete("/sessions/{thread_id}")
async def handle_delete_session(thread_id: str, request: Request):
    user_id = _request_user_id(request)
    ok = await asyncio.to_thread(delete_session, thread_id, user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------------------
# GET /resource/{path:path}, /artifacts/{session_id}[, /preview] — session files
#
# The logic is `mcp_server.artifacts` (the MCP server's single source of
# truth). With SC_MCP_SERVER set it runs there and the handlers below proxy;
# without one it runs on this host, against this host's disk.
# ---------------------------------------------------------------------------


def _is_allowed_resource(file_path: Path) -> bool:
    return artifacts.is_allowed_resource(file_path)


@app.api_route("/resource/{path:path}", methods=["GET", "HEAD"])
async def handle_get_resource(path: str, request: Request):
    user_id = _request_user_id(request)
    # Refuse paths pointing at another user's isolated tree or session.
    # Remote hub paths embed the hub's uid for the user's tree, a different id
    # namespace from this workstation's user id; the hub's bearer token decides
    # which tree is served there, so only check locally.
    um = None if REMOTE else _RESOURCE_USER_RE.search(path)
    if um and um.group(1) != user_id:
        raise HTTPException(status_code=403, detail="Forbidden")
    sm = _RESOURCE_SESSION_RE.search(path)
    if sm:
        await _assert_session_owner(sm.group(1), user_id)
    if REMOTE:
        return await _proxy(request, f"/resource/{path}", user_id=user_id)
    try:
        file_path = await asyncio.to_thread(artifacts.resource_file, path)
    except artifacts.ArtifactError as e:
        raise HTTPException(e.status_code, e.detail)
    return artifacts.file_response(file_path, head=request.method == "HEAD")


@app.get("/artifacts/{session_id}")
async def handle_list_artifacts(session_id: str, request: Request):
    user_id = _request_user_id(request)
    if REMOTE:
        await _assert_session_owner(session_id, user_id)
        return await _proxy(request, f"/artifacts/{session_id}", user_id=user_id)
    try:
        listing = await asyncio.to_thread(artifacts.list_artifacts, session_id)
    except artifacts.ArtifactError as e:
        raise HTTPException(e.status_code, e.detail)
    return JSONResponse(listing)


@app.get("/artifacts/{session_id}/preview")
async def handle_preview_artifact(session_id: str, request: Request, path: str = ""):
    user_id = _request_user_id(request)
    if REMOTE:
        await _assert_session_owner(session_id, user_id)
        return await _proxy(
            request, f"/artifacts/{session_id}/preview", path, user_id=user_id
        )
    try:
        # Both the validation (including ownership) and the read go through the
        # thread, like every other filesystem call here: `langgraph dev` wraps
        # the app in blockbuster, and `Path.resolve()` is a blocking
        # `os.readlink` the moment a path component is a symlink.
        body = await asyncio.to_thread(artifacts.read_preview, session_id, path)
    except artifacts.ArtifactError as e:
        raise HTTPException(e.status_code, e.detail)
    return JSONResponse(body)


async def _proxy(
    request: Request,
    path: str,
    query_path: str | None = None,
    user_id: str = users.LOCAL_USER_ID,
) -> Response:
    """Forward to the MCP server's copy of `path`; its status and body pass through.

    The body is streamed, never buffered: a download is the 382 MB object as
    often as a PNG. GET keeps the remote's `content-type`, range headers (a
    206 from the remote is a 206 here) and `content-length` — the upstream
    length is what stops a dropped stream from reading as a short file. HEAD
    is a GET with the body dropped; the server writes `content-length: 0`, so
    the remote's length is sent explicitly instead.
    """
    url = f"{REMOTE}{path}"
    if query_path is not None:
        url += f"?path={quote(query_path)}"
    extra_headers = _remote_identity_headers(request, user_id)
    upstream, client = await _request_upstream(
        url, request.headers.get("range"), extra_headers
    )
    passed = {k: v for k, v in upstream.headers.items() if k in _PROXIED_HEADERS}
    try:
        if request.method == "HEAD":
            return Response(status_code=upstream.status_code, headers={
                **passed, "content-length": upstream.headers.get("content-length", "0"),
            })
        return StreamingResponse(
            upstream.aiter_raw(),
            status_code=upstream.status_code,
            headers=passed,
            background=BackgroundTask(_close, upstream, client),
        )
    except BaseException:
        await upstream.aclose()
        await client.aclose()
        raise


async def _request_upstream(
    url: str,
    range_header: str | None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[httpx.Response, httpx.AsyncClient]:
    """GET `url` from the MCP server, still streaming; a 502 when it cannot.

    An explicit `follow_redirects=False` matters: left to the client's default
    it re-reads every response into memory before returning it, which buffers
    the whole file.
    """
    client = httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=300.0))
    headers = dict(extra_headers or {})
    if range_header:
        headers["range"] = range_header
    try:
        # Send an absolute URL to the base as-is; a relative one is joined on.
        upstream = await client.send(
            client.build_request("GET", url, headers=headers),
            stream=True, follow_redirects=False,
        )
    except httpx.HTTPError as e:
        await client.aclose()
        raise HTTPException(502, f"MCP server file access failed: {e}")
    if upstream.has_redirect_location:
        # Refused, never followed: the reply the remote gave is the reply.
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(502, f"MCP server file access redirected ({upstream.status_code})")
    return upstream, client


async def _close(upstream: httpx.Response, client: httpx.AsyncClient) -> None:
    await upstream.aclose()
    await client.aclose()


# The artifact logic is `mcp_server.artifacts`; these names keep it reachable
# from here, under the ones it has always had.
session_directory = artifacts.session_directory
collect_artifacts = artifacts.collect_artifacts
classify_artifact = artifacts.classify_artifact
preview_artifact = artifacts._preview
_preview_path = artifacts._preview_path
MAX_ARTIFACT_DEPTH = artifacts.MAX_ARTIFACT_DEPTH
PREVIEW_MAX_BYTES = artifacts.PREVIEW_MAX_BYTES
PREVIEW_MAX_ROWS = artifacts.PREVIEW_MAX_ROWS


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_name(body: dict) -> str | None:
    """Extract 'name' from {name: ...} or {metadata: {name: ...}}."""
    if "name" in body and body["name"] is not None:
        return str(body["name"])
    if isinstance(body.get("metadata"), dict):
        name = body["metadata"].get("name")
        if name is not None:
            return str(name)
    return None
