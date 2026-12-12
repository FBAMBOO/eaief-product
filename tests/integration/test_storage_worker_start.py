"""Exercise the SQLite bootstrap boundary through a real governed retrieval."""

import asyncio
import json
import sqlite3
import sys
import threading
from time import monotonic

import anyio
import pytest
from aiosqlite import core
from sqlalchemy import URL, event

from eaief.adapters.storage import sqlite
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.errors import EAIEFError, StorageError
from eaief.model import RetrievalPlan, RetrievalResult
from eaief.ports import transaction
from tests.acceptance.test_retrieval_findings import plan_for
from tests.integration.test_retrieval_publication import collection

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize("database", ["sqlite"], indirect=True)
@pytest.mark.parametrize("fail", [True, False], ids=["bootstrap-error", "normal"])
async def test_reader_worker_start(database, monkeypatch, request, fail, caplog):
    world, retrieval, entry, source = await collection(database)
    plan = plan_for(world, (source,), "amber", ("lexical",))
    before = await world.chain()
    engine = database.store.engine
    await engine.dispose()  # Force a physical open on the reader.
    threads, entered, errors, admissions = [], [], [], []
    injected = RuntimeError(
        "Cannot install a trace function while another trace function is being installed"
    )
    connect = core.Connection.__await__
    target = core._connection_worker_thread
    install = sys.settrace
    previous = sys.unraisablehook

    def observe(proxy):
        threads.append(proxy._thread)
        return connect(proxy)

    def run(*args):
        entered.append(threading.current_thread())
        target(*args)

    def trace(hook):
        if fail and hook is threading.gettrace() and threading.current_thread() in threads:
            raise injected
        install(hook)

    def capture(details):
        if details.exc_value is injected:
            errors.append(str(details.exc_value))
        else:
            previous(details)

    def admit(*args):
        admissions.append(True)

    event.listen(engine.sync_engine, "connect", admit)
    initial = asyncio.all_tasks()
    problem, results = None, ()
    start = monotonic()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(core.Connection, "__await__", observe)
            patch.setattr(core, "_connection_worker_thread", run)
            patch.setattr(sys, "unraisablehook", capture)
            if threading.gettrace() is None:
                patch.setattr(threading, "_trace_hook", lambda *_: None)
            patch.setattr(sys, "settrace", trace)
            try:
                results = await retrieval.execute(world.request(), plan)
            except EAIEFError as error:
                problem = error
    finally:
        event.remove(engine.sync_engine, "connect", admit)
    elapsed = monotonic() - start
    failures = [
        json.loads(record.getMessage())["attributes"]
        for record in caplog.records
        if record.name == "eaief.telemetry"
        and "eaief.policy.enforcement.failure" in record.getMessage()
    ]
    raw = dict(
        starts=len(threads),
        targets=len(entered),
        bootstrap=errors,
        admissions=len(admissions),
        pending=len(asyncio.all_tasks() - initial),
    )
    async with transaction(database.store, world.ctx, False) as unit:
        counts = [
            await (await unit.repository(model)).count()
            for model in (RetrievalPlan, RetrievalResult)
        ]
    delivered = dict(
        problem=problem.problem_details() if problem else None,
        outcomes=[r.outcome for r in results],
        persisted=counts,
        audits=await world.chain() - before,
        seconds=elapsed,
    )
    request.node.user_properties.extend(
        [("raw", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
    if fail:
        (signal,) = failures
        assert (signal["phase"], signal["exception_type"]) == ("reader", "StorageWorkerUnavailable")
        assert raw == dict(starts=1, targets=0, bootstrap=[str(injected)], admissions=0, pending=0)
        assert not threads[0].is_alive()
        assert not results and counts == [0, 0] and delivered["audits"] == 0
        assert isinstance(problem, StorageError), delivered
        assert problem.code == "storage-worker-unavailable" and problem.status == 503
        assert problem.problem_details()["detail"] == "The storage worker could not start."
        assert problem.__cause__ is problem.__context__ is None
        assert "decision" not in problem.problem_details() and elapsed < 2
    else:
        assert not failures
        assert raw == dict(starts=1, targets=1, bootstrap=[], admissions=1, pending=0)
        assert problem is None and counts == [1, 1] and delivered["audits"] == 1
        assert [row.object_ref for row in results] == [entry.revision_ref]


async def test_same_engine_orders_bootstrap_but_allows_concurrent_opens(tmp_path, monkeypatch):
    loop = asyncio.get_running_loop()
    starting, contending = asyncio.Event(), asyncio.Event()
    resume = threading.Event()
    overlap = threading.Barrier(2, timeout=5)
    threads, turns = [], []
    original = sqlite.connect
    connect = core.Connection.__await__
    install = sys.settrace

    def observe(proxy):
        threads.append(proxy._thread)
        return connect(proxy)

    def enter(turn, *args):
        turns.append(turn)
        if len(turns) == 2:
            loop.call_soon(contending.set)
        return original(turn, *args)

    def trace(hook):
        if threads and threading.current_thread() is threads[0] and hook is threading.gettrace():
            loop.call_soon_threadsafe(starting.set)
            assert resume.wait(10)
        install(hook)

    class Concurrent(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            overlap.wait()
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(sqlite, "connect", enter)
    monkeypatch.setattr(core.Connection, "__await__", observe)
    monkeypatch.setattr(sqlite3, "Connection", Concurrent)
    if threading.gettrace() is None:
        monkeypatch.setattr(threading, "_trace_hook", lambda *_: None)
    monkeypatch.setattr(sys, "settrace", trace)
    engine = database_engine(URL.create("sqlite", database=str(tmp_path / "library.sqlite")))

    async def query():
        async with engine.connect() as db:
            return (await db.exec_driver_sql("SELECT 1")).scalar_one()

    tasks = [asyncio.create_task(query())]
    try:
        await asyncio.wait_for(starting.wait(), timeout=5)
        tasks.append(asyncio.create_task(query()))
        await asyncio.wait_for(contending.wait(), timeout=5)
        assert turns[0] is turns[1] and turns[0].statistics().tasks_waiting == 1
        assert len(threads) == 1
        resume.set()
        assert await asyncio.gather(*tasks) == [1, 1]
        assert len(threads) == 2
    finally:
        resume.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await engine.dispose()


async def test_expired_bootstrap_turn_never_starts_a_worker(tmp_path, monkeypatch):
    # Hold the engine's existing startup turn while an independent request expires.
    startup = anyio.Lock()
    connect = sqlite.connect

    def use_held_turn(_startup, *args):
        return connect(startup, *args)

    monkeypatch.setattr(sqlite, "connect", use_held_turn)
    path = tmp_path / "private.sqlite"
    engine = database_engine(URL.create("sqlite", database=str(path)), timeout_ms=500)

    async def query():
        async with engine.connect() as db:
            return (await db.exec_driver_sql("SELECT 1")).scalar_one()

    try:
        async with startup:
            with pytest.raises(TimeoutError, match="The SQLite connection open timed out"):
                await asyncio.create_task(query())
            assert not path.exists() and startup.statistics().tasks_waiting == 0
        assert await query() == 1
    finally:
        await engine.dispose()
