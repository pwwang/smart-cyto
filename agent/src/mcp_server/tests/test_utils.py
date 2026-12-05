"""Tests for call_rfunction — the Python↔R SQLite bridge."""

import asyncio
import gc

import aiosqlite

import pytest

from src.mcp_server import utils
from src.mcp_server.utils import call_rfunction, workdir

# Short idle timeout so test daemons exit quickly after tests finish.
_DAEMON_STOP_AFTER = 5


@pytest.mark.asyncio
async def test_launched_daemon_is_held_strongly(monkeypatch):
    """GC must not collect the Process handle — its transport's __del__ kills
    the daemon (observed as "R daemon died unexpectedly" after a spawn)."""

    class _Proc:
        returncode = None

    class _Exited(_Proc):
        returncode = 0

    live = _Proc()
    utils._DAEMON_PROCS.add(_Exited())

    async def _fake(*args, **kwargs):
        return live

    monkeypatch.setattr(utils.asyncio, "create_subprocess_exec", _fake)

    got = await utils._launch_daemon("/tmp/x.db")
    assert got is live
    del got
    gc.collect()

    assert live in utils._DAEMON_PROCS
    # The exited handle was pruned on launch.
    assert all(p.returncode is None for p in utils._DAEMON_PROCS)
    utils._DAEMON_PROCS.discard(live)


