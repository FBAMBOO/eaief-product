"""Closing a store after a cancelled statement: the correction, its bound and the controls (#23)."""

import asyncio
import gc
import json
import sqlite3
import subprocess
import sys
import threading
from contextlib import asynccontextmanager, closing
from functools import partial
from math import inf, nan
from pathlib import Path
from time import get_clock_info, monotonic
from types import SimpleNamespace

import anyio
import pytest
from aiosqlite import core
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from eaief import Engine
from eaief.adapters import storage
from eaief.adapters.storage import SQLStore, sqlite
from eaief.adapters.storage.connection import (
    database_engine,
    default_disposal,
    dispose_engine,
    driver_module,
)
from eaief.adapters.storage.operations import operator_store
from eaief.adapters.tools import sql as sql_tool
from eaief.adapters.tools.sql import SQLTool
from eaief.kernel.clock import SystemClock
from eaief.kernel.config import Settings
from eaief.kernel.errors import ConfigurationError, OperationTimeout, StorageError
from eaief.services.execution.journal import execution_ref
from tests.simulators.actions.scenario import scenario

pytestmark = [pytest.mark.integration, pytest.mark.ac("WP03-A6"), pytest.mark.case("sqlite-close")]
ROOT = Path(__file__).resolve().parents[2]
# A test that must not reach the bound stays far from it, and one that must sets a short one.
AMPLE, SHORT = 30, 0.2
EXPIRED = r"^The database connections did not close within the configured time\.$"


def scenes(*arguments, seconds=40):
    """Run one scene as a process. Raw: its exit, its output and its standard error."""
    return subprocess.run(
        [sys.executable, "-X", "dev", "-m", *arguments],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        timeout=seconds,
    )


@pytest.mark.parametrize("dispose", ["yes", "no"])
@pytest.mark.parametrize("release", ["before-close", "after-loop"])
@pytest.mark.parametrize("engine", ["store", "plain"])
def test_a_cancelled_statement_never_holds_the_event_loop(engine, release, dispose):
    """320.8 a. The original failure is a loop that never ends, so the scene has a process of its
    own. Development mode reports a warning, a pending task or a dying thread on standard error."""
    raw = scenes("tests.storage.close_scenes", engine, release, dispose, "30")
    assert (raw.returncode, raw.stderr) == (0, ""), raw
    assert json.loads(raw.stdout) == {"ended": 30, "workers_left": 0, "rows": [1]}


def test_an_unanswering_worker_cannot_keep_the_process():
    """320.8 d. The statement never ends. The caller gets the typed error within the bound and
    the interpreter exits while the worker still runs."""
    raw = scenes("tests.storage.unanswered_scene")
    assert raw.returncode == 0, raw
    seen = json.loads(raw.stdout)
    assert seen["problem"] == StorageError(EXPIRED[1:-1].replace("\\", "")).problem_details()
    assert not_before(seen["bound"]) <= seen["elapsed"] < AMPLE
    assert seen["worker_alive"] and seen["pooled"] == 0
    assert "sqlite" not in json.dumps(seen["problem"])


def not_before(seconds):
    return seconds - get_clock_info("monotonic").resolution


class Store:
    """A small database whose statements can be held on their worker."""

    def __init__(self, path, **options):
        self.path, self.workers, self.gates = path, [], []
        with closing(sqlite3.connect(path)) as setup, setup:
            setup.execute("PRAGMA journal_mode=WAL")
            setup.execute("CREATE TABLE counter (n)")
        self.engine = database_engine(URL.create("sqlite", database=str(path)), **options)

    async def connect(self):
        connection = await self.engine.connect()
        driver = (await connection.get_raw_connection()).driver_connection
        self.workers.append(driver._thread)
        return connection, driver

    async def hold(self, driver, word):
        """Park the worker in the next statement that contains the word. The event says so."""
        loop, gate, held = asyncio.get_running_loop(), threading.Event(), asyncio.Event()
        self.gates.append(gate)

        def trace(statement):
            if word in statement:
                loop.call_soon_threadsafe(held.set)
                gate.wait()

        await driver.set_trace_callback(trace)
        return held

    def rows(self):
        with closing(sqlite3.connect(self.path)) as check:
            return [n for (n,) in check.execute("SELECT n FROM counter ORDER BY n")]

    def release(self):
        for gate in self.gates:
            gate.set()

    async def ended(self):
        self.release()
        for worker in self.workers:
            await anyio.to_thread.run_sync(worker.join, 5)
        return not any(worker.is_alive() for worker in self.workers)


