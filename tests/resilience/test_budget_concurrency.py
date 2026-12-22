"""Competing public calls on independent application connections, with no timing sleeps."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from random import Random

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.errors import BudgetRefused
from eaief.model import Reservation
from eaief.ports import transaction
from eaief.services.budget import BudgetLedger
from eaief.services.policy import Enforcement
from tests.integration.test_budget_ledger import (
    STAGE,
    definition,
    expiry,
    figures,
    observation,
    quantity,
)
from tests.oracles.budget import Wallet
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.resilience,
    pytest.mark.anyio,
    pytest.mark.ac("AC-07"),
    pytest.mark.case("T-AC07-R"),
]


@asynccontextmanager
async def independent_ledgers(world, count):
    """Pin one single-connection pool to each entrant, including its enforcement transactions."""
    db = world.database
    args = {}
    if db.name == "postgres":
        async with db.store.engine.connect() as conn:
            args["server_settings"] = {
                "search_path": await conn.scalar(text("select current_schema()"))
            }
    async with AsyncExitStack() as cleanup:
        pairs = []

        async def open_one():
            engine = (
                database_engine(db.store.engine.url, timeout_ms=35000)
                if db.name == "sqlite"
                else create_async_engine(
                    db.store.engine.url, connect_args=args, pool_size=1, max_overflow=0
                )
            )
            cleanup.push_async_callback(engine.dispose)
            async with engine.connect() as conn:
                if db.name == "postgres":
                    physical = await conn.scalar(text("select pg_backend_pid()"))
                else:
                    physical = id((await conn.get_raw_connection()).driver_connection)
            service = Enforcement(
                SQLStore(engine, db.clock, timeout_ms=35000),
                db.clock,
                world.service.engine,
                timeout=45,
            )
            return physical, BudgetLedger(service)

        pairs = await asyncio.gather(*(open_one() for _ in range(count)))
        assert len({p for p, _ in pairs}) == count
        yield [ledger for _, ledger in pairs]


@pytest.mark.parametrize(
    "schedule_seed",
    [
        3101,
        pytest.param(3102, marks=pytest.mark.proof),
        pytest.param(3103, marks=pytest.mark.proof),
    ],
)
@pytest.mark.parametrize("shared", [False, True], ids=["one-task", "shared-tenant"])
async def test_fifty_concurrent_reservations(world, shared, schedule_seed):
    await world.install(permit("budget.*"))
    ledger = BudgetLedger(world.service)
    tasks = [world.target("task", "tsk") for _ in range(50 if shared else 1)]
    item = definition(world, tasks[0], "tenant" if shared else "task", 11)
    await ledger.configure(world.request(), item)
    end = expiry(world)
    order = list(range(50))
    rng = Random(schedule_seed)
    rng.shuffle(order)
    # Every entrant needs one unit. A second seed permutation changes barrier arrival order.
    gate = asyncio.Barrier(50)
    async with independent_ledgers(world, 50) as clients:

        async def attempt(index):
            await gate.wait()
            try:
                (receipt,) = await clients[index].reserve(
                    world.request(), tasks[index % len(tasks)], STAGE, (quantity(1),), end
                )
                return receipt.id
            except BudgetRefused as refused:
                assert (refused.level, refused.dimension) == (item.level, "calls")
                return None

        results = await asyncio.gather(*(attempt(i) for i in order))
    grants = {r for r in results if r is not None}
    refusals = results.count(None)
    assert len(grants) == 11 and len(grants) + refusals == 50
    # Equal unit requests arrive before any hold expires. Order does not
    # influence the total accepted count or the recomputed balance.
    wallet = Wallet(11)
    expected = sum(wallet.reserve(1, 0, 1) for _ in order)
    assert (len(grants), refusals) == (expected, 50 - expected)
    assert await figures(ledger, world, item) == wallet.balance()
    assert await figures(ledger, world, item) == (11, 0, False)
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        persisted = await (await unit.repository(Reservation)).list()
        assert {r.id for r in persisted} == grants
    print(
        f"stress backend={world.database.name} seed={schedule_seed} scope={item.level} connections=50 grants={len(grants)} refusals={refusals} held=11"
    )


@pytest.mark.parametrize("settle", [False, True], ids=["expire-expire", "settle-expire"])
async def test_concurrent_terminal_operations_release_exactly_once(world, settle):
    await world.install(permit("budget.*"))
    ledger = BudgetLedger(world.service)
    task = world.target("task", "tsk")
    item = definition(world, task, "tenant", 5)
    await ledger.configure(world.request(), item)
    (hold,) = await ledger.reserve(world.request(), task, STAGE, (quantity(5),), expiry(world))
    world.database.clock.advance(timedelta(seconds=5))
    gate = asyncio.Barrier(6)
    async with independent_ledgers(world, 6) as clients:

        async def finish(i):
            await gate.wait()
            if settle and i == 0:
                return await clients[i].settle(world.request(), task, hold.id, observation(3))
            return await clients[i].expire(world.request(), task, hold.id)

        await asyncio.gather(*(finish(i) for i in range(6)))
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        history = await (await unit.repository(Reservation)).history(hold.id)
    assert [r.state for r in history] == (
        ["reserved", "expired", "settled"] if settle else ["reserved", "expired"]
    )
    assert await figures(ledger, world, item) == (0, 3 if settle else 0, False)
    print(
        f"race backend={world.database.name} settle={settle} connections=6 release_revisions=1 spend={3 if settle else 0}"
    )


async def test_limit_change_races_fifty_reservations(world):
    from sqlalchemy import select

    from eaief.adapters.storage.schema import outbox
    from eaief.model import Event
    from tests.integration.test_budget_revisions import revised
    from tests.oracles.budget import check_revision_admissions

    await world.install(permit("budget.*"), permit("admin.budget.change", id="revise-budget"))
    ledger = BudgetLedger(world.service)
    task = world.target("task", "tsk")
    b = definition(world, task, "tenant", 7)
    await ledger.configure(world.request(), b)
    gate = asyncio.Barrier(51)
    order = list(range(51))
    Random(9903).shuffle(order)
    async with independent_ledgers(world, 51) as clients:

        async def contender(i):
            await gate.wait()
            if i == 50:
                await clients[i].change(world.request(), revised(b, limit=19))
                return None
            try:
                return (
                    await clients[i].reserve(
                        world.request(), task, STAGE, (quantity(1),), expiry(world)
                    )
                )[0]
            except BudgetRefused:
                return None

        results = await asyncio.gather(*(contender(i) for i in order))
    grants = {h.id: h.budget.revision for h in results if h is not None}
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        raw = await unit.scope.db.scalars(
            select(outbox.c.wire).where(outbox.c.subject == b.id).order_by(outbox.c.sequence)
        )
        events = [Event.model_validate_json(x).data for x in raw]
    entries = [
        (e.reason, e.record.revision, grants[e.evidence[0].id] if e.reason == "reserved" else None)
        for e in events
    ]
    assert check_revision_admissions(entries, 7, 19) == len(grants)
    assert 7 <= len(grants) <= 19
    assert await figures(ledger, world, b) == (len(grants), 0, False)
    print(
        f"revision race backend={world.database.name} seed=9903 connections=51 applicants=50 grants={len(grants)} refusals={50 - len(grants)} revision1={sum(v == 1 for v in grants.values())} revision2={sum(v == 2 for v in grants.values())}"
    )
