"""Writer turns at actual SQLite WAL reservations and across application runs."""

import asyncio
from time import monotonic
from unittest.mock import AsyncMock, Mock

import anyio
import pytest
from sqlalchemy import URL, event
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from eaief.adapters.storage import SQLStore, sqlite
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import StorageBusy
from tests.storage.examples import context

pytestmark = pytest.mark.integration


def test_contending_writers_in_successive_loops(monkeypatch):
    engine = Mock(spec=AsyncEngine)
    engine.dialect.name = "sqlite"
    engine.connect = AsyncMock(side_effect=lambda: AsyncMock(spec=AsyncConnection))
    store = SQLStore(engine, SystemClock())

    async def contend():
        entered, release = asyncio.Event(), asyncio.Event()
        starts = []

        async def bind(connection, write, timeout_ms):
            starts.append(asyncio.current_task().get_name())
            entered.set()
            await release.wait()

        monkeypatch.setattr(sqlite, "bind_context", bind)
        tasks = [asyncio.create_task(store.begin(context()), name=str(i)) for i in range(3)]
        await entered.wait()
        try:
            assert starts == ["0"]
        finally:
            release.set()
            for unit in await asyncio.gather(*tasks):
                await unit.rollback()
        assert starts == ["0", "1", "2"]

    asyncio.run(contend())
    asyncio.run(contend())


@pytest.mark.anyio
async def test_writer_admission_deadline_includes_queueing(monkeypatch):
    engine = Mock(spec=AsyncEngine)
    engine.dialect.name = "sqlite"
    engine.connect = AsyncMock(side_effect=lambda: AsyncMock(spec=AsyncConnection))
    store = SQLStore(engine, SystemClock(), timeout_ms=400)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def bind(connection, write, timeout_ms):
        entered.set()
        await release.wait()

    monkeypatch.setattr(sqlite, "bind_context", bind)
    start = monotonic()
    with pytest.raises(StorageBusy):
        await store.begin(context())
    # 250 ms of scheduling tolerance is less than another 400 ms timeout.
    assert entered.is_set() and 0.38 <= monotonic() - start < 0.65


@pytest.mark.anyio
@pytest.mark.parametrize("expire", [True, False], ids=["busy", "in-time"])
async def test_real_wal_writer_turns(tmp_path, expire, request):
    url = URL.create("sqlite", database=str(tmp_path / "turns.db"))
    engine = database_engine(url, timeout_ms=600)
    store = SQLStore(engine, SystemClock(), timeout_ms=600)
    try:
        async with engine.begin() as db:
            assert (await db.exec_driver_sql("PRAGMA journal_mode=WAL")).scalar_one() == "wal"
            await db.exec_driver_sql("CREATE TABLE turns (writer TEXT)")
        before = asyncio.all_tasks()
        starts = []
        waiter_started = asyncio.Event()
        active = set()

        @event.listens_for(engine.sync_engine, "checkout")
        def checkout(dbapi, record, proxy):
            active.add(record)

        @event.listens_for(engine.sync_engine, "checkin")
        def checkin(dbapi, record):
            active.remove(record)

        @event.listens_for(engine.sync_engine, "before_cursor_execute")
        def statement(conn, cursor, sql, params, context, many):
            if sql == "BEGIN IMMEDIATE" and starts == ["A"]:
                waiter_started.set()

        async def begin(name):
            unit = await store.begin(context())
            starts.append(name)
            await unit.scope.db.exec_driver_sql("INSERT INTO turns VALUES (?)", (name,))
            return unit

        async def write(name):
            start = monotonic()
            try:
                unit = await begin(name)
            except StorageBusy as error:
                elapsed = monotonic() - start
                request.node.user_properties.append((name + "_seconds", elapsed))
                assert str(error) == "The writer wait expired. Retry the transaction."
                assert 0.55 <= elapsed < 1.5
                return "busy"
            await unit.commit()
            return "committed"

        first = await begin("A")
        b = asyncio.create_task(write("B"))
        await asyncio.wait_for(waiter_started.wait(), 2)
        c = asyncio.create_task(write("C"))
        await anyio.wait_all_tasks_blocked()
        if expire:
            assert await asyncio.gather(b, c) == ["busy", "busy"]
            assert len(active) == 1 and starts == ["A"]
            await first.commit()
            assert await write("D") == "committed"
            expected = ["A", "D"]
        else:
            await first.commit()
            assert await asyncio.gather(b, c) == ["committed", "committed"]
            expected = ["A", "B", "C"]
        assert starts == expected
        assert not active
        assert not asyncio.all_tasks() - before
        async with engine.connect() as db:
            result = await db.exec_driver_sql("SELECT writer FROM turns ORDER BY rowid")
            assert list(result.scalars()) == expected
    finally:
        await engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "statement", ["PRAGMA busy_timeout", "PRAGMA foreign_keys=ON", "PRAGMA journal_mode"]
)
async def test_deadline_during_writer_setup_drains_native_operation(
    tmp_path, statement, monkeypatch
):
    """Expire a writer inside a real driver call, before the reservation."""
    from threading import Event

    from tests.resilience.test_admin_deadline_diagnostics import ScriptedLoopClock

    loop = asyncio.get_running_loop()
    release = Event()
    completed = Event()
    seen = []

    def expire():
        # Run the real 200 ms cancellation timer before releasing the driver.
        clock.now += 0.35
        loop.call_at(clock.now, release.set)

    def trace(sql):
        seen.append(sql)
        if sql == statement and not completed.is_set():
            loop.call_soon_threadsafe(expire)
            if release.wait(2):
                completed.set()

    url = URL.create("sqlite", database=str(tmp_path / "setup.db"))
    engine = database_engine(url, timeout_ms=200)
    store = SQLStore(engine, SystemClock(), timeout_ms=200)
    try:
        async with engine.begin() as db:
            assert (await db.exec_driver_sql("PRAGMA journal_mode=WAL")).scalar_one() == "wal"
            driver = (await db.get_raw_connection()).driver_connection
            await driver.set_trace_callback(trace)
        with monkeypatch.context() as timing:
            clock = ScriptedLoopClock(timing)
            before = asyncio.all_tasks()
            with pytest.raises(StorageBusy, match="The writer wait expired"):
                await store.begin(context())
            pending = asyncio.all_tasks() - before
            # A broken adapter can leave a driver close waiting on a stopped thread.
            # Preserve the observation at return and avoid hanging the test runner.
            for task in pending:
                task.cancel()
                loop.call_soon(task.cancel)
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            assert not pending
            assert statement in seen and "BEGIN IMMEDIATE" not in seen
            assert completed.is_set()
            assert engine.sync_engine.pool.checkedout() == 0
            # Check the turn directly before retrying on the same, now stationary clock.
            assert not store._sqlite_writer_turn.locked()
            unit = await store.begin(context())
        await unit.commit()
        assert "BEGIN IMMEDIATE" in seen
    finally:
        release.set()
        await engine.dispose()