@pytest.fixture
async def counter(tmp_path, anyio_backend):
    store = Store(tmp_path / "counter.sqlite")
    try:
        yield store
    finally:
        store.release()
        await store.engine.dispose()


async def interrupted(held, call):
    """Cancel the call once its statement is held. Return whether it reported success."""
    reported = []
    async with anyio.create_task_group() as group:

        async def caller():
            await call()
            reported.append(True)

        group.start_soon(caller)
        await held.wait()
        group.cancel_scope.cancel()
    return bool(reported)


@pytest.mark.anyio
@pytest.mark.parametrize(("word", "rows"), [("INSERT", []), ("COMMIT", [1])])
async def test_a_write_in_flight_at_the_bound_ends_whole(counter, word, rows):
    """321.4.5. The held write ends rolled back or committed after the bound has expired, and
    the caller never hears of a commit."""
    connection, driver = await counter.connect()
    held = await counter.hold(driver, word)

    async def write():
        await connection.exec_driver_sql("BEGIN IMMEDIATE")
        await connection.exec_driver_sql("INSERT INTO counter VALUES (1)")
        await connection.commit()

    assert not await interrupted(held, write)
    await connection.close()
    with pytest.raises(StorageError, match=EXPIRED):
        await dispose_engine(counter.engine, SHORT)
    assert counter.rows() == []
    assert await counter.ended()
    assert counter.rows() == rows


@pytest.mark.anyio
async def test_a_repeated_stop_gets_the_answer_of_the_first(counter):
    """The original fault: the worker leaves at the first stop, so nobody answers a second."""
    connection, driver = await counter.connect()
    held = await counter.hold(driver, "SELECT")
    select = asyncio.ensure_future(driver.execute_fetchall("SELECT 1"))
    await held.wait()
    stop = driver.stop if hasattr(core.Connection, "stop") else driver._stop_running
    answers = [stop(), stop()]
    counter.release()
    with anyio.fail_after(5):
        await asyncio.gather(*answers)
        await driver.close()
        assert await select == [(1,)]
    await connection.invalidate()


@pytest.mark.anyio
async def test_disposal_waits_for_a_cancelled_statement_that_ends(counter):
    """The pool has given the connection up, and the disposal still returns after its worker. In
    asyncio's debug mode a worker that wakes the waiter without the thread-safe call wakes none."""
    asyncio.get_running_loop().set_debug(True)
    connection, driver = await counter.connect()
    held = await counter.hold(driver, "INSERT")
    insert = partial(connection.exec_driver_sql, "INSERT INTO counter VALUES (1)")
    assert not await interrupted(held, insert)
    assert connection.invalidated
    await connection.close()
    assert counter.workers[0].is_alive()
    async with anyio.create_task_group() as group:
        disposal = anyio.Event()

        async def dispose():
            await dispose_engine(counter.engine, AMPLE)
            disposal.set()

        group.start_soon(dispose)
        await anyio.wait_all_tasks_blocked()
        assert not disposal.is_set()
        counter.release()
        with anyio.fail_after(10):
            await disposal.wait()
    assert await counter.ended() and counter.rows() == []


@pytest.mark.anyio
async def test_a_worker_that_settles_during_the_read_does_not_fail_the_disposal():
    """324.3 item 1. The set changes between two elements of a read, as when a collection stops a
    driver there. Control: a worker that still runs keeps the disposal waiting."""
    workers = sqlite.Workers(5)

    class Read(set):
        def __iter__(self):
            for worker in super().__iter__():
                workers._stopping.discard(worker)
                yield worker

    def stopped(finished):
        return type("Stopped", (), {"finished": finished})()

    workers._stopping = Read(stopped(True) for _ in range(25))
    with pytest.raises(RuntimeError, match="changed size"):
        tuple(workers._stopping)
    workers._stopping = Read(stopped(True) for _ in range(25))
    with anyio.fail_after(5):
        await workers.idle()
    workers._stopping = {stopped(True), stopped(False)}
    with anyio.move_on_after(0.05) as waited:
        await workers.idle()
    assert waited.cancelled_caught


class Host(Engine):
    """An opened engine without a pipeline. Its workers end, or pass `close_seconds`."""

    def __init__(self, config):
        self.config = config

    async def close(self):
        if self.config.workers_late:
            raise OperationTimeout("Worker shutdown exceeded the configured deadline.")


