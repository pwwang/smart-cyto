"""Tests for the server-side async-task reconciliation (session_server.py).

No R, no server: a fake LangGraph client over the shapes the pass reads, and
an empty history db (the writes table is absent, so nothing is "late"). The
pass must close a finished task on an idle parent and resume it exactly once;
it must not resume a busy parent, one with another open task, a cancelled
task, one already resumed, or past the per-thread cap. One unwritable thread
(e.g. a task naming a retired graph) fails without aborting the rest.
"""

from typing import Annotated, Any, Callable, Literal, TypedDict

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.errors import InvalidUpdateError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from src import session_server
from src.auto_check_async_tasks import updated_task


class _NotFoundError(Exception):
    pass


# -- the pure decision --------------------------------------------------------

OPEN_TASK = {"status": "running"}
DONE_TASK = {"status": "pending"}


def _closed(status: str = "success") -> dict:
    return updated_task(DONE_TASK, status)


@pytest.mark.parametrize(
    "before, after, parent, open_tasks, resumes, resume",
    [
        (DONE_TASK, _closed(), "idle", [], 0, ""),
        (DONE_TASK, _closed(), "idle", [], 11, ""),
        (DONE_TASK, _closed(), "busy", [], 0, "busy"),
        (DONE_TASK, _closed(), "idle", [OPEN_TASK], 0, "open"),
        (DONE_TASK, _closed("cancelled"), "idle", [], 0, "cancelled"),
        (_closed(), _closed(), "idle", [], 0, "not closed this pass"),
        (DONE_TASK, _closed(), "idle", [], 1000, "cap"),
    ],
)
def test_should_resume_parent(before, after, parent, open_tasks, resumes, resume):
    ok, reason = session_server.should_resume_parent(
        before, after, parent, open_tasks, resumes
    )
    if resume:
        assert not ok and resume in reason, (ok, reason)
    else:
        assert ok, reason


# -- the pass -----------------------------------------------------------------


class FakeClient:
    """Thread state as a plain dict: update_state merges, get_state reads back."""

    def __init__(
        self,
        threads: dict[str, str],
        states: dict[str, dict],
        runs: dict[tuple[str, str], str],
        fail_threads: set[str] | None = None,
        fail_create: bool = False,
        thread_metadata: dict[str, dict] | None = None,
        timestamps: dict[str, tuple[str, str]] | None = None,
    ):
        self.thread_status = threads
        self.thread_metadata = thread_metadata or {}
        self.states = {t: {k: dict(v) for k, v in s.items()} for t, s in states.items()}
        # The other channels (messages, todos).
        self.values: dict[str, dict] = {}
        self.run_status = runs
        self.fail_threads = fail_threads or set()
        self.fail_create = fail_create
        # thread_id -> (state_updated_at, updated_at); None means a fresh now()
        # per search, as the real API returns after a state change.
        self.timestamps = timestamps
        self.created: list[dict] = []
        self.updates: list[tuple[str, dict, str | None]] = []
        self.search_selects: list = []
        self.get_state_calls: list[str] = []
        self.run_get_calls: list[tuple[str, str]] = []
        self.threads = self._Threads(self)
        self.runs = self._Runs(self)

    class _Threads:
        def __init__(self, outer):
            self.outer = outer

        async def search(self, limit, offset, sort_by, sort_order, select=None):
            self.outer.search_selects.append(select)
            ids = list(self.outer.thread_status)
            from datetime import datetime, timezone
            now = datetime.now(timezone.utc).isoformat()
            out = []
            for t in ids[offset:offset + limit]:
                if self.outer.timestamps is not None:
                    state_updated_at, updated_at = self.outer.timestamps[t]
                else:
                    state_updated_at = updated_at = now
                out.append({
                    "thread_id": t, "status": self.outer.thread_status[t],
                    # The real API always carries this; the todos trigger keys on it.
                    "updated_at": updated_at,
                    "state_updated_at": state_updated_at,
                    "metadata": self.outer.thread_metadata.get(t, {}),
                })
            return out

        async def get_state(self, thread_id):
            self.outer.get_state_calls.append(thread_id)
            # A checkpoint the parent's own run wrote: it still carries the
            # assistant id, though the graph's state does not.
            return {
                "metadata": {"assistant_id": "main-assistant"},
                "values": {"async_tasks": self.outer.states.get(thread_id, {}),
                           **self.outer.values.get(thread_id, {})},
            }

        async def update_state(self, thread_id, values, *, as_node=None,
                               checkpoint_id=None):
            self.outer.updates.append((thread_id, values, as_node))
            tasks = self.outer.states.setdefault(thread_id, {})
            for task_id, update in (values.get("async_tasks") or {}).items():
                if str(update.get("thread_id", "")).startswith("old-"):
                    raise _NotFoundError("Graph 'retired_agent' not found")
                tasks[task_id] = {**tasks.get(task_id, {}), **update}

    class _Runs:
        def __init__(self, outer):
            self.outer = outer

        async def get(self, thread_id, run_id):
            self.outer.run_get_calls.append((thread_id, run_id))
            return {"status": self.outer.run_status[(thread_id, run_id)]}

        async def create(self, thread_id, assistant_id, input):
            if self.outer.fail_create:
                raise RuntimeError("thread is busy")
            self.outer.created.append(
                {"thread_id": thread_id, "assistant_id": assistant_id, "input": input}
            )
            return {"run_id": "auto-run"}


