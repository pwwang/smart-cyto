"""Tests for the server-side async-task reconciliation (session_server.py).

No R, no server: a fake LangGraph client over the shapes the pass reads, and
an empty history db (the writes table is absent, so nothing is "late"). The
pass must close a finished task on an idle parent and resume it exactly once;
it must not resume a busy parent, one with another open task, a cancelled
task, one already resumed, or past the per-thread cap. One unwritable thread
(e.g. a task naming a retired graph) fails without aborting the rest.
"""

from typing import Any, Callable, Literal

import pytest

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
        (DONE_TASK, _closed(), "idle", [], 12, "cap"),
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
    ):
        self.thread_status = threads
        self.states = {t: {k: dict(v) for k, v in s.items()} for t, s in states.items()}
        self.run_status = runs
        self.fail_threads = fail_threads or set()
        self.fail_create = fail_create
        self.created: list[dict] = []
        self.updates: list[tuple[str, dict]] = []
        self.threads = self._Threads(self)
        self.runs = self._Runs(self)

    class _Threads:
        def __init__(self, outer):
            self.outer = outer

        async def search(self, limit, offset, sort_by, sort_order):
            ids = list(self.outer.thread_status)
            return [
                {"thread_id": t, "status": self.outer.thread_status[t],
                 "metadata": {}}
                for t in ids[offset:offset + limit]
            ]

        async def get_state(self, thread_id):
            # A checkpoint the parent's own run wrote: it still carries the
            # assistant id, though the graph's state does not.
            return {
                "metadata": {"assistant_id": "main-assistant"},
                "values": {"async_tasks": self.outer.states.get(thread_id, {})},
            }

        async def update_state(self, thread_id, values, checkpoint_id=None):
            self.outer.updates.append((thread_id, values))
            tasks = self.outer.states.setdefault(thread_id, {})
            for task_id, update in (values.get("async_tasks") or {}).items():
                if str(update.get("thread_id", "")).startswith("old-"):
                    raise _NotFoundError("Graph 'retired_agent' not found")
                tasks[task_id] = {**tasks.get(task_id, {}), **update}

    class _Runs:
        def __init__(self, outer):
            self.outer = outer

        async def get(self, thread_id, run_id):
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
    return await session_server._reconcile_once(client, tmp_path / "none.db")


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