@asynccontextmanager
async def opened(entry, path, workers_late=False):
    """Open the store as an operator command does, or as a host of the engine does."""
    if entry == "operator":
        async with operator_store(str(path), SystemClock()) as store:
            yield store
        return
    settings = Settings()

    async def configure(policy):
        return SimpleNamespace(
            location=str(path),
            settings=settings,
            delivery=SimpleNamespace(policy=policy),
            workers_late=workers_late,
        )

    async with Host.open(settings, str(path), configure) as engine:
        yield engine.config.delivery.policy.store


async def leave_a_held_statement(counter, store):
    """Give one connection up while its statement runs, so that a short disposal passes its bound."""
    store.dispose_seconds = SHORT
    connection = await store.engine.connect()
    driver = (await connection.get_raw_connection()).driver_connection
    counter.workers.append(driver._thread)
    held = await counter.hold(driver, "SELECT")
    assert not await interrupted(held, partial(connection.exec_driver_sql, "SELECT 1"))
    await connection.close()


@pytest.mark.anyio
@pytest.mark.parametrize("entry", ["operator", "engine"])
@pytest.mark.parametrize("cancel", ["scope", "task", "during-disposal", "none"])
async def test_a_late_disposal_never_replaces_a_cancellation(counter, monkeypatch, entry, cancel):
    """324.3 item 2. The host is cancelled and the disposal passes its bound: the host receives
    its cancellation. Control: without a cancellation it receives the storage error."""
    ready, disposals = asyncio.Event(), []
    scope = anyio.CancelScope()

    async def observed(engine, seconds):
        disposals.append(monotonic())
        if cancel == "during-disposal":
            scope.cancel()
        try:
            await dispose_engine(engine, seconds)
        except StorageError as late:
            disposals.append(late)
            raise

    monkeypatch.setattr(storage, "dispose_engine", observed)

    async def host():
        with scope:
            async with opened(entry, counter.path) as store:
                await leave_a_held_statement(counter, store)
                ready.set()
                if cancel == "scope":
                    scope.cancel()
                if cancel in ("scope", "task"):
                    await anyio.sleep_forever()

    running = asyncio.create_task(host())
    await ready.wait()
    if cancel == "task":
        await anyio.wait_all_tasks_blocked()
        running.cancel()
    (delivered,) = await asyncio.gather(running, return_exceptions=True)
    # Raw: the one disposal passed its bound while the worker still ran.
    started, late = disposals
    assert monotonic() - started >= not_before(SHORT) and counter.workers[0].is_alive()
    assert type(late) is StorageError
    if cancel == "none":
        assert type(delivered) is StorageError and str(delivered) == str(late)
    elif cancel == "task":
        assert type(delivered) is asyncio.CancelledError
    else:
        assert delivered is None and scope.cancelled_caught
    assert await counter.ended()


@pytest.mark.anyio
async def test_a_late_disposal_keeps_the_worker_timeout_as_its_context(counter):
    """324.3 item 6. Both bounds of a shutdown pass: the host sees the second error."""
    with pytest.raises(StorageError, match=EXPIRED) as seen:
        async with opened("engine", counter.path, workers_late=True) as store:
            await leave_a_held_statement(counter, store)
    assert type(seen.value.__context__) is OperationTimeout
    with pytest.raises(OperationTimeout):  # Control: only the workers are late.
        async with opened("engine", counter.path, workers_late=True):
            pass


