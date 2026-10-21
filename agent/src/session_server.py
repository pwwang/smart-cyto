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
import csv
import io
import json
import logging
import mimetypes
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from langgraph_sdk import get_client
from src.auto_check_async_tasks import OPEN_STATUSES, updated_task
from src.config import AGENT_URL, MCP_WORKDIR, WORKDIR
from src.sqlite_checkpointer import (
    _db_path,
    delete_session,
    get_session,
    list_sessions,
    upsert_session,
)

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

# Threads whose write has already been warned about — each one is logged once
# per process, not once per pass.
_warned_threads: set[str] = set()

# (thread, message count) pairs whose todo stall was logged — see `_stall_logged`.
_todo_logged: set[tuple[str, int]] = set()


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

    A parent whose own thread is busy is skipped (its next model call polls).
    Every thread's failure is contained: warned once, skipped from then on.
    Closes are durable first (one write, with their marks), the parent is
    resumed second, so a crash at any point never resumes a task twice.
    """
    closed = 0
    offset = 0
    while True:
        threads = await client.threads.search(
            limit=100, offset=offset, sort_by="updated_at", sort_order="desc"
        )
        for thread in threads:
            thread_id = thread["thread_id"]
            if thread.get("status") == "busy":
                continue
            try:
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
                updates = {
                    task_id: updated_task(
                        task,
                        (await client.runs.get(thread_id=task["thread_id"],
                                               run_id=task["run_id"]))["status"],
                    )
                    for task_id, task in raw.items()
                    if task.get("status") in OPEN_STATUSES
                    and (await client.runs.get(thread_id=task["thread_id"],
                                               run_id=task["run_id"]))["status"]
                    not in OPEN_STATUSES
                }
                marked = {tid: _marked(t, _CLOSED) for tid, t in updates.items()}
                if marked:
                    # The one write: the closes, and their mark. It goes first.
                    await client.threads.update_state(
                        thread_id, {"async_tasks": marked}, checkpoint_id=None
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
            except Exception as e:
                if thread_id not in _warned_threads:
                    _warned_threads.add(thread_id)
                    logger.warning(
                        "async reconcile: thread %s cannot be reconciled: %s",
                        thread_id, str(e).splitlines()[0][:300],
                    )
        if len(threads) < 100:
            return closed
        offset += len(threads)


async def _shows(client, thread_id: str, tasks: dict) -> bool:
    """Whether the thread's state now reads back with these closes in it."""
    try:
        state = await client.threads.get_state(thread_id)
    except Exception:
        return False
    shown = (state.get("values") or {}).get("async_tasks") or {}
    return all(shown.get(tid, {}).get("status") == t.get("status")
               for tid, t in tasks.items())


async def _reconcile_forever() -> None:
    client = get_client(url=AGENT_URL)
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
        return next(session_directory(session_id).iterdir(), None) is not None
    except OSError:
        return False  # missing, unreadable, or not a directory
    except HTTPException:
        # An id that cannot address a session directory (a multi-part or ".."
        # one — POST /sessions accepts an explicit thread_id) is a row with
        # nothing on disk, not a reason to fail the whole listing.
        return False


@app.get("/sessions")
async def handle_list_sessions(request: Request):
    limit = int(request.query_params.get("limit", 50))
    offset = int(request.query_params.get("offset", 0))

    def _list() -> list[dict]:
        # A session driven straight through the platform API never bumps
        # updated_at, so its row alone can't say whether it is empty. The
        # filesystem can — and the UI needs that to tell an unused row from
        # a real session whose transcript it cannot load.
        rows = list_sessions(limit=limit, offset=offset)
        for row in rows:
            row["has_files"] = _session_has_files(row["thread_id"])
        return rows

    return JSONResponse(await asyncio.to_thread(_list))


# ---------------------------------------------------------------------------
# POST /sessions — create a new session (thread)
# ---------------------------------------------------------------------------


