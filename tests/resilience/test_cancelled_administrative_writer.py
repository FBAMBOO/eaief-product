"""Expire the actual administrative scope at three observed native transaction boundaries."""

import asyncio
import json
from contextlib import AsyncExitStack, contextmanager
from threading import Event
from time import perf_counter

import aiosqlite
import anyio
import pytest
from sqlalchemy import event, text

from eaief.kernel.errors import OperationTimeout
from eaief.model import JsonObject
from eaief.ports import transaction
from eaief.services.policy import enforcement

pytestmark = [pytest.mark.anyio, pytest.mark.resilience]
BOUND = 5.0
NS = "deadline-diagnostic"
LOCK = "pg_advisory_xact_lock(hashtext(current_schema()), 42)"


@pytest.mark.parametrize("boundary", ["writer", "statement", "completed"])
async def test_cancelled_administrative_writer_releases_store(
    world, monkeypatch, request, boundary
):
    db = world.database
    service = world.service
    before = await world.chain()
    loop = asyncio.get_running_loop()
    native_finished = Event()
    driver_cancelled = asyncio.Event()
    held_ready = asyncio.Event()
    raw = []
    holder = None
    pg_holder = None
    scope = None
    expired = False
    armed = False
    watcher = None

    def expire(observation):
        nonlocal expired
        if not expired:
            raw.extend([observation, "deadline injected"])
            expired = True
            # Move only the captured, real administrative deadline. Other scopes and clocks run normally.
            scope.deadline = anyio.current_time()

    original_budget = enforcement._operation_budget

    @contextmanager
    def observe_budget(seconds):
        nonlocal scope
        with original_budget(seconds) as current:
            scope = current
            yield current

    def sqlite_trace(statement):
        # SQLite calls this trace from its worker as the native statement starts. The independent
        # writer still holds BEGIN IMMEDIATE, so this statement cannot have acquired the writer.
        if armed and statement == "BEGIN IMMEDIATE":
            loop.call_soon_threadsafe(expire, "SQLite worker entered blocked BEGIN IMMEDIATE")

    def configure_trace(dbapi, *_):
        if armed:
            dbapi.run_async(lambda driver: driver.set_trace_callback(sqlite_trace))

    original_execute = aiosqlite.Connection._execute

    async def observed_execute(connection, fn, *args, **kwargs):
        try:
            return await original_execute(connection, fn, *args, **kwargs)
        except asyncio.CancelledError:
            if expired:
                if not driver_cancelled.is_set():
                    raw.append("driver await cancelled")
                driver_cancelled.set()
                native_finished.set()
            raise

    async def release_external_holder():
        nonlocal holder
        if holder is not None:
            held, holder = holder, None
            await held.rollback()

    async def sqlite_writer_release():
        # Release the competing writer once the actual driver await has been cancelled.
        await driver_cancelled.wait()
        await release_external_holder()

    async def observe_database_wait():
        await held_ready.wait()
        async with db.admin.connect() as inspector:
            waiting = text(
                "SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted "
                "AND :holder = ANY(pg_blocking_pids(pid)))"
            )
            while not await inspector.scalar(waiting, {"holder": pg_holder}):
                await anyio.lowlevel.checkpoint()
            expire("PostgreSQL reports blocked backend")

    real_enforce = service.enforce

    async def authorized(*args, **kwargs):
        nonlocal holder, pg_holder, armed
        decision = await real_enforce(*args, **kwargs)
        if boundary == "writer":
            holder = await db.store.begin(world.ctx, write=True)
            if db.name == "postgres":
                pg_holder = (
                    await holder.scope.db.exec_driver_sql("SELECT pg_backend_pid()")
                ).scalar_one()
            raw.append("competing tenant writer acquired")
            armed = True
            held_ready.set()
        return decision

    def sqlite_statement_gate():
        # Invoked inside the SQLite VM by the staged INSERT, not before its dispatch.
        loop.call_soon_threadsafe(expire, "SQLite VM entered staged INSERT")
        if not native_finished.wait(10):
            raise RuntimeError("No cancellation reached the awaiting driver")
        return 1

    async def staged(unit):
        if boundary == "writer":
            pytest.fail("Staged operation reached before competing writer released")
        state = await unit.security()
        if boundary == "completed":
            await state.put(NS, "staged", JsonObject({"ready": True}))
            assert (await state.get(NS, "staged")).unpack() == {"ready": True}
            expire("staged write read in transaction")
            await anyio.sleep_forever()
        connection = unit.scope.db
        if db.name == "sqlite":
            driver = (await connection.get_raw_connection()).driver_connection
            await driver.create_function("diagnostic_statement_barrier", 0, sqlite_statement_gate)
            barrier = "WHERE diagnostic_statement_barrier() = 1"
        else:
            barrier = f"FROM (SELECT {LOCK}) AS barrier"
        statement = text(
            "INSERT INTO security_state (tenant,namespace,key,document) "
            f"SELECT :tenant,:namespace,'staged',:value {barrier}"
        )
        raw.append("staged insert dispatched")
        await connection.execute(
            statement, {"tenant": world.ctx.tenant, "namespace": NS, "value": b'{"ready":true}'}
        )
        pytest.fail("Interrupted insert returned to the operation")

    async def healthy(unit):
        await (await unit.security()).put(NS, "healthy", JsonObject({"ready": True}))
        return JsonObject({"written": True})

    async with AsyncExitStack() as cleanup:
        if db.name == "postgres" and boundary == "statement":
            independent = await cleanup.enter_async_context(db.admin.connect())
            await independent.exec_driver_sql("SELECT " + LOCK)
            pg_holder = (await independent.exec_driver_sql("SELECT pg_backend_pid()")).scalar_one()
            held_ready.set()
        if db.name == "postgres" and boundary != "completed":
            watcher = asyncio.create_task(observe_database_wait())
        if db.name == "sqlite" and boundary == "writer":
            watcher = asyncio.create_task(sqlite_writer_release())
            event.listen(db.store.engine.sync_engine, "checkout", configure_trace)
        try:
            with monkeypatch.context() as patch:
                patch.setattr(enforcement, "_operation_budget", observe_budget)
                patch.setattr(service, "enforce", authorized)
                if db.name == "sqlite":
                    patch.setattr(aiosqlite.Connection, "_execute", observed_execute)
                with pytest.raises(OperationTimeout) as timeout:
                    await service.change(
                        world.request(), "admin.role.set", world.tenant, JsonObject({}), staged
                    )
            assert expired, raw
            if watcher is not None:
                await asyncio.wait_for(watcher, BOUND)
        finally:
            armed = False
            native_finished.set()
            if db.name == "sqlite" and boundary == "writer":
                event.remove(db.store.engine.sync_engine, "checkout", configure_trace)
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            await release_external_holder()
    delivered = timeout.value.problem_details()["type"]
    assert delivered == "urn:eaief:problem:operation-timeout"
    note = next(n for n in timeout.value.__notes__ if n.startswith("eaief.policy.change.timeout "))
    phase = json.loads(note.partition(" ")[2])["phase"]
    assert phase == ("writer" if boundary == "writer" else "operation")
    async with transaction(db.store, world.ctx, write=False) as reader:
        assert await (await reader.security()).get(NS, "staged") is None
    assert await world.chain() == before + 1
    start = perf_counter()
    with anyio.fail_after(BOUND):
        result = await service.change(
            world.request(), "admin.role.set", world.tenant, JsonObject({}), healthy
        )
    retry = perf_counter() - start
    assert result.unpack() == {"written": True} and await world.chain() == before + 3
    async with transaction(db.store, world.ctx, write=False) as reader:
        assert (await (await reader.security()).get(NS, "healthy")).unpack() == {"ready": True}
    start = perf_counter()
    with anyio.fail_after(BOUND):
        assert db.store.engine.pool.checkedout() == 0
        await db.store.engine.dispose()
    disposal = perf_counter() - start
    request.node.user_properties.append(
        (
            "administrative_deadline",
            json.dumps(
                {
                    "store": db.name,
                    "boundary": boundary,
                    "raw": raw,
                    "delivered": delivered,
                    "phase": phase,
                    "staged_present": False,
                    "audits_after_failure": 1,
                    "audits_after_retry": 3,
                    "retry_result": result.unpack(),
                    "bound_seconds": BOUND,
                    "retry_seconds": retry,
                    "close_seconds": disposal,
                    "checked_out_before_dispose": 0,
                }
            ),
        )
    )