def _client(**kwargs) -> FakeClient:
    defaults = dict(
        threads={"p-idle": "idle", "p-busy": "busy", "p-old": "idle"},
        states={
            "p-idle": {
                "t1": {"task_id": "t1", "thread_id": "sub-1", "run_id": "r1",
                       "status": "pending"},
            },
            "p-busy": {
                "t4": {"task_id": "t4", "thread_id": "sub-4", "run_id": "r4",
                       "status": "pending"},
            },
            "p-old": {
                "t5": {"task_id": "t5", "thread_id": "old-5", "run_id": "r5",
                       "status": "pending"},
                "t6": {"task_id": "t6", "thread_id": "sub-6", "run_id": "r6",
                       "status": "pending"},
            },
        },
        runs={
            ("sub-1", "r1"): "success",
            ("sub-4", "r4"): "success",
            ("old-5", "r5"): "error",
            ("sub-6", "r6"): "timeout",
        },
    )
    defaults.update(kwargs)
    return FakeClient(**defaults)


async def _pass(client, tmp_path) -> int:
    # A per-test sidecar db (the progress guard's table is created on write).
    return await session_server._reconcile_once(client, tmp_path / "checkpoints.db")


@pytest.fixture(autouse=True)
def _clear_reconcile_cache():
    session_server._reconciled.clear()
    yield
    session_server._reconciled.clear()


@pytest.mark.asyncio
async def test_search_selects_only_the_fields_the_pass_reads(tmp_path):
    client = _client()
    await _pass(client, tmp_path)

    (select,) = client.search_selects
    assert {"thread_id", "status", "metadata", "updated_at"} <= set(select)
    assert "values" not in select


@pytest.mark.asyncio
async def test_unchanged_threads_are_not_re_read(tmp_path):
    client = _client(
        threads={"p": "idle", "q": "idle"},
        states={"p": {}, "q": {}},
        runs={},
        timestamps={"p": ("s1", "u1"), "q": ("s2", "u2")},
    )

    await _pass(client, tmp_path)
    assert sorted(client.get_state_calls) == ["p", "q"]

    client.get_state_calls.clear()
    await _pass(client, tmp_path)
    assert client.get_state_calls == []


@pytest.mark.asyncio
async def test_changed_timestamp_is_read_again(tmp_path):
    stamps = {"p": ("s1", "u1"), "q": ("s1", "u1")}
    client = _client(
        threads={"p": "idle", "q": "idle"},
        states={"p": {}, "q": {}},
        runs={},
        timestamps=stamps,
    )
    await _pass(client, tmp_path)
    client.get_state_calls.clear()

    stamps["p"] = ("s2", "u1")  # state_updated_at changed
    stamps["q"] = ("s1", "u2")  # updated_at changed
    await _pass(client, tmp_path)

    assert sorted(client.get_state_calls) == ["p", "q"]


