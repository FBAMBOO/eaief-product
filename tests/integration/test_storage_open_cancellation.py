"""Cancel a real SQLite open at each transfer between the native worker and its caller."""

import asyncio
import gc
import sqlite3
import threading
import warnings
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


@pytest.mark.parametrize(
    "schedule", ["healthy-after-deadline-live", "healthy-after-deadline-closed", "in-transit-live"]
)
def test_late_native_handle_is_closed_by_its_owner(tmp_path, monkeypatch, schedule):
    loop = asyncio.new_event_loop()
    database = tmp_path / "workshop.sqlite"
    engine = database_engine(URL.create("sqlite", database=str(database)))
    release, parked = threading.Event(), threading.Event()
    workers, created, closed, pooled, uncaught, watchdog = [], [], [], [], [], []
    cancel_at = []
    in_transit = schedule == "in-transit-live"
    close_first = schedule == "healthy-after-deadline-closed"
    budget = adapter.FAILED_OPEN_WAIT_SECONDS
    notify = asyncio.BaseEventLoop.call_soon_threadsafe
    original_hook = threading.excepthook
    event.listen(engine.sync_engine, "connect", lambda *_: pooled.append(True))

    def cancel():
        cancel_at.append(loop.time())
        caller.cancel()

    def hold_factory_or_notification():
        parked.set()
        notify(loop, cancel)
        if not release.wait(10):
            watchdog.append("worker timed out")
            raise TimeoutError("The worker's release barrier timed out.")

    class TrackedConnection(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            workers.append(threading.current_thread())
            if not in_transit:
                hold_factory_or_notification()
            super().__init__(*args, **kwargs)
            created.append((id(self), threading.get_ident()))

        def close(self):
            super().close()
            closed.append((id(self), threading.get_ident()))

    def notification(receiver, callback, *args, **kwargs):
        if in_transit and receiver is loop and args and isinstance(args[-1], TrackedConnection):
            # The adapter factory has returned. The driver still owns the undelivered result.
            hold_factory_or_notification()
        return notify(receiver, callback, *args, **kwargs)

    def thread_error(details):
        if details.thread in workers:
            uncaught.append((details.exc_type.__name__, str(details.exc_value), loop.is_closed()))
            if (
                close_first
                and loop.is_closed()
                and release.is_set()
                and details.exc_type is RuntimeError
                and details.exc_value.args == ("Event loop is closed",)
            ):
                return
        original_hook(details)

    def rescue():
        watchdog.append("caller timed out")
        release.set()
        caller.cancel()

    async def acquire():
        async with engine.connect():
            pytest.fail("A cancelled connection reached the application.")

    async def shut_down():
        # A regressed implementation can leave tasks here. Snapshot them before teardown.
        pending = asyncio.all_tasks() - {asyncio.current_task()}
        for task in pending:
            task.cancel()
            # 0.22.0 may enter a second await for the worker's stop acknowledgement.
            loop.call_soon(task.cancel)
        if pending:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), 3)
        await engine.dispose()
        await loop.shutdown_asyncgens()
        await loop.shutdown_default_executor()

    with warnings.catch_warnings(record=True) as notices, monkeypatch.context() as patch:
        warnings.simplefilter("always", ResourceWarning)
        patch.setattr(sqlite3, "Connection", TrackedConnection)
        patch.setattr(asyncio.BaseEventLoop, "call_soon_threadsafe", notification)
        patch.setattr(threading, "excepthook", thread_error)
        caller = loop.create_task(acquire())
        guard = loop.call_later(budget + 3, rescue)
        started = loop.time()
        try:
            with pytest.raises(asyncio.CancelledError):
                loop.run_until_complete(caller)
            ended = loop.time()
            pending_at_return = sorted(t.get_coro().__qualname__ for t in asyncio.all_tasks(loop))
            created_at_return = len(created)
            parked_at_return = parked.is_set() and not release.is_set()
            if not close_first:
                release.set()
                loop.run_until_complete(asyncio.to_thread(workers[0].join, 5))
            loop.run_until_complete(shut_down())
        finally:
            guard.cancel()
            loop.close()
            release.set()
            for worker in workers:
                worker.join(5)
        caller = None
        gc.collect()
        resource_warnings = [
            str(w.message) for w in notices if issubclass(w.category, ResourceWarning)
        ]

    raw = (pending_at_return, len(created), len(closed), resource_warnings, uncaught, len(pooled))
    assert parked_at_return and len(cancel_at) == 1 and not watchdog, raw
    assert ended - started >= budget - get_clock_info("monotonic").resolution
    assert ended - cancel_at[0] <= budget + SCHEDULING_TOLERANCE_SECONDS
    assert len(workers) == 1 and not workers[0].is_alive()
    assert created_at_return == int(in_transit)
    if not in_transit:
        assert not pending_at_return, raw
    assert len(created) == 1 and created == closed and closed[0][1] == workers[0].ident, raw
    assert not pooled and not resource_warnings, raw
    assert uncaught == [] or (
        close_first and uncaught == [("RuntimeError", "Event loop is closed", True)]
    ), raw


@pytest.mark.anyio
async def test_ordinary_open_reuses_one_pooled_connection(tmp_path):
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "healthy.sqlite")))
    connections = []
    event.listen(engine.sync_engine, "connect", lambda db, _: connections.append(db))
    try:
        for _ in range(2):
            async with engine.connect() as connection:
                assert (await connection.exec_driver_sql("SELECT 1")).scalar_one() == 1
        assert len(connections) == 1
    finally:
        await engine.dispose()
