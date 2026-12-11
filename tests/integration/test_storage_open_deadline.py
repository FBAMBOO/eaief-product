"""Exercise physical SQLite open deadlines with a real worker and a real native handle."""

import asyncio
import re
import sqlite3
import threading
from contextlib import closing
from io import StringIO

import pytest
from aiosqlite import core
from sqlalchemy import URL, event

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage import sqlite as adapter
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import StorageError
from tests.stall_diagnostics import dump_tasks
from tests.storage.examples import context

pytestmark = [pytest.mark.integration, pytest.mark.ac("WP03-A6"), pytest.mark.case("sqlite-open")]

TIMEOUT_MESSAGE = "The SQLite connection open timed out."


@pytest.mark.parametrize("entry", ["raw", "store"])
@pytest.mark.parametrize(
    ("schedule", "timeout_ms"),
    [
        ("withheld-result", 150),
        ("withheld-result", 750),
        ("stop-before-connect", 150),
        ("delivery-in-window", 150),
        ("cancel-in-transit", 150),
        ("late-factory", 150),
        ("factory-during-cleanup", 150),
        ("closed-loop-in-transit", 150),
    ],
)
def test_physical_open_deadline(tmp_path, monkeypatch, schedule, timeout_ms, entry):
    exercise(tmp_path, monkeypatch, schedule, timeout_ms, entry)


def test_stopped_proxy_and_physical_task_share_a_reported_future(tmp_path, monkeypatch):
    exercise(tmp_path, monkeypatch, "stop-before-connect", 350, "raw", report=True)


