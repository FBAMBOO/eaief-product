"""Cancel a real SQLite open at each transfer between the native worker and its caller."""

import asyncio
import sqlite3
import threading
from time import get_clock_info

import pytest
from aiosqlite import core
from sqlalchemy import event
from sqlalchemy.engine import URL

from eaief.adapters.storage import sqlite as adapter
from eaief.adapters.storage.connection import database_engine

pytestmark = [
    pytest.mark.integration,
    pytest.mark.ac("WP03-A6"),
    pytest.mark.case("cancelled-open"),
]

# Allow half a second for dispatch on hosted runners after the one-second cleanup deadline.
SCHEDULING_TOLERANCE_SECONDS = 0.5


@pytest.mark.parametrize(
    "stage",
    [
        "before-factory",
        "native-failure",
        "native-failure-at-deadline",
        "driver-notification",
        "join",
        "after-worker-exit",
        "healthy-part-way",
    ],
)
def test_cancelled_open_drains_worker_and_propagates_cancellation(tmp_path, monkeypatch, stage):
    loop = asyncio.new_event_loop()
    acknowledged, release = threading.Event(), threading.Event()
    parked = threading.Event()
    workers, joins, late, uncaught, handles, closed = [], [], [], [], [], []
    pending_at_cancel = []
    watchdog = []
    native_worker = core._connection_worker_thread
    notify = asyncio.BaseEventLoop.call_soon_threadsafe
    join = threading.Thread.join
    hook = threading.excepthook
    floor_driver = not hasattr(core.Connection, "stop")
    healthy = stage == "healthy-part-way"
    past_deadline = stage == "native-failure-at-deadline"
    parent = tmp_path if healthy else tmp_path / "absent"
    engine = database_engine(URL.create("sqlite", database=str(parent / "private.sqlite")))
    pooled = []
    event.listen(engine.sync_engine, "connect", lambda *_: pooled.append(True))
    budget = adapter.FAILED_OPEN_WAIT_SECONDS
    cancel_at = []

    def cancel():
        pending_at_cancel.append(not caller.done())
        cancel_at.append(loop.time())
        caller.cancel()
        acknowledged.set()

    def request_cancel():
        notify(loop, cancel)
        assert acknowledged.wait(10)

    class ObservedConnection(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            handles.append(self)
            if healthy:
                request_cancel()

        def close(self):
            closed.append(self)
            super().close()

    def run_worker(*args):
        workers.append(threading.current_thread())
        if stage == "before-factory":
            request_cancel()
        native_worker(*args)

    def notification(receiver, callback, *args, **kwargs):
        if receiver is loop and args and threading.current_thread() in workers:
            if stage in {"native-failure", "native-failure-at-deadline"} and isinstance(
                args[-1], sqlite3.OperationalError
            ):

                def cancel_then_deliver():
                    cancel()
                    callback(*args)

                return notify(receiver, cancel_then_deliver)
            if args[-1] is core._STOP_RUNNING_SENTINEL:
                if stage == "driver-notification":
                    request_cancel()
                # 0.22.0 waits on this future in both failed open and healthy close.
                # Post the awaited result before holding the worker at exit when necessary.
                posted = floor_driver and stage in {"join", "after-worker-exit"}
                if posted:
                    notify(receiver, callback, *args, **kwargs)
                if not healthy:
                    parked.set()
                    assert release.wait(10)
                late.append(receiver.is_closed())
                if posted:
                    return
        return notify(receiver, callback, *args, **kwargs)

    def join_worker(thread, *args, **kwargs):
        if thread not in workers:
            return join(thread, *args, **kwargs)
        joins.append(args[0] if args else kwargs.get("timeout"))
        if stage == "join":
            request_cancel()
        if stage == "driver-notification":
            assert acknowledged.wait(10)
        # In this schedule the real driver callback stays parked until the caller's
        # bounded wait has returned and its one-shot loop has actually closed.
        if not past_deadline:
            release.set()
        result = join(thread, *args, **kwargs)
        if stage == "after-worker-exit":
            assert not thread.is_alive()
            request_cancel()
        return result

    def crashed(details):
        if details.thread in workers:
            uncaught.append(str(details.exc_value))
            if (
                past_deadline
                and loop.is_closed()
                and release.is_set()
                and details.exc_type is RuntimeError
                and details.exc_value.args == ("Event loop is closed",)
            ):
                return
        hook(details)

    def rescue():
        watchdog.append("deadline exceeded")
        release.set()
        caller.cancel()

    async def acquire():
        connection = await engine.connect()
        await connection.close()

    with monkeypatch.context() as schedule:
        schedule.setattr(sqlite3, "Connection", ObservedConnection)
        schedule.setattr(core, "_connection_worker_thread", run_worker)
        schedule.setattr(asyncio.BaseEventLoop, "call_soon_threadsafe", notification)
        schedule.setattr(threading, "excepthook", crashed)
        schedule.setattr(threading.Thread, "join", join_worker)
        caller = loop.create_task(acquire())
        guard = loop.call_later(budget + 2, rescue)
        started = loop.time()
        try:
            try:
                loop.run_until_complete(caller)
                outcome = "returned connection"
            except BaseException as error:
                outcome = type(error).__name__
            ended = loop.time()
            parked_at_return = parked.is_set() and not release.is_set()
            loop.run_until_complete(engine.dispose())
        finally:
            guard.cancel()
            loop.close()
            release.set()
            for worker in workers:
                join(worker, 10)
    orphaned = [handle for handle in handles if handle not in closed]
    for handle in orphaned:  # Baseline safety for a handle stranded by cancellation.
        handle.close()
    observed = (outcome, late, uncaught, len(orphaned), watchdog)
    assert outcome == "CancelledError" and not (orphaned or watchdog or pooled), observed
    assert pending_at_cancel == [True]
    assert ended - cancel_at[0] <= budget + SCHEDULING_TOLERANCE_SECONDS
    if past_deadline:
        assert ended - started >= budget - get_clock_info("monotonic").resolution
        assert parked_at_return and release.is_set() and not parent.exists()
        assert late == [True] and uncaught in ([], ["Event loop is closed"]), observed
    else:
        assert (late, uncaught) == ([False], []), observed
    assert len(workers) == 1 and not workers[0].is_alive()
    assert joins and all(timeout is not None and 0 <= timeout <= budget + 1e-6 for timeout in joins)
    assert len(handles) == int(healthy)