@pytest.mark.asyncio
async def test_finished_open_task_triggers_full_read_and_resume(tmp_path):
    client = _client(
        threads={"p": "idle"},
        states={"p": {"t": {"task_id": "t", "thread_id": "sub",
                            "run_id": "run", "status": "pending"}}},
        runs={("sub", "run"): "running"},
        timestamps={"p": ("s1", "u1")},
    )
    await _pass(client, tmp_path)  # caches the open task, writes nothing
    assert client.updates == []
    assert client.created == []

    client.get_state_calls.clear()
    client.run_status[("sub", "run")] = "success"
    closed = await _pass(client, tmp_path)

    assert closed == 1
    assert client.get_state_calls  # full state re-read
    assert client.get_state_calls[0] == "p"
    (run,) = client.created
    assert run["thread_id"] == "p"
    assert "Subagent task t finished with status 'success'" in (
        run["input"]["messages"][0]["content"]
    )
    assert client.states["p"]["t"]["status"] == "success"
    assert client.states["p"]["t"]["reconcile"]["events"] == {"run": "resumed"}


@pytest.mark.asyncio
async def test_running_open_task_is_not_re_read_or_written(tmp_path):
    client = _client(
        threads={"p": "idle"},
        states={"p": {"t": {"task_id": "t", "thread_id": "sub",
                            "run_id": "run", "status": "pending"}}},
        runs={("sub", "run"): "running"},
        timestamps={"p": ("s1", "u1")},
    )
    await _pass(client, tmp_path)
    # One poll per open task, not two.
    assert client.run_get_calls == [("sub", "run")]

    client.get_state_calls.clear()
    client.run_get_calls.clear()
    client.updates.clear()
    await _pass(client, tmp_path)

    assert client.get_state_calls == []
    assert client.updates == []
    assert client.created == []
    assert client.run_get_calls == [("sub", "run")]


@pytest.mark.asyncio
async def test_close_and_resume_once(tmp_path):
    client = _client()

    closed = await _pass(client, tmp_path)

    # Only p-idle closes: a busy parent is skipped (its next model call polls),
    # and p-old's write fails, so neither of its tasks is written.
    assert closed == 1
    # Closed with the run's terminal status — p-idle only.
    assert client.states["p-busy"]["t4"]["status"] == "pending"
    assert client.states["p-idle"]["t1"]["status"] == "success"
    # One resume on the idle parent, for the just-closed task.
    (run,) = client.created
    assert run["thread_id"] == "p-idle"
    assert run["assistant_id"] == "main-assistant"
    assert run["input"] == {"messages": [{
        "type": "human",
        "content": "[auto] Subagent task t1 finished with status 'success'. "
                   "Check its result and continue with the next step, or report "
                   "the failure.",
    }]}
    assert client.states["p-idle"]["t1"]["reconcile"]["events"] == {"r1": "resumed"}
    # Every write names its author: inference from `versions_seen` ties on real
    # threads and the call fails before anything is written (see the real
    # checkpointer test below).
    assert client.updates
    assert {as_node for _, _, as_node in client.updates} == {
        session_server._STATE_WRITER
    }


@pytest.mark.asyncio
async def test_resumed_task_is_not_resumed_again(tmp_path):
    client = _client()
    await _pass(client, tmp_path)

    await _pass(client, tmp_path)  # a second pass on the same state

    assert len(client.created) == 1


def _resumable(status: str = "pending", **extra) -> FakeClient:
    return _client(
        threads={"p": "idle", "q": "idle"},
        states={
            "p": {"t": {"task_id": "t", "thread_id": "sub", "run_id": "run",
                        "status": status}},
            "q": {},
        },
        runs={("sub", "run"): "success"},
        **extra,
    )