@app.post("/sessions")
async def handle_create_session(request: Request):
    body = await request.json() if await request.body() else {}
    thread_id = body.get("thread_id") or str(uuid.uuid4())
    name = _extract_name(body)

    def _create():
        return upsert_session(thread_id, name=name)

    session = await asyncio.to_thread(_create)
    return JSONResponse(session, status_code=201)


# ---------------------------------------------------------------------------
# GET /sessions/{thread_id} — get a single session
# ---------------------------------------------------------------------------


@app.get("/sessions/{thread_id}")
async def handle_get_session(thread_id: str):
    session = await asyncio.to_thread(get_session, thread_id)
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

    def _update():
        session = get_session(thread_id)
        if session is None:
            return upsert_session(thread_id, name=name)
        return upsert_session(thread_id, name=name)

    session = await asyncio.to_thread(_update)
    return JSONResponse(session)


# ---------------------------------------------------------------------------
# DELETE /sessions/{thread_id} — delete a session
# ---------------------------------------------------------------------------


@app.delete("/sessions/{thread_id}")
async def handle_delete_session(thread_id: str):
    ok = await asyncio.to_thread(delete_session, thread_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------------------
# GET /resource/{path:path} — serve MCP resources (plots, etc.)
# ---------------------------------------------------------------------------


def _is_allowed_resource(file_path: Path) -> bool:
    """Plots and data live under the working directory or the MCP data dir.

    Restricting to these two trees prevents the endpoint from serving
    arbitrary files from the agent host (e.g. /resource/etc/passwd).
    """
    resolved = file_path.resolve()
    return resolved.is_relative_to(Path(WORKDIR).resolve()) or resolved.is_relative_to(
        Path(MCP_WORKDIR).resolve()
    )


@app.get("/resource/{path:path}")
async def handle_get_resource(path: str):
    # The URL path may not have a leading / (e.g. /resource/home/.../4.png).
    # Restore the absolute filesystem path.
    if not path.startswith("/"):
        path = "/" + path
    file_path = Path(path)
    if not _is_allowed_resource(file_path):
        raise HTTPException(403, "Forbidden")
    if not file_path.is_file():
        raise HTTPException(404, "Resource not found")
    media_type, _ = mimetypes.guess_type(str(file_path))
    return FileResponse(
        file_path,
        media_type=media_type or "application/octet-stream",
    )


# ---------------------------------------------------------------------------
# GET /artifacts/{session_id} — list the files a session has generated
# ---------------------------------------------------------------------------

# How far below the session root the walk goes. Artifacts sit at the root
# (samples.tsv, seurat_object.qs2) or one directory down (the daemon's
# `{tag}-output/` plot directories); three leaves room for a nested run
# without letting the walk wander.
MAX_ARTIFACT_DEPTH = 3

# Extension → kind. Anything unlisted is `internal` (the SQLite job queue and
# its journals, qdrant stores, stray files) — what the UI tucks away.
_ARTIFACT_KINDS = {
    ".png": "plot",
    ".svg": "plot",
    ".jpg": "plot",
    ".jpeg": "plot",
    ".pdf": "plot",
    ".csv": "table",
    ".tsv": "table",
    ".xlsx": "table",
    ".qs2": "object",
    ".rds": "object",
    ".h5ad": "object",
    ".html": "report",
    ".json": "data",
    ".md": "markdown",
    ".markdown": "markdown",
    ".log": "log",
    ".txt": "log",
}


def classify_artifact(name: str) -> str:
    """Map a filename to its artifact kind (see `_ARTIFACT_KINDS`)."""
    return _ARTIFACT_KINDS.get(Path(name).suffix.lower(), "internal")


def session_directory(session_id: str) -> Path:
    """The per-session directory the MCP tools write into.

    Mirrors ``mcp_server.utils.workdir`` — same root, same layout, no second
    naming scheme. The id arrives as a path segment, so anything that could
    climb out of ``.smart-cyto`` is refused before it is joined on.
    """
    parts = Path(session_id).parts
    if len(parts) != 1 or parts[0] in (".", ".."):
        raise HTTPException(404, "Session not found")
    return Path(MCP_WORKDIR) / ".smart-cyto" / session_id


def collect_artifacts(session_dir: Path) -> list[dict]:
    """Walk a session directory and describe every file it holds.

    Filenames are not fixed beyond `seurat_object.qs2`/`.json`: the plot
    directory is named after the daemon tag, the QC report is written beside
    the plots, and new tools add new files. So the listing is the walk plus a
    classification, never a hardcoded file list.
    """
    root = Path(session_dir)
    if not root.is_dir():
        return []
    root = root.resolve()
    artifacts: list[dict] = []
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        if len(current.relative_to(root).parts) >= MAX_ARTIFACT_DEPTH:
            dirnames[:] = []  # depth cap — do not descend further
        for filename in filenames:
            try:
                path = (current / filename).resolve()
                # Same containment rule /resource/ serves under, tightened to
                # the session root — which is also what drops a symlink
                # pointing outside the session.
                if not path.is_file() or not _is_allowed_resource(path):
                    continue
                if not path.is_relative_to(root):
                    continue
                rel = path.relative_to(root)
                if len(rel.parts) > MAX_ARTIFACT_DEPTH:
                    continue
                stat = path.stat()
            except OSError:
                continue  # raced a write or a delete — skip, never fail the listing
            artifacts.append(
                {
                    "name": path.name,
                    "rel_path": str(rel),
                    "url": "/resource/" + str(path).lstrip("/"),
                    "kind": classify_artifact(path.name),
                    "ext": path.suffix.lower(),
                    "size": stat.st_size,
                    "mtime": datetime.fromtimestamp(
                        stat.st_mtime, timezone.utc
                    ).isoformat(),
                }
            )
    # Newest first — the artifact just written is the interesting one. ISO-8601
    # UTC sorts lexicographically, so the mtime string orders correctly.
    artifacts.sort(key=lambda a: (a["mtime"], a["rel_path"]), reverse=True)
    return artifacts


@app.get("/artifacts/{session_id}")
async def handle_list_artifacts(session_id: str):
    session_dir = session_directory(session_id)
    return JSONResponse(await asyncio.to_thread(collect_artifacts, session_dir))


# ---------------------------------------------------------------------------
# GET /artifacts/{session_id}/preview?path=<rel_path> — the head of one artifact
# ---------------------------------------------------------------------------

# Read budget. A preview is a glance, never the file: whatever its size, at
# most this many bytes come off disk.
PREVIEW_MAX_BYTES = 64 * 1024

# Table previews carry at most this many data rows (the header is extra), so
# the 18k-row marker table comes back as a screenshot-sized document.
PREVIEW_MAX_ROWS = 50

# Kinds whose bytes are text the browser can show. `plot` renders from its
# `url` (the panel already does that) and `object`/`internal` are the big
# binary files — qs2, RDS, the SQLite queue — so none of the three is read.
_PREVIEWABLE_KINDS = {"table", "report", "data", "log", "markdown"}

_TABLE_DELIMITERS = {".csv": ",", ".tsv": "\t"}


def _preview_path(session_id: str, rel_path: str) -> Path:
    """Resolve a listing `rel_path` against the session root, or refuse it.

    The path arrives from the browser, so it is treated as hostile: absolute
    paths, any `..` segment, and anything resolving outside the session are
    refused before the filesystem is touched. Like the listing, containment is
    checked on the **resolved** path — that is what drops a symlink pointing
    out of the session.
    """
    parts = Path(rel_path).parts
    if not rel_path or Path(rel_path).is_absolute() or ".." in parts:
        raise HTTPException(400, "Invalid path")
    session_dir = session_directory(session_id).resolve()
    path = (session_dir / rel_path).resolve()
    if not path.is_relative_to(session_dir):
        raise HTTPException(400, "Invalid path")
    return path


def _pretty_json(text: str) -> str:
    """Pretty-print a JSON head, or leave it raw when it does not parse.

    A head cut by the byte cap never parses, which is the common case for the
    big files — the raw text is the honest answer there.
    """
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except ValueError:
        return text


def _parse_table(
    text: str, suffix: str, cut: bool
) -> tuple[list[str], list[list[str]], int]:
    """Split a table head into (header, rows, data rows present in the head).

    Parsing is `csv.reader` with the delimiter chosen by extension, so
    RFC-4180 quoting and embedded delimiters are handled by the stdlib rather
    than by a split on the raw text. What it is *not* is a full CSV parser
    over the whole file: the head is what was read, so a quoted field spanning
    the byte cap arrives unterminated — that raises, and the naive fallback
    below keeps the rows that did parse.
    """
    delimiter = _TABLE_DELIMITERS.get(suffix, ",")
    try:
        parsed = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error:
        parsed = [line.split(delimiter) for line in text.splitlines()]
    if cut and parsed:
        parsed.pop()  # the byte cap cut this row mid-field — show no half row
    header = parsed[0] if parsed else []
    body = parsed[1:]
    return header, body, len(body)


def preview_artifact(path: Path, rel_path: str) -> dict:
    """Describe the head of one artifact, in the shape its kind calls for.

    Never reads more than `PREVIEW_MAX_BYTES` off disk, and refuses the
    binary-looking kinds without reading them at all — the 382 MB qs2 is the
    case that rule exists for.
    """
    size = path.stat().st_size
    kind = classify_artifact(path.name)
    base = {
        "previewable": False,
        "kind": kind,
        "rel_path": rel_path.replace(os.sep, "/"),
        "size": size,
        "total_size": size,
        "mime": mimetypes.guess_type(path.name)[0],
        "truncated": False,
        "bytes_read": 0,
        "lines_shown": 0,
    }
    if kind not in _PREVIEWABLE_KINDS:
        return {**base, "reason": "unsupported"}

    with path.open("rb") as handle:
        head = handle.read(PREVIEW_MAX_BYTES)
    bytes_read = len(head)
    by_bytes = bytes_read < size
    # A NUL byte, or a byte no UTF-8 sequence produces: not text, and not
    # something to hand the browser as such.
    if b"\x00" in head:
        return {**base, "bytes_read": bytes_read, "reason": "binary"}
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError:
        return {**base, "bytes_read": bytes_read, "reason": "binary"}

    result = {
        **base,
        "previewable": True,
        "truncated": by_bytes,
        "bytes_read": bytes_read,
    }
    if kind == "table":
        header, body, data_lines = _parse_table(text, path.suffix.lower(), by_bytes)
        rows = body[:PREVIEW_MAX_ROWS]
        result.update(
            columns=header,
            rows=rows,
            # A line of a table is the header plus one data row.
            lines_shown=len(rows) + (1 if header else 0),
            truncated=by_bytes or len(rows) < data_lines,
        )
        if not by_bytes:
            result["total_lines"] = data_lines + (1 if header else 0)
    else:
        if kind == "data":
            text = _pretty_json(text)
        lines = text.splitlines()
        result.update(text=text, lines_shown=len(lines))
        if not by_bytes:
            # Counted only because the whole file is already in hand — a
            # preview never scans to the end just to report a line count.
            result["total_lines"] = len(lines)
    return result


@app.get("/artifacts/{session_id}/preview")
async def handle_preview_artifact(session_id: str, path: str = ""):
    def _read() -> dict:
        # Both the validation and the read go through the thread, like every
        # other filesystem call here: `langgraph dev` wraps the app in
        # blockbuster, and `Path.resolve()` is a blocking `os.readlink` the
        # moment a path component is a symlink.
        target = _preview_path(session_id, path)
        if not target.is_file():
            raise HTTPException(404, "Artifact not found")
        return preview_artifact(target, path)

    return JSONResponse(await asyncio.to_thread(_read))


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
