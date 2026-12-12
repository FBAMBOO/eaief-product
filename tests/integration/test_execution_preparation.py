"""Failures before submission leave the request and independent target observable."""

import asyncio
from dataclasses import replace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage import SQLStore
from eaief.kernel.errors import InvalidValue, StorageBusy, StorageConflict, StorageError
from eaief.ports.action_storage import TargetClaimBusy
from eaief.services.execution.journal import execution_ref
from tests.integration.test_governed_replay import latest
from tests.policy.examples import make_world
from tests.simulators.actions.scenario import scenario

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize("error", [StorageBusy, StorageConflict, StorageError])
async def test_reservation_store_failure_is_retryable(world, tmp_path, monkeypatch, error):
    s = await scenario(world, tmp_path / "instrument")
    for person in s.people[:2]:
        await s.cast_vote(person)

    async def fail(*args, **kwargs):
        raise error("Synthetic reservation failure")

    with monkeypatch.context() as patch:
        patch.setattr(s.broker.budgets, "reserve", fail)
        with pytest.raises(error, match="Synthetic reservation failure"):
            await s.submit()
    row = await s.broker.read(world.request(), execution_ref(s.queued))
    assert row.state == "queued" and not s.instrument.calls(row.id)
    assert (
        await s.broker.approvals.current_request(world.request(), s.request)
    ).state == "approved"
    assert not await latest(world, "execution-point-pre_submit_stopped", row.id)
    result = await s.submit()
    assert result.state == "verified"
    assert s.instrument.calls(row.id) == [("submit",), ("readback",)]


@pytest.mark.parametrize("choice", ["approved", "rejected"])
async def test_nonveto_vote_racing_consumption_preserves_submission(world, tmp_path, choice):
    s = await scenario(world, tmp_path / "instrument", veto=False)
    for person in s.people[:2]:
        await s.cast_vote(person)
    vote, result = await asyncio.gather(
        s.cast_vote(s.people[2], choice), s.submit(), return_exceptions=True
    )
    assert result.state == "verified"
    assert s.instrument.calls(result.id) == [("submit",), ("readback",)]
    assert (
        await s.broker.approvals.current_request(world.request(), s.request)
    ).state == "consumed"
    if isinstance(vote, InvalidValue):
        assert len(result.approvals) == 2
    else:
        assert (await s.broker.approvals.read(world.request(), vote)).state == (
            "consumed" if choice == "approved" else "rejected"
        )
        assert len(result.approvals) == (3 if choice == "approved" else 2)


@pytest.mark.postgres
async def test_blocked_claim_does_not_exhaust_the_application_pool(pg_database, tmp_path):
    # Use the migrated test schema and the same unprivileged role, with one pool slot.
    async with pg_database.store.engine.connect() as con:
        namespace = (await con.exec_driver_sql("SELECT current_schema()")).scalar_one()
    engine = create_async_engine(
        pg_database.store.engine.url,
        connect_args={"server_settings": {"search_path": namespace}},
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.5,
    )
    db = replace(pg_database, store=SQLStore(engine, pg_database.clock))
    released, entered = asyncio.Event(), asyncio.Event()

    async def block(hand):
        if hand.phase == "submit":
            entered.set()
            await released.wait()

    try:
        first = await scenario(await make_world(db), tmp_path / "first", approval=False)
        second = await scenario(await make_world(db), tmp_path / "second", approval=False)
        first.instrument.after = block
        task = asyncio.create_task(first.submit())
        try:
            await asyncio.wait_for(entered.wait(), 12)
            assert (await second.submit()).state == "verified"
            assert not task.done()
        finally:
            released.set()
            assert (await task).state == "verified"
        assert first.instrument.effect_count(first.queued.id) == 1
        assert second.instrument.effect_count(second.queued.id) == 1
    finally:
        await engine.dispose()


@pytest.mark.postgres
async def test_claim_capacity_is_separate_and_reusable(pg_database):
    store = SQLStore(pg_database.store.engine, pg_database.clock, claim_capacity=1)
    async with store.target_claim("first target"):
        with pytest.raises(TargetClaimBusy):
            async with store.target_claim("independent target"):
                pytest.fail("A second claim bypassed the session bound.")
        async with store.engine.connect() as connection:
            assert (await connection.exec_driver_sql("SELECT 1")).scalar_one() == 1
    async with store.target_claim("independent target"):
        pass