@pytest.mark.asyncio
async def test_cancelled_is_closed_but_not_resumed(tmp_path):
    client = _client(
        threads={"p": "idle"},
        states={"p": {"t": {"task_id": "t", "thread_id": "sub", "run_id": "run",
                            "status": "pending"}}},
        runs={("sub", "run"): "cancelled"},
    )

    await _pass(client, tmp_path)

    assert client.created == []
    assert client.states["p"]["t"]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_another_open_task_blocks_resume(tmp_path):
    client = _resumable()
    client.states["p"][
        "other"] = {"task_id": "other", "thread_id": "sub2", "run_id": "run2",
                    "status": "running"}
    client.run_status[("sub2", "run2")] = "running"

    await _pass(client, tmp_path)

    assert client.created == []


@pytest.mark.asyncio
async def test_cap(tmp_path):
    assert session_server.MAX_AUTO_RESUMES == 1000
    client = _resumable()
    # Twelve resumes already recorded on the thread, none of them this task's.
    client.states["p"] = {
        f"done-{i}": {
            "task_id": f"done-{i}", "thread_id": f"s{i}", "run_id": f"r{i}",
            "status": "success",
            "reconcile": {"events": {f"r{i}": "resumed"}},
        }
        for i in range(session_server.MAX_AUTO_RESUMES)
    } | client.states["p"]

    await _pass(client, tmp_path)

    assert client.created == []
    # The close itself is still recorded.
    assert client.states["p"]["t"]["status"] == "success"


@pytest.mark.asyncio
async def test_failed_resume_does_not_abort_the_pass(tmp_path):
    client = _client(fail_create=True)

    closed = await _pass(client, tmp_path)

    assert closed == 1
    assert client.created == []
    # Recorded as skipped, so a later pass does not retry it.
    assert client.states["p-idle"]["t1"]["reconcile"]["events"] == {"r1": "skipped"}
    await _pass(client, tmp_path)
    assert client.created == []


@pytest.mark.asyncio
async def test_suggest_threads_are_not_reconciled(tmp_path):
    """A suggestion thread's `async_tasks` is a forwarded copy of the parent's,
    and its graph has no tools node to name as the writer."""
    client = _client(
        threads={"s": "idle"},
        states={"s": {"t": {"task_id": "t", "thread_id": "sub", "run_id": "run",
                            "status": "pending"}}},
        runs={("sub", "run"): "success"},
        thread_metadata={"s": {"graph_id": "suggest_agent"}},
    )

    closed = await _pass(client, tmp_path)

    assert closed == 0
    assert client.updates == []
    assert client.created == []


# -- the write against a real checkpointer ------------------------------------


def _merge_tasks(left: dict | None, right: dict | None) -> dict:
    """`async_tasks`' reducer, as the middleware declares it."""
    merged = dict(left or {})
    for task_id, task_update in (right or {}).items():
        merged[task_id] = {**merged.get(task_id, {}), **task_update}
    return merged


class _State(TypedDict):
    messages: Annotated[list, add_messages]
    async_tasks: Annotated[dict, _merge_tasks]


_OPEN_WRITE = {"t1": {"task_id": "t1", "thread_id": "sub-1", "run_id": "r1",
                      "status": "running"}}


def _ambiguous_graph(saver):
    """Two writers of `async_tasks`, as the app has: the tools node and the
    auto-check middleware's before-model hook. Both run in one superstep, so
    the resulting checkpoint's `versions_seen` has their versions tied."""
    def tools(_state):
        return {"async_tasks": _OPEN_WRITE}

    def before_model(_state):
        return {"async_tasks": _OPEN_WRITE}

    builder = StateGraph(_State)
    builder.add_node("tools", tools)
    builder.add_node("AutoCheckAsyncTasksMiddleware.before_model", before_model)
    builder.add_edge(START, "tools")
    builder.add_edge(START, "AutoCheckAsyncTasksMiddleware.before_model")
    builder.add_edge("tools", END)
    builder.add_edge("AutoCheckAsyncTasksMiddleware.before_model", END)
    return builder.compile(checkpointer=saver)