def exercise(tmp_path, monkeypatch, schedule, timeout_ms, entry, *, report=False):
    path = tmp_path / "private-workshop.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    engine = database_engine(URL.create("sqlite", database=str(path)), timeout_ms=timeout_ms)
    store = SQLStore(engine, SystemClock(), timeout_ms=timeout_ms)
    loop = asyncio.new_event_loop()
    # The grace is separate from the two configured values checked above.
    grace = 0.25
    monkeypatch.setattr(adapter, "FAILED_OPEN_WAIT_SECONDS", grace)
    release_worker = threading.Event()
    entered = []
    created = []
    closed = []
    admitted = []
    guard_fired = []
    thread_errors = []
    held = []
    snapshots = []
    proxies = []
    stop_acknowledged = []
    withheld_stop = []
    timings = {}
    native_await = core.Connection.__await__
    post = asyncio.BaseEventLoop.call_soon_threadsafe
    native_hook = threading.excepthook
    event.listen(engine.sync_engine, "connect", lambda *_: admitted.append(True))

    class TrackedConnection(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            entered.append(threading.get_ident())
            if schedule in {"late-factory", "factory-during-cleanup"}:
                if schedule == "factory-during-cleanup":
                    post(loop, lambda: loop.call_at(final_window(), release_worker.set))
                assert release_worker.wait(5)
            super().__init__(*args, **kwargs)
            created.append((id(self), threading.get_ident()))

        def close(self):
            super().close()
            closed.append((id(self), threading.get_ident()))

    def observe_proxy(proxy):
        proxies.append(proxy)
        timings["physical_name"] = asyncio.current_task().get_name()
        if schedule == "stop-before-connect":
            stop = proxy.stop() if hasattr(proxy, "stop") else proxy._stop_running()

            def stopped(future):
                stop_acknowledged.append(future.result() is core._STOP_RUNNING_SENTINEL)
                if report:
                    # A posted stop can wake the loop before the native thread exits.
                    proxy._thread.join(1)
                    stream = StringIO()
                    dump_tasks("pending synthetic connect", stream)
                    snapshots.append(stream.getvalue())

            stop.add_done_callback(stopped)
        return native_await(proxy)

    def final_window():
        return timings["start"] + timeout_ms / 1000 + grace / 2

    def deliver():
        if held:
            receiver, callback, args, kwargs = held.pop()
            post(receiver, callback, *args, **kwargs)

    def cancel_and_deliver():
        caller.cancel()
        deliver()

    def intercept(receiver, callback, *args, **kwargs):
        if (
            schedule == "cancel-in-transit"
            and receiver is loop
            and args
            and args[-1] is core._STOP_RUNNING_SENTINEL
        ):
            # The real worker has finished its close. Also require the cleanup task
            # to settle if the driver's last acknowledgement is never delivered.
            withheld_stop.append(True)
            return None
        if receiver is loop and args and isinstance(args[-1], TrackedConnection):
            if schedule == "closed-loop-in-transit":
                timings["native"] = loop.time()
                assert release_worker.wait(5)
            elif schedule in {"withheld-result", "delivery-in-window", "cancel-in-transit"}:
                timings["native"] = loop.time()
                held.append((receiver, callback, args, kwargs))
                if schedule == "delivery-in-window":
                    post(loop, lambda: loop.call_at(final_window(), deliver))
                elif schedule == "cancel-in-transit":
                    post(loop, lambda: loop.call_at(final_window(), cancel_and_deliver))
                return None
        return post(receiver, callback, *args, **kwargs)

    def thread_error(details):
        if proxies and details.thread is proxies[0]._thread and loop.is_closed():
            thread_errors.append((details.exc_type, str(details.exc_value)))
            return
        native_hook(details)

    async def open_database():
        timings["start"] = loop.time()
        if entry == "raw":
            async with engine.connect() as db:
                return (await db.exec_driver_sql("SELECT 1")).scalar_one()
        unit = await store.begin(context(), write=False)
        try:
            return (await unit.scope.db.exec_driver_sql("SELECT 1")).scalar_one()
        finally:
            await unit.rollback()

    def rescue():
        guard_fired.append(True)
        release_worker.set()
        caller.cancel()
        deliver()

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "Connection", TrackedConnection)
        patch.setattr(core.Connection, "__await__", observe_proxy)
        patch.setattr(asyncio.BaseEventLoop, "call_soon_threadsafe", intercept)
        patch.setattr(threading, "excepthook", thread_error)
        caller = loop.create_task(open_database())
        # A red baseline must release its worker and fail within seconds.
        watchdog = loop.call_later(1.8, rescue)
        try:
            try:
                outcome = loop.run_until_complete(caller)
            except BaseException as error:
                outcome = error
            timings["returned"] = loop.time()
            pending_at_return = [task.get_coro().__qualname__ for task in asyncio.all_tasks(loop)]
            closes_at_return = len(closed)
            if schedule not in {"late-factory", "closed-loop-in-transit"}:
                deliver()
            loop.run_until_complete(engine.dispose())
        finally:
            watchdog.cancel()
            # A failing baseline may keep the in-transit consumer until delivery.
            if guard_fired:
                deliver()
            for task in asyncio.all_tasks(loop):
                task.cancel()
                loop.call_soon(task.cancel)
            loop.run_until_complete(asyncio.sleep(0))
            loop.run_until_complete(asyncio.sleep(0))
            loop.close()
            release_worker.set()
            for proxy in proxies:
                proxy._thread.join(3)

    elapsed = timings["returned"] - timings["start"]
    cause = getattr(outcome, "__cause__", None)
    raw = {
        "schedule": schedule,
        "entry": entry,
        "timeout_ms": timeout_ms,
        "delivered_type": type(outcome).__name__,
        "cause_type": type(cause).__name__,
        "elapsed": elapsed,
        "factory_entries": len(entered),
        "native_creations": created,
        "native_closes": closed,
        "pool_admissions": len(admitted),
        "pending_at_return": pending_at_return,
        "watchdog": bool(guard_fired),
    }
    print("SQLite open observation", raw)
    assert not guard_fired, raw
    assert len(proxies) == 1 and not proxies[0]._thread.is_alive(), raw
    assert not pending_at_return, raw
    assert created == closed, raw
    assert len(created) == int(schedule != "stop-before-connect"), raw
    assert len(admitted) == int(schedule == "delivery-in-window"), raw
    assert thread_errors in ([], [(RuntimeError, "Event loop is closed")]), raw
    if schedule in {
        "delivery-in-window",
        "cancel-in-transit",
        "withheld-result",
        "closed-loop-in-transit",
    }:
        assert timings["native"] < timings["start"] + timeout_ms / 1000, raw
    if schedule == "factory-during-cleanup":
        assert closes_at_return == 1, raw
    if schedule == "delivery-in-window":
        assert outcome == 1 and elapsed >= timeout_ms / 1000, raw
    elif schedule == "cancel-in-transit":
        assert type(outcome) is asyncio.CancelledError and withheld_stop == [True], raw
    else:
        if entry == "store":
            assert type(outcome) is StorageError, raw
            assert (
                outcome.problem_details()
                == StorageError("The database connection is unavailable.").problem_details()
            )
            outcome = cause
        assert type(outcome) is TimeoutError and outcome.args == (TIMEOUT_MESSAGE,), raw
        if schedule in {"withheld-result", "closed-loop-in-transit"}:
            assert elapsed >= timeout_ms / 1000 + grace - 0.005, raw
        else:
            assert elapsed >= timeout_ms / 1000 - 0.005, raw
    assert elapsed < timeout_ms / 1000 + grace + 0.40, raw
    if schedule in {"late-factory", "closed-loop-in-transit"}:
        assert closes_at_return == 0, raw
    if schedule == "stop-before-connect":
        assert stop_acknowledged == [True] and not entered, raw
    if report:
        (snapshot,) = snapshots
        match = re.search(
            r"aiosqlite connection: [^\n]*native_assigned=False [^\n]*connect_future=(0x[0-9a-f]+)",
            snapshot,
        )
        assert (
            match
            and "thread_started=True" in match[0]
            and "thread_alive=False" in match[0]
            and "work_queue=1" in match[0]
        ), snapshot
        assert re.search(
            rf"Pending asyncio task: {re.escape(timings['physical_name'])}\n"
            rf"  Waiter: \S+\.Future state=pending id={match[1]}\b",
            snapshot,
        )
        assert str(path) not in snapshot
