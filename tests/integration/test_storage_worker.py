"""Keep the real failed-open worker at its final notification until shutdown begins."""

import asyncio
import json
import sqlite3
import threading
from importlib.metadata import requires
from time import get_clock_info

import anyio
import pytest
from aiosqlite import core
from click.testing import CliRunner
from packaging.requirements import Requirement
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage import sqlite as sqlite_adapter
from eaief.adapters.storage.connection import connection_errors, database_engine
from eaief.adapters.storage.operations import operate
from eaief.cli import main
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import StorageError
from tests.storage.examples import context

pytestmark = [pytest.mark.integration, pytest.mark.ac("WP03-A6"), pytest.mark.case("sqlite-open")]


@pytest.mark.parametrize("entry", ["migrate", "audit", "direct", "store"])
def test_failed_open_finishes_its_worker_before_loop_close(tmp_path, monkeypatch, entry):
    parent = tmp_path / "private-synthetic-location"
    parent.write_bytes(b"This is a file.")
    database = str(parent / "store.sqlite")
    at_notification, release = threading.Event(), threading.Event()
    workers, loops, notified_after_close, unhandled = [], [], [], []
    # 0.22.0 awaits the stop notification itself. Later releases enqueue it and return.
    driver_awaits_stop = not hasattr(core.Connection, "stop")
    notify = asyncio.BaseEventLoop.call_soon_threadsafe
    close = asyncio.BaseEventLoop.close
    join = threading.Thread.join
    excepthook = threading.excepthook
    worker_main = core._connection_worker_thread

    def worker(*args):
        # The store can begin joining as soon as its factory fails, before the
        # driver posts the exception. Identify that thread before either signal.
        workers.append(threading.current_thread())
        worker_main(*args)

    def final_notification(loop, callback, *args, **kwargs):
        if args and isinstance(args[-1], sqlite3.OperationalError):
            loops.append(loop)
        if args and args[-1] is core._STOP_RUNNING_SENTINEL and loop in loops:
            if driver_awaits_stop:
                # Let the driver deliver its own awaited future, then hold the worker at exit.
                notify(loop, callback, *args, **kwargs)
            at_notification.set()
            assert release.wait(15)
            notified_after_close.append(loop.is_closed())
            if driver_awaits_stop:
                return
        return notify(loop, callback, *args, **kwargs)

    def joining(thread, *args, **kwargs):
        if thread in workers:
            assert at_notification.wait(15)
            release.set()
        return join(thread, *args, **kwargs)

    def closing(loop):
        if loop in loops:
            assert at_notification.wait(15)
        close(loop)
        if loop in loops:
            release.set()

    def crashed(args):
        if args.thread in workers:
            unhandled.append(str(args.exc_value))
        excepthook(args)

    async def open_store():
        engine = database_engine(URL.create("sqlite", database=database))
        try:
            unit = await SQLStore(engine, SystemClock()).begin(context())
            await unit.rollback()
        finally:
            await engine.dispose()

    with monkeypatch.context() as schedule:
        schedule.setattr(core, "_connection_worker_thread", worker)
        schedule.setattr(asyncio.BaseEventLoop, "call_soon_threadsafe", final_notification)
        schedule.setattr(threading.Thread, "join", joining)
        schedule.setattr(asyncio.BaseEventLoop, "close", closing)
        schedule.setattr(threading, "excepthook", crashed)
        try:
            if entry in {"direct", "store"}:
                with pytest.raises(StorageError) as refused:
                    if entry == "store":
                        anyio.run(open_store)
                    else:
                        anyio.run(operate, "upgrade", database, None)
                problem = refused.value.problem_details()
            else:
                command = (
                    ["migrate", "upgrade"]
                    if entry == "migrate"
                    else ["audit", "verify", "--tenant", "Library"]
                )
                result = CliRunner().invoke(main, [*command, "--database", database])
                assert result.exit_code == 1
                problem = json.loads(result.output)
        finally:
            release.set()
            for worker in workers:
                join(worker, 15)
    assert problem == StorageError("The database operation failed.").problem_details()
    assert len(workers) == 1 and not workers[0].is_alive()
    assert (notified_after_close, unhandled) == ([False], [])
    parent.unlink()
    parent.mkdir()
    assert "0005" in anyio.run(operate, "upgrade", database, None)
    assert "No new upgrade operations" in anyio.run(operate, "check", database, None)


def test_installed_sqlite_driver_range_matches_supported_releases():
    requirements = map(Requirement, requires("eaief"))
    (driver,) = (item for item in requirements if item.name == "aiosqlite")
    assert str(driver.specifier) == "<1,>=0.22"