@pytest.mark.anyio
@pytest.mark.parametrize("cancelled", [True, False])
async def test_a_cancelled_sql_tool_call_is_recorded_as_interrupted(
    world, counter, tmp_path, monkeypatch, cancelled
):
    """324.3 item 2. The target is locked, so the cancelled statement outlives the bound: the
    broker receives the cancellation and records it. Control: a disposal that is late without a
    cancellation is an uncertain outcome. Asyncio's own cancel cannot pass the bound here, because
    SQLAlchemy then waits for the worker before the disposal begins."""
    s = await scenario(world, tmp_path / "instrument", approval=False)
    address = URL.create("sqlite+aiosqlite", database=str(counter.path))
    statement = "INSERT INTO counter SELECT 1 WHERE :key IS NOT NULL AND :fence IS NOT NULL"
    capability = s.case.registry.tool(s.case.ref("adapter", s.case.manifest)).capability
    tool = SQLTool(
        descriptor=capability,
        statements=dict.fromkeys(("submit", *capability.supported_operations), statement),
        store_database=str(tmp_path / "store.sqlite"),
        target_database=str(counter.path),
    )
    loop, scope, engines, late = asyncio.get_running_loop(), anyio.CancelScope(), [], []

    def create(*args, **options):
        engine = create_async_engine(*args, **options)
        if cancelled:
            # The next step of the loop runs after the statement has gone to its worker.
            event.listen(
                engine.sync_engine,
                "before_cursor_execute",
                lambda *_: loop.call_soon(scope.cancel),
            )
        engines.append(engine)
        return engine

    async def dispose(engine):
        try:
            await dispose_engine(engine, SHORT if cancelled else AMPLE)
            if not cancelled:
                raise StorageError("The database connections did not close within the time.")
        except StorageError as error:
            late.append(error)
            raise

    async def exchange(hand):
        if hand.phase == "submit":
            await tool._exchange(
                SimpleNamespace(
                    phase="submit",
                    idempotency_key=hand.idempotency_key,
                    fence=hand.fence,
                    execution=hand.execution,
                    intent=hand.intent,
                    credentials={"database": SecretStr(address.render_as_string())},
                )
            )

    monkeypatch.setattr(sql_tool, "create_async_engine", create)
    monkeypatch.setattr(sql_tool, "dispose_engine", dispose)
    s.instrument.after = exchange

    with closing(sqlite3.connect(counter.path, isolation_level=None)) as other:
        if cancelled:
            other.execute("BEGIN IMMEDIATE")
        with scope:
            await s.submit()
        assert len(late) == 1  # Raw: the disposal passed its bound.
        if cancelled:
            other.execute("ROLLBACK")
    await dispose_engine(engines[0], AMPLE)
    recorded = await s.broker.read(world.request(), execution_ref(s.queued))
    assert scope.cancelled_caught == cancelled
    assert recorded.state == "unknown_effect"
    assert counter.rows() == ([] if cancelled else [1])


@pytest.mark.anyio
@pytest.mark.parametrize(
    "statement",
    ["INSERT INTO counter VALUES (1) RETURNING n", "SELECT value FROM json_each('[1, 2, 3]')"],
)
async def test_a_cancelled_cursor_leaves_no_lock(counter, statement):
    """A cursor that still has rows keeps a closed connection and its writer lock. Without a
    garbage collection the next writer gets the lock, and the cancelled write is gone."""
    connection, driver = await counter.connect()
    await connection.exec_driver_sql("BEGIN IMMEDIATE")
    held = await counter.hold(driver, statement)
    gc.disable()
    try:
        assert not await interrupted(held, partial(connection.exec_driver_sql, statement))
        await connection.close()
        counter.release()
        await dispose_engine(counter.engine, AMPLE)
        with closing(sqlite3.connect(counter.path, timeout=0)) as writer, writer:
            writer.execute("INSERT INTO counter VALUES (2)")
    finally:
        gc.enable()
    assert counter.rows() == [2]


@pytest.mark.anyio
async def test_the_bound_gives_up_every_pooled_connection(counter):
    """320.5 item 2. Neither idle connection answers its close, and none stays in a pool. A
    caller that is cancelled itself waits no longer than the bound."""
    opened = [await counter.connect() for _ in range(2)]
    for connection, _ in opened:
        await connection.close()
    busy = []
    for _, driver in opened:
        gate = threading.Event()
        counter.gates.append(gate)
        busy.append(asyncio.ensure_future(driver._execute(gate.wait)))
    pool = counter.engine.pool
    assert pool.checkedin() == 2
    started = monotonic()
    with anyio.CancelScope() as caller:
        caller.cancel()
        with pytest.raises(StorageError, match=EXPIRED):
            await dispose_engine(counter.engine, SHORT)
    assert not_before(SHORT) <= monotonic() - started < AMPLE
    assert pool.checkedin() == 0 and counter.engine.pool is not pool
    assert await counter.ended()
    await asyncio.gather(*busy)


@pytest.mark.anyio
@pytest.mark.postgres
async def test_the_bound_holds_a_postgres_close(pg_database, monkeypatch):
    """The same bound without a worker thread: the driver's close gets no answer."""
    from asyncpg import Connection

    closing_now, held = [], asyncio.Event()

    async def unanswered(connection, **_):
        closing_now.append(connection)
        await held.wait()

    engine = pg_database.store.engine
    async with engine.connect() as connection:
        await connection.exec_driver_sql("SELECT 1")
    pool = engine.pool
    with monkeypatch.context() as patch:
        patch.setattr(Connection, "close", unanswered)
        with pytest.raises(StorageError, match=EXPIRED):
            await dispose_engine(engine, SHORT)
    assert len(closing_now) == 1 and pool.checkedin() == 0
    await closing_now[0].close()
    async with engine.connect() as connection:
        assert (await connection.exec_driver_sql("SELECT 1")).scalar_one() == 1
    await dispose_engine(engine, AMPLE)


