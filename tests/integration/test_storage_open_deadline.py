"""Exercise physical SQLite open deadlines with a real worker and a real native handle."""

import asyncio
import re
import sqlite3
import threading
import time
from contextlib import closing
from io import StringIO

import pytest
from aiosqlite import core
from sqlalchemy import URL, event

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage import sqlite as adapter
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import ConfigurationError, StorageError
from tests.stall_diagnostics import dump_tasks
from tests.storage.examples import context

pytestmark = [pytest.mark.integration, pytest.mark.ac("WP03-A6"), pytest.mark.case("sqlite-open")]

TIMEOUT_MESSAGE = "The SQLite connection open timed out."


class ScheduleClock:
    """Run at wall speed up to a scripted boundary, then wait for the external event.

    Only the loop thread replaces the segment. The real worker reads the same
    clock as the deadline timers, including during factory return and cleanup.
    """

    def __init__(self):
        now = time.monotonic()
        self.segment = (now, now, now)

    def time(self):
        logical, wall, limit = self.segment
        return min(limit, logical + (time.monotonic() - wall))

    def run(self, limit=float("inf"), *, advance=0.0):
        self.segment = (self.time() + advance, time.monotonic(), limit)


@pytest.mark.parametrize("entry", ["raw", "store"])
@pytest.mark.parametrize(
    ("schedule", "timeout_ms"),
    [
        ("withheld-result", 150),
        ("withheld-result", 750),
        ("stop-before-connect", 150),
        ("stop-after-factory", 150),
        ("late-ready", 150),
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
    clock = ScheduleClock()
    monkeypatch.setattr(loop, "time", clock.time)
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
    timings = dict.fromkeys(
        (
            "start",
            "native",
            "deadline",
            "hard_stop",
            "stop_ack",
            "delivered",
            "returned",
            "ended_before_delivery",
            "resumed",
            "physical_name",
        )
    )
    wall_times = {}
    reached = []

    def mark(point):
        timings[point] = loop.time()
        wall_times[point] = time.monotonic()
        reached.append(point)

    def on_admission(*_):
        admitted.append(True)
        if schedule == "delivery-in-window":
            clock.run()

    native_await = core.Connection.__await__
    post = asyncio.BaseEventLoop.call_soon_threadsafe
    native_hook = threading.excepthook
    event.listen(engine.sync_engine, "connect", on_admission)

    class TrackedConnection(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            entered.append(threading.get_ident())
            if schedule in {"late-factory", "factory-during-cleanup"}:

                def factory_entered():
                    mark("factory_waiting")
                    if schedule == "factory-during-cleanup":
                        clock.run(final_window())
                        loop.call_at(final_window(), release_factory)
                    else:
                        clock.run()

                post(loop, factory_entered)
                release_worker.wait()
            super().__init__(*args, **kwargs)
            created.append((id(self), threading.get_ident()))

        def close(self):
            super().close()
            closed.append((id(self), threading.get_ident()))
            if schedule == "factory-during-cleanup" and not loop.is_closed():
                post(loop, clock.run)

    def release_factory():
        mark("release_in_cleanup")
        release_worker.set()

    def observe_proxy(proxy):
        proxies.append(proxy)
        timings["physical_name"] = asyncio.current_task().get_name()
        if schedule == "stop-before-connect":
            stop = proxy.stop() if hasattr(proxy, "stop") else proxy._stop_running()

            def stopped(future):
                mark("stop_ack")
                stop_acknowledged.append(future.result() is core._STOP_RUNNING_SENTINEL)
                if report:
                    # A posted stop can wake the loop before the native thread exits.
                    proxy._thread.join(5)
                    stream = StringIO()
                    dump_tasks("pending synthetic connect", stream)
                    snapshots.append(stream.getvalue())
                    mark("snapshot")
                clock.run()

            stop.add_done_callback(stopped)
        return native_await(proxy)

    def final_window():
        return timings["start"] + timeout_ms / 1000 + grace / 2

    def deliver():
        if held:
            receiver, callback, args, kwargs = held.pop()
            post(receiver, callback, *args, **kwargs)

    def deliver_scripted():
        if held:
            mark("delivered")
            deliver()

    def cancel_and_deliver():
        caller.cancel()
        deliver_scripted()

    def stop_after_factory():
        (proxy,) = proxies
        stop = proxy.stop() if hasattr(proxy, "stop") else proxy._stop_running()

        def deliver_after_exit(future):
            mark("stop_ack")
            stop_acknowledged.append(future.result() is core._STOP_RUNNING_SENTINEL)
            proxy._thread.join(5)
            timings["ended_before_delivery"] = not proxy._thread.is_alive()
            clock.run()
            deliver_scripted()

        stop.add_done_callback(deliver_after_exit)

    def deliver_then_hold_loop():
        deliver_scripted()
        # The real callback is queued but cannot execute until this one returns.
        # Resume the loop past the hard stop before it can stamp physical readiness.
        clock.run(advance=grace * 0.75)
        mark("resumed")

    def native_ready():
        if schedule == "stop-after-factory":
            stop_after_factory()
        elif schedule in {"delivery-in-window", "cancel-in-transit", "late-ready"}:
            callback = {
                "delivery-in-window": deliver_scripted,
                "cancel-in-transit": cancel_and_deliver,
                "late-ready": deliver_then_hold_loop,
            }[schedule]
            clock.run(final_window())
            loop.call_at(final_window(), callback)
        else:
            clock.run()

    def intercept(receiver, callback, *args, **kwargs):
        if (
            schedule == "cancel-in-transit"
            and receiver is loop
            and args
            and args[-1] is core._STOP_RUNNING_SENTINEL
        ):
            # The real worker has finished its close. Also require the cleanup task
            # to settle if the driver's last acknowledgement is never delivered.
            mark("stop_withheld")
            if not loop.is_closed():
                post(loop, clock.run)
            withheld_stop.append(True)
            return None
        if receiver is loop and args and isinstance(args[-1], TrackedConnection):
            mark("native")
            if schedule == "closed-loop-in-transit":
                post(loop, native_ready)
                release_worker.wait()
            else:
                held.append((receiver, callback, args, kwargs))
                post(loop, native_ready)
                return None
        return post(receiver, callback, *args, **kwargs)

    def thread_error(details):
        if proxies and details.thread is proxies[0]._thread and loop.is_closed():
            thread_errors.append((details.exc_type, str(details.exc_value)))
            return
        native_hook(details)

    async def open_database():
        mark("start")
        timings["deadline"] = timings["start"] + timeout_ms / 1000
        timings["hard_stop"] = timings["deadline"] + grace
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
        clock.run()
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
        # This watchdog also covers a missing initial event while loop time is frozen.
        wall_watchdog = threading.Timer(8, lambda: post(loop, rescue))
        wall_watchdog.start()
        try:
            try:
                outcome = loop.run_until_complete(caller)
            except BaseException as error:
                outcome = error
            mark("returned")
            # The caller deadline ends here. Disposing an admitted connection
            # can independently wait for a delayed driver stop acknowledgement.
            watchdog.cancel()
            at_return = tuple(reached)
            pending_at_return = [task.get_coro().__qualname__ for task in asyncio.all_tasks(loop)]
            closes_at_return = len(closed)
            assigned_at_return = bool(proxies and proxies[0]._connection is not None)
            if schedule not in {"late-factory", "closed-loop-in-transit"}:
                deliver()
            loop.run_until_complete(engine.dispose())
        finally:
            wall_watchdog.cancel()
            wall_watchdog.join()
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
        "delivered_detail": str(outcome),
        "cause_detail": str(cause) if cause is not None else None,
        "elapsed": elapsed,
        "factory_entries": len(entered),
        "native_creations": created,
        "native_closes": closed,
        "pool_admissions": len(admitted),
        "pending_at_return": pending_at_return,
        "watchdog": bool(guard_fired),
        "driver_assigned_at_return": assigned_at_return,
        "closed_at_return": closes_at_return,
    }
    raw.update(
        timings=timings,
        wall_monotonic=wall_times,
        reached_at_return=at_return,
        stop_acknowledged=stop_acknowledged,
        thread_errors=thread_errors,
        workers_alive=[p._thread.is_alive() for p in proxies],
    )
    required = {
        "withheld-result": ("native",),
        "closed-loop-in-transit": ("native",),
        "delivery-in-window": ("native", "delivered"),
        "cancel-in-transit": ("native", "delivered"),
        "late-ready": ("native", "delivered", "resumed"),
        "stop-after-factory": ("native", "stop_ack", "delivered"),
        "stop-before-connect": ("stop_ack",),
        "factory-during-cleanup": ("factory_waiting", "release_in_cleanup"),
        "late-factory": ("factory_waiting",),
    }[schedule]
    print("SQLite open observation", raw)
    for point in required:
        assert point in at_return, f"Unreached {schedule} point {point} at caller return: {raw}"
    if report:
        assert "snapshot" in at_return, f"Unreached stopped-worker snapshot: {raw}"
    if schedule == "cancel-in-transit":
        assert "stop_withheld" in reached, f"Unreached stop acknowledgement interception: {raw}"
    if schedule == "stop-after-factory":
        assert timings["ended_before_delivery"], f"Unreached worker exit before delivery: {raw}"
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
        "stop-after-factory",
        "late-ready",
    }:
        assert timings["native"] < timings["start"] + timeout_ms / 1000, raw
    if schedule == "factory-during-cleanup":
        assert closes_at_return == 1, raw
    if schedule == "delivery-in-window":
        assert timings["deadline"] < timings["delivered"] < timings["hard_stop"], raw
        assert outcome == 1 and elapsed >= timeout_ms / 1000, raw
        # Include real SQL execution after delivery even if the loop clock was capped.
        after_delivery = wall_times["returned"] - wall_times["delivered"]
        assert timings["delivered"] - timings["start"] + after_delivery < (
            timeout_ms / 1000 + grace + 0.40
        ), raw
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
        elif schedule != "stop-after-factory":
            assert elapsed >= timeout_ms / 1000 - 0.005, raw
    assert elapsed < timeout_ms / 1000 + grace + 0.40, raw
    if schedule in {"late-factory", "closed-loop-in-transit"}:
        assert closes_at_return == 0, raw
    if schedule == "stop-before-connect":
        assert stop_acknowledged == [True] and not entered, raw
    if schedule == "stop-after-factory":
        assert stop_acknowledged == [True] and timings["ended_before_delivery"], raw
        assert closes_at_return == 1, raw
    if schedule in {"stop-after-factory", "late-ready", "cancel-in-transit"}:
        assert not assigned_at_return, raw
    if schedule == "late-ready":
        deadline = timings["start"] + timeout_ms / 1000
        assert deadline < timings["delivered"] < deadline + grace < timings["resumed"], raw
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


@pytest.mark.parametrize("entry", ["raw", "store"])
@pytest.mark.parametrize(
    "layout",
    [
        "missing-thread",
        "read-only-run",
        "missing-stop",
        "async-stop",
        "read-only-native",
        "missing-queue",
    ],
)
def test_unsupported_driver_layout_fails_before_open(tmp_path, monkeypatch, entry, layout):
    path = tmp_path / "private-layout.sqlite"
    engine = database_engine(URL.create("sqlite", database=str(path)))
    attempts, admissions = [], []
    event.listen(engine.sync_engine, "connect", lambda *_: admissions.append(True))

    class ReadOnlyRun(threading.Thread):
        @property
        def run(self):
            return super().run

    class Proxy:
        _connection = None

        def __await__(self):
            attempts.append("await")
            raise AssertionError("unsupported proxy was awaited")

        def stop(self):
            attempts.append("stop")

        async def _execute(self, function):
            attempts.append("execute")

    class ReadOnlyNative(Proxy):
        @property
        def _connection(self):
            return None

    proxy = ReadOnlyNative() if layout == "read-only-native" else Proxy()
    if layout != "missing-thread":
        proxy._thread = ReadOnlyRun() if layout == "read-only-run" else threading.Thread()
    if layout == "missing-stop":
        proxy.stop = None
    if layout == "async-stop":

        async def async_stop():
            attempts.append("async stop")

        proxy.stop = async_stop
    if layout == "missing-queue":
        proxy._execute = None
    monkeypatch.setattr(adapter.aiosqlite, "connect", lambda *args, **kwargs: proxy)

    async def check():
        outcome = None
        try:
            if entry == "raw":
                async with engine.connect():
                    pass
            else:
                unit = await SQLStore(engine, SystemClock()).begin(context(), write=False)
                await unit.rollback()
        except Exception as error:
            outcome = error
        finally:
            await engine.dispose()
        pending = [
            t.get_coro().__qualname__
            for t in asyncio.all_tasks()
            if t is not asyncio.current_task()
        ]
        thread = getattr(proxy, "_thread", None)
        raw = dict(
            layout=layout,
            entry=entry,
            delivered_type=type(outcome).__name__,
            delivered_detail=str(outcome),
            attempts=attempts,
            admissions=len(admissions),
            started=thread is not None and thread.ident is not None,
            file_created=path.exists(),
            pending=pending,
        )
        print("SQLite layout observation", raw)
        assert type(outcome) is ConfigurationError, raw
        assert (
            outcome.problem_details()
            == ConfigurationError(
                "The SQLite driver connection layout is unsupported."
            ).problem_details()
        )
        assert (
            not attempts
            and not admissions
            and not raw["started"]
            and not path.exists()
            and not pending
        ), raw

    asyncio.run(check())