class _CheckpointerClient:
    """The SDK shapes `_reconcile_once` reads, over a real graph and saver.

    `update_state` goes through `graph.aupdate_state`, so the test exercises
    LangGraph's own `as_node` inference — the layer that raised the 400.
    """

    def __init__(self, graph, thread_id):
        self.graph = graph
        self.thread_id = thread_id
        self.updates: list[str | None] = []
        self.created: list[dict] = []
        self.threads = self._Threads(self)
        self.runs = self._Runs(self)

    @staticmethod
    def _config(thread_id):
        return {"configurable": {"thread_id": thread_id}}

    class _Threads:
        def __init__(self, outer):
            self.outer = outer

        async def search(self, limit, offset, sort_by, sort_order, select=None):
            from datetime import datetime, timezone
            threads = [{
                "thread_id": self.outer.thread_id,
                "status": "idle",
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "state_updated_at": datetime.now(timezone.utc).isoformat(),
                "metadata": {},
            }]
            return threads[offset:offset + limit]

        async def get_state(self, thread_id):
            snap = await self.outer.graph.aget_state(
                self.outer._config(thread_id))
            return {"metadata": {"assistant_id": "main-assistant"},
                    "values": dict(snap.values)}

        async def update_state(self, thread_id, values, *, as_node=None,
                               checkpoint_id=None):
            self.outer.updates.append(as_node)
            await self.outer.graph.aupdate_state(
                self.outer._config(thread_id), values, as_node=as_node)

    class _Runs:
        def __init__(self, outer):
            self.outer = outer

        async def get(self, thread_id, run_id):
            return {"status": "success"}

        async def create(self, thread_id, assistant_id, input):
            self.outer.created.append(
                {"thread_id": thread_id, "assistant_id": assistant_id, "input": input}
            )
            return {"run_id": "auto-run"}


@pytest.mark.asyncio
async def test_reconcile_write_is_unambiguous_on_a_real_checkpointer(tmp_path):
    db = tmp_path / "checkpoints.db"
    async with AsyncSqliteSaver.from_conn_string(str(db)) as saver:
        graph = _ambiguous_graph(saver)
        cfg = {"configurable": {"thread_id": "p"}}
        await graph.ainvoke({}, cfg)  # both writers ran in one superstep

        # What the pass used to send — no `as_node`. LangGraph refuses to pick
        # a writer: this is the 400 the server logged on
        # POST /threads/{id}/state.
        with pytest.raises(InvalidUpdateError,
                           match="Ambiguous update, specify as_node"):
            await graph.aupdate_state(
                cfg, {"async_tasks": {"t1": {"status": "success"}}})

        client = _CheckpointerClient(graph, "p")
        closed = await session_server._reconcile_once(client, db)

        assert closed == 1
        assert [run["thread_id"] for run in client.created] == ["p"]
        # Both writes (the close, then its mark) name their author.
        assert client.updates == [session_server._STATE_WRITER] * 2
        # And the real checkpoint carries the close, not just the fake merge.
        snap = await graph.aget_state(cfg)
        task = snap.values["async_tasks"]["t1"]
        assert task["status"] == "success"
        assert task["reconcile"]["events"] == {"r1": "resumed"}


# -- the second trigger: an idle parent with unfinished todos -----------------

TODOS = "[auto] You still have unfinished todos. Continue with the next one."


def _todo_client(todos, messages=None) -> FakeClient:
    """One idle thread: no tasks, `todos`, and a finished exchange."""
    client = _client(threads={"p": "idle"}, states={"p": {}}, runs={})
    client.values["p"] = {
        "todos": todos,
        "messages": messages or [
            {"type": "human", "content": "analyse the data"},
            {"type": "ai", "content": "Done with the first step."},
        ],
    }
    return client


def _say(client, text: str, **extra) -> None:
    """The thread's next message, as the user (or the agent) would add it."""
    client.values["p"]["messages"].append({"content": text, "type": "ai", **extra})