@pytest.mark.anyio
async def test_a_contended_write_commits_before_a_clean_disposal(counter):
    """320.8 e. Control: the writer waits for the lock, commits, and the disposal finds no work."""
    (first, _), (second, driver) = await counter.connect(), await counter.connect()
    await first.exec_driver_sql("BEGIN IMMEDIATE")
    await first.exec_driver_sql("INSERT INTO counter VALUES (1)")
    waiting, loop = asyncio.Event(), asyncio.get_running_loop()

    def trace(statement):
        if "BEGIN IMMEDIATE" in statement:
            loop.call_soon_threadsafe(waiting.set)

    await driver.set_trace_callback(trace)

    async def contended():
        await second.exec_driver_sql("BEGIN IMMEDIATE")
        await second.exec_driver_sql("INSERT INTO counter VALUES (2)")
        await second.commit()

    async with anyio.create_task_group() as group:
        group.start_soon(contended)
        await waiting.wait()
        assert counter.rows() == []
        await first.commit()
    await first.close()
    await second.close()
    await SQLStore(counter.engine, SystemClock(), dispose_seconds=AMPLE).dispose()
    assert await counter.ended() and counter.rows() == [1, 2]


@pytest.mark.anyio
@pytest.mark.parametrize("used", [False, True])
async def test_an_idle_engine_is_disposed_without_the_bound(counter, used):
    """320.8 f. Control: an engine that never connected, and one after an uncancelled statement."""
    if used:
        connection, _ = await counter.connect()
        assert (await connection.exec_driver_sql("SELECT 1")).scalar_one() == 1
        await connection.close()
    await SQLStore(counter.engine, SystemClock(), dispose_seconds=AMPLE).dispose()
    assert counter.engine.pool.checkedin() == 0 and await counter.ended()


@pytest.mark.anyio
@pytest.mark.parametrize("seconds", [True, 0, -1, -0.5, inf, nan, "5"])
async def test_the_disposal_bound_must_be_a_positive_finite_number(counter, seconds):
    with pytest.raises(ConfigurationError, match="positive finite number of seconds"):
        SQLStore(counter.engine, SystemClock(), dispose_seconds=seconds)
    with pytest.raises(ConfigurationError, match="positive finite number of seconds"):
        await dispose_engine(counter.engine, seconds)
    for valid in (0.5, 3, 6.0):
        store = SQLStore(counter.engine, SystemClock(), dispose_seconds=valid)
        assert store.dispose_seconds == valid


def test_the_default_bound_outlasts_the_writer_wait():
    """322 item 2. The default follows the writer wait of the store, or of an engine without one.
    An explicit bound stands, also below the wait."""
    url = URL.create("sqlite+aiosqlite", database="unopened.sqlite")
    long = database_engine(url, timeout_ms=30_000)
    assert default_disposal(long) == 31
    assert SQLStore(long, SystemClock(), timeout_ms=30_000).dispose_seconds == 31
    store = SQLStore(long, SystemClock(), timeout_ms=30_000, dispose_seconds=0.5)
    assert store.dispose_seconds == 0.5
    usual = database_engine(url)
    assert default_disposal(usual) == SQLStore(usual, SystemClock()).dispose_seconds == 6
    # The engines of the SQL source and the SQL tool, and an engine without a SQLite wait.
    assert default_disposal(create_async_engine(url, **driver_module(url))) == 6
    assert default_disposal(create_async_engine("sqlite+aiosqlite://")) == 6


@pytest.mark.anyio
async def test_a_disposal_without_a_value_uses_the_wait_of_its_engine(tmp_path):
    """The engine's wait of 0.05 s gives 1.05 s, and the usual 6 s are far away."""
    store = Store(tmp_path / "counter.sqlite", timeout_ms=50)
    connection, driver = await store.connect()
    held = await store.hold(driver, "SELECT")
    assert not await interrupted(held, partial(connection.exec_driver_sql, "SELECT 1"))
    await connection.close()
    started = monotonic()
    try:
        with pytest.raises(StorageError, match=EXPIRED):
            await dispose_engine(store.engine)
        assert not_before(1.05) <= monotonic() - started < 4
    finally:
        assert await store.ended()