@pytest.mark.asyncio
async def test_setup_executes(session_id, test_tag):
    """A .setup call should complete without error and return None."""
    result = await call_rfunction(
        rfunction=".setup",
        args={"code": "test_var <- 42"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )
    assert result is None


@pytest.mark.asyncio
async def test_setup_then_call_function(session_id, test_tag):
    """Setup can define a function, then a second call invokes it."""
    # Define a test function in R's global environment.
    await call_rfunction(
        rfunction=".setup",
        args={"code": "test_add <- function(a, b) a + b"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    # Call the function with args.
    result = await call_rfunction(
        rfunction="test_add",
        args={"a": 3, "b": 4},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    assert result == 7


@pytest.mark.asyncio
async def test_unknown_function_raises(session_id, test_tag):
    """Calling a function not in the registry raises RuntimeError."""
    with pytest.raises(RuntimeError, match="Unknown function"):
        await call_rfunction(
            rfunction="nonexistent_func",
            args={},
            tag=test_tag,
            session_id=session_id,
            _stop_after=_DAEMON_STOP_AFTER,
        )


@pytest.mark.asyncio
async def test_daemon_reuse(session_id, test_tag):
    """Sequential calls with the same tag reuse the same daemon process."""
    # First call launches the daemon.
    await call_rfunction(
        rfunction=".setup",
        args={"code": "x <- 1"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    # Read the PID from the daemon_state table.
    wdir = await workdir(session_id)
    db_path = str(wdir / f"{test_tag}.db")
    conn = await aiosqlite.connect(db_path)
    cursor = await conn.execute(
        "SELECT value FROM daemon_state WHERE key = 'pid'"
    )
    pid1 = (await cursor.fetchone())[0]
    await conn.close()

    # Second call should reuse the same daemon.
    await call_rfunction(
        rfunction=".setup",
        args={"code": "x <- 2"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    conn = await aiosqlite.connect(db_path)
    cursor = await conn.execute(
        "SELECT value FROM daemon_state WHERE key = 'pid'"
    )
    pid2 = (await cursor.fetchone())[0]
    await conn.close()

    assert pid1 == pid2, f"Daemon PID changed: {pid1} -> {pid2}"


@pytest.mark.asyncio
async def test_concurrent_calls(session_id, test_tag):
    """Two concurrent calls with the same tag both complete without error."""
    # Define a slow-ish function so calls overlap in time.
    await call_rfunction(
        rfunction=".setup",
        args={"code": "square <- function(x) { Sys.sleep(1); x * x }"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    async def call_square(x: int) -> int:
        return await call_rfunction(
            rfunction="square",
            args={"x": x},
            tag=test_tag,
            session_id=session_id,
            _stop_after=_DAEMON_STOP_AFTER,
        )

    # Fire both concurrently.
    results = await asyncio.gather(
        call_square(5),
        call_square(7),
    )

    assert results == [25, 49]


@pytest.mark.asyncio
async def test_force_setup(session_id, test_tag):
    """force_setup=True re-runs setup code even when the daemon is alive."""
    # Initial setup: define my_val and a getter function.
    await call_rfunction(
        rfunction=".setup",
        args={"code": "my_val <- 10; get_my_val <- function() my_val"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    # Verify initial value via getter.
    result = await call_rfunction(
        rfunction="get_my_val",
        args={},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )
    assert result == 10

    # Force re-setup with a different value.
    await call_rfunction(
        rfunction=".setup",
        args={"code": "my_val <- 20"},
        tag=test_tag,
        session_id=session_id,
        force_setup=True,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    # Verify the value was overwritten (getter still reads from my_val).
    result = await call_rfunction(
        rfunction="get_my_val",
        args={},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )
    assert result == 20


@pytest.mark.asyncio
async def test_timeout(session_id, test_tag):
    """A call that takes too long raises TimeoutError."""
    # Define a function that sleeps for longer than our timeout.
    await call_rfunction(
        rfunction=".setup",
        args={"code": "slow_func <- function() Sys.sleep(60)"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    with pytest.raises(TimeoutError, match="timed out"):
        await call_rfunction(
            rfunction="slow_func",
            args={},
            tag=test_tag,
            session_id=session_id,
            _timeout=2,
            _stop_after=_DAEMON_STOP_AFTER,
        )


@pytest.mark.asyncio
async def test_timed_out_call_is_cancelled_and_never_executed(session_id, test_tag):
    """A call that times out while still queued is cancelled, not run later.

    Regression (G3): the row used to stay 'pending', so the daemon executed
    the call minutes after Python had already reported a timeout to the LLM.
    Deterministic — call A blocks the single-claim daemon for longer than
    call B's timeout, so B is guaranteed to still be pending at its deadline.
    """
    await call_rfunction(
        rfunction=".setup",
        args={"code": "blocker <- function() Sys.sleep(30)\n"
                      "record <- function() { assign('ran_at', Sys.time(), .GlobalEnv); 1 }"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    async def blocker():
        return await call_rfunction(
            rfunction="blocker",
            args={},
            tag=test_tag,
            session_id=session_id,
            _timeout=60,
            _stop_after=_DAEMON_STOP_AFTER,
        )

    blocker_task = asyncio.create_task(blocker())
    # Give the daemon time to claim the blocker before queueing B behind it.
    await asyncio.sleep(2)

    with pytest.raises(TimeoutError) as excinfo:
        await call_rfunction(
            rfunction="record",
            args={},
            tag=test_tag,
            session_id=session_id,
            _timeout=3,
            _stop_after=_DAEMON_STOP_AFTER,
        )
    msg = str(excinfo.value)
    assert "cancelled while still queued" in msg
    assert "will not run" in msg
    # The timeout names the call holding the R session (G2's messaging).
    assert "blocker" in msg and "running since" in msg

    # The blocker completes; the daemon then moves on. The cancelled call
    # must never appear in the queue as work to do.
    await blocker_task
    await asyncio.sleep(1)

    wdir = await workdir(session_id)
    conn = await aiosqlite.connect(str(wdir / f"{test_tag}.db"))
    cursor = await conn.execute(
        "SELECT status FROM calls WHERE function = 'record'"
    )
    statuses = [r[0] for r in await cursor.fetchall()]
    await conn.close()

    assert statuses == ["cancelled"], f"unexpected statuses: {statuses}"
    # And it was never executed: the daemon skipped the cancelled row. A
    # fresh call proves the daemon is still alive, so the absence of a
    # result is a skip and not a dead daemon.
    result = await call_rfunction(
        rfunction="record",
        args={},
        tag=test_tag,
        session_id=session_id,
        _timeout=30,
        _stop_after=_DAEMON_STOP_AFTER,
    )
    assert result == 1
    conn = await aiosqlite.connect(str(wdir / f"{test_tag}.db"))
    cursor = await conn.execute(
        "SELECT status FROM calls WHERE function = 'record' ORDER BY id"
    )
    assert [r[0] for r in await cursor.fetchall()] == ["cancelled", "done"]
    await conn.close()


@pytest.mark.asyncio
async def test_long_call_not_mistaken_for_dead_daemon(session_id, test_tag):
    """A call longer than the heartbeat-stale window completes normally.

    Regression: the daemon only heartbeats between calls, so a 35s call
    freezes the heartbeat past the old 30s stale threshold. Python used to
    declare the daemon dead, relaunch a second one on the same DB, and the
    two daemons would split the queue. Liveness is now PID-based.
    """
    await call_rfunction(
        rfunction=".setup",
        args={"code": "slow_35 <- function() { Sys.sleep(35); 99 }"},
        tag=test_tag,
        session_id=session_id,
        _stop_after=_DAEMON_STOP_AFTER,
    )

    result = await call_rfunction(
        rfunction="slow_35",
        args={},
        tag=test_tag,
        session_id=session_id,
        _timeout=90,
        _stop_after=_DAEMON_STOP_AFTER,
    )
    assert result == 99