@pytest.mark.anyio
@pytest.mark.parametrize("stage", ["driver-notification", "thread-exit"])
async def test_stalled_worker_returns_the_original_error_within_the_bound(
    tmp_path, monkeypatch, stage
):
    blocked, release, returned, rescued = (threading.Event() for _ in range(4))
    workers, failed_at, join_timeouts = [], [], []
    loop = asyncio.get_running_loop()
    notify = asyncio.BaseEventLoop.call_soon_threadsafe
    worker_main = core._connection_worker_thread
    join = threading.Thread.join
    bound = 0.125  # Exactly representable on a coarse monotonic clock.
    monkeypatch.setattr(sqlite_adapter, "FAILED_OPEN_WAIT_SECONDS", bound, raising=False)

    def park():
        blocked.set()
        assert release.wait(15)

    def notification(loop, callback, *args, **kwargs):
        if args and isinstance(args[-1], sqlite3.OperationalError):
            failed_at.append(loop.time())
        if stage == "driver-notification" and args and args[-1] is core._STOP_RUNNING_SENTINEL:
            park()
        return notify(loop, callback, *args, **kwargs)

    def worker(*args):
        workers.append(threading.current_thread())
        worker_main(*args)
        if stage == "thread-exit":
            park()

    def joining(thread, timeout=None):
        if thread in workers and not release.is_set():
            join_timeouts.append(timeout)
        return join(thread, timeout)

    async def watchdog():
        # A regression must fail and still release the driver while its event loop is alive.
        assert await anyio.to_thread.run_sync(blocked.wait, 15)
        if not await anyio.to_thread.run_sync(returned.wait, 3):
            rescued.set()
            release.set()

    monkeypatch.setattr(asyncio.BaseEventLoop, "call_soon_threadsafe", notification)
    monkeypatch.setattr(core, "_connection_worker_thread", worker)
    monkeypatch.setattr(threading.Thread, "join", joining)
    async with anyio.create_task_group() as group:
        group.start_soon(watchdog)
        try:
            started = loop.time()
            with pytest.raises(StorageError) as refused:
                await operate("upgrade", str(tmp_path / "absent" / "store.sqlite"), None)
            elapsed = loop.time() - failed_at[0]
            assert blocked.is_set() and not rescued.is_set(), (
                "The watchdog had to release the worker"
            )
            assert workers[0].is_alive()
            assert loop.time() - started >= bound - get_clock_info("monotonic").resolution
            assert elapsed < bound + 1, f"Failed open took {elapsed:.3f} seconds"
            if stage == "thread-exit":
                assert join_timeouts
            assert all(value is not None and 0 <= value <= bound + 1e-6 for value in join_timeouts)
            assert isinstance(refused.value.__cause__, OperationalError)
            assert refused.value.__cause__.orig.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN
            assert (
                refused.value.problem_details()
                == StorageError("The database operation failed.").problem_details()
            )
        finally:
            returned.set()
            release.set()
            for thread in workers:
                await anyio.to_thread.run_sync(join, thread, 5)
                assert not thread.is_alive()


@pytest.mark.anyio
@pytest.mark.parametrize("stage", ["driver", "join"])
async def test_missing_shutdown_detail_preserves_the_native_open_error(
    tmp_path, monkeypatch, stage
):
    native, workers = [], []
    connect = core.Connection._connect
    worker_main = core._connection_worker_thread
    join = threading.Thread.join

    def worker(*args):
        workers.append(threading.current_thread())
        worker_main(*args)

    async def driver_connect(connection):
        try:
            return await connect(connection)
        except sqlite3.OperationalError as error:
            native.append(error)
            if stage == "driver":
                return connection.missing_shutdown_detail
            raise

    def joining(thread, *args, **kwargs):
        if stage == "join" and thread in workers:
            return thread.missing_shutdown_detail
        return join(thread, *args, **kwargs)

    monkeypatch.setattr(core, "_connection_worker_thread", worker)
    monkeypatch.setattr(core.Connection, "_connect", driver_connect)
    monkeypatch.setattr(threading.Thread, "join", joining)
    try:
        with pytest.raises(StorageError) as refused:
            await operate("upgrade", str(tmp_path / "private-location" / "store.sqlite"), None)
        assert isinstance(refused.value.__cause__, OperationalError)
        assert refused.value.__cause__.orig is native[0]
        assert native[0].sqlite_errorcode == sqlite3.SQLITE_CANTOPEN
        assert (
            refused.value.problem_details()
            == StorageError("The database operation failed.").problem_details()
        )
    finally:
        for thread in workers:
            await anyio.to_thread.run_sync(join, thread, 5)
            assert not thread.is_alive()


@pytest.mark.anyio
async def test_cancellation_resumes_after_failed_worker_cleanup(tmp_path, monkeypatch):
    loop = asyncio.get_running_loop()
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "absent" / "db")))
    workers = []
    worker_main = core._connection_worker_thread
    join = threading.Thread.join

    def worker(*args):
        workers.append(threading.current_thread())
        worker_main(*args)

    def cancel_during_join(thread, *args, **kwargs):
        if thread in workers:
            loop.call_soon_threadsafe(caller.cancel)
        return join(thread, *args, **kwargs)

    monkeypatch.setattr(core, "_connection_worker_thread", worker)
    monkeypatch.setattr(threading.Thread, "join", cancel_during_join)
    try:
        with anyio.CancelScope() as caller:
            async with connection_errors():
                await engine.connect()
            pytest.fail("The cancelled connection returned to its caller.")
        assert caller.cancelled_caught
    finally:
        await engine.dispose()