@pytest.mark.asyncio
async def test_unfinished_todos_resume_idle_parent(tmp_path):
    client = _todo_client([
        {"content": "discover", "status": "completed"},
        {"content": "QC", "status": "in_progress"},
        {"content": "report"},  # no status: not completed
    ])
    count = len(client.values["p"]["messages"])

    await _pass(client, tmp_path)

    (run,) = client.created
    assert run["thread_id"] == "p"
    assert run["input"] == {"messages": [{"type": "human", "content": TODOS}]}
    # The progress mark is persisted in the filesystem sidecar, past a process.
    assert session_server._progress_read(
        str(tmp_path / "checkpoints.db"), "p") == count


@pytest.mark.asyncio
async def test_completed_todos_do_not_resume(tmp_path):
    client = _todo_client([
        {"content": "discover", "status": "completed"},
        {"content": "QC", "done": True},
    ])

    await _pass(client, tmp_path)

    assert client.created == []


@pytest.mark.asyncio
async def test_unanswered_question_does_not_resume(tmp_path):
    client = _todo_client(
        [{"content": "QC", "status": "pending"}],
        messages=[
            {"type": "human", "content": "analyse the data"},
            {"type": "ai", "content": "", "tool_calls": [{
                "id": "c1", "name": "ask_user_question", "args": {},
            }]},
        ],
    )

    await _pass(client, tmp_path)

    assert client.created == []


@pytest.mark.asyncio
async def test_progress_guard_stops_a_second_resume(tmp_path):
    client = _todo_client([{"content": "QC", "status": "pending"}])
    await _pass(client, tmp_path)
    assert len(client.created) == 1

    await _pass(client, tmp_path)  # nothing new was said since that resume

    assert len(client.created) == 1


@pytest.mark.asyncio
async def test_resume_again_after_the_thread_grew(tmp_path):
    client = _todo_client([{"content": "QC", "status": "pending"}])
    await _pass(client, tmp_path)

    _say(client, "QC is still running — I will wait.")
    await _pass(client, tmp_path)

    assert [run["input"] for run in client.created] == [
        {"messages": [{"type": "human", "content": TODOS}]},
        {"messages": [{"type": "human", "content": TODOS}]},
    ]


@pytest.mark.asyncio
async def test_original_task_close_resume_still_fires(tmp_path):
    # No `todos` key: the case the pass was built for is unchanged.
    client = _client(threads={"p-idle": "idle"})

    await _pass(client, tmp_path)

    (run,) = client.created
    assert "Subagent task t1 finished" in run["input"]["messages"][0]["content"]


# -- the "waiting for the user" scan -----------------------------------------


def test_waiting_on_user_ignores_answered_tool_calls():
    """A turn that ended after a tool result is finished, not waiting."""
    msgs = [
        {"type": "human", "content": "go"},
        {"type": "ai", "tool_calls": [{"name": "write_todos"}]},
        {"type": "tool", "content": "Updated todo list"},
        {"type": "ai", "content": "done"},
    ]
    assert session_server._waiting_on_user(msgs) is False


def test_waiting_on_user_detects_an_unanswered_question():
    msgs = [
        {"type": "human", "content": "go"},
        {"type": "ai", "tool_calls": [{"name": "ask_user_question"}]},
    ]
    assert session_server._waiting_on_user(msgs) is True


# -- the todos trigger never chains off its own resume -----------------------


def _todo_values(last_human: str) -> dict:
    return {
        "todos": [{"content": "x", "status": "pending"}],
        "messages": [
            {"type": "human", "content": last_human},
            {"type": "ai", "content": "working"},
        ],
    }


def test_no_todos_resume_after_an_auto_turn():
    """An [auto] turn that ends with new todos must not resume itself again."""
    reason = session_server._no_resume_reason(
        _todo_values("[auto] You still have unfinished todos. Continue with the next one."),
        "main-assistant", 0, True,
    )
    assert reason is not None and "auto-resume" in reason


def test_todos_resume_after_a_real_user_turn():
    reason = session_server._no_resume_reason(
        _todo_values("run the full pipeline"), "main-assistant", 0, True,
    )
    assert reason is None
