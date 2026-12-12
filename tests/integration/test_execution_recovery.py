"""Fenced execution and independently observed results at restart and takeover boundaries."""

import asyncio
from datetime import timedelta

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.model import ReconcileExecution, RequestCompensation
from eaief.ports import transaction
from eaief.services.execution import ExecutionBroker
from eaief.services.execution.journal import execution_ref
from tests.policy.examples import make_world
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def restart(s):
    return ExecutionBroker(s.case.admission, s.broker.routes, secrets={})


def reconcile(s, row):
    return s.case.command(
        ReconcileExecution, execution=execution_ref(row), reason="Read the independent instrument"
    )


async def test_lost_reply_restarts_with_readback_and_never_repeats_nonidempotent_submit(
    world, tmp_path
):
    s = await scenario(world, tmp_path / "ledger", approval=False, mode="lost_reply")
    initial = await s.submit()
    assert initial.state == "unknown_effect"
    assert s.instrument.calls(initial.id) == [("submit",)]
    world.database.clock.advance(timedelta(seconds=61))
    recovered = await restart(s).recover(world.request(), 10)
    assert len(recovered) == 1 and recovered[0].state == "verified" and not recovered[0].approvals
    assert s.instrument.calls(initial.id) == [("submit",), ("status",), ("readback",)]
    replay = await restart(s).request(world.request(), s.command)
    assert replay == recovered[0]
    assert not await restart(s).recover(world.request(), 10)
    assert s.instrument.calls(initial.id).count(("submit",)) == 1


async def test_blocked_transfer_allows_other_tenant_and_rejects_stale_result(world, tmp_path):
    s = await scenario(world, tmp_path / "first", approval=False)
    other = await make_world(world.database)
    second = await scenario(other, tmp_path / "second", approval=False)
    entered, release = asyncio.Event(), asyncio.Event()

    async def block(payload):
        if payload.phase == "submit":
            entered.set()
            await release.wait()

    s.instrument.after = block
    task = asyncio.create_task(s.submit())
    try:
        await asyncio.wait_for(entered.wait(), 15)
        assert (await second.submit()).state == "verified"
        world.database.clock.advance(timedelta(seconds=61))
        row = await s.broker.read(world.request(), execution_ref(s.queued))
        assert row.state == "submitted"
        with pytest.raises(StorageConflict):
            await restart(s).reconcile(world.request(), reconcile(s, row))
        assert await s.broker.read(world.request(), execution_ref(row)) == row
        assert s.instrument.calls(row.id) == [("submit",)]
        release.set()
        with pytest.raises(StorageConflict):
            await task
        final = await restart(s).reconcile(world.request(), reconcile(s, row))
        assert final.state == "verified"
        assert s.instrument.calls(row.id) == [("submit",), ("status",), ("readback",)]
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_cancel_before_dispatch_and_idempotent_request_race(world, tmp_path):
    s = await scenario(world, tmp_path / "cancel", approval=False)
    cancelled = await s.broker.cancel(world.request(), execution_ref(s.queued))
    assert cancelled.state == "cancelled_before_submit" and not s.instrument.calls(cancelled.id)
    assert (await s.submit()) == cancelled


async def test_many_brokers_return_one_execution_one_call_one_effect(world, tmp_path):
    s = await scenario(world, tmp_path / "duplicates", approval=False)
    # Compete on the same unadmitted intent. The target does not fence or deduplicate.
    s.instrument.honor_fence = False
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="another reading")
    rows = await asyncio.gather(
        *(restart(s).request(world.request(), s.case.execution(intent)) for _ in range(5))
    )
    assert len({item.id for item in rows}) == 1
    head = await s.broker.read(world.request(), execution_ref(rows[0]))
    assert head.state == "verified"
    assert s.instrument.calls(head.id) == [("submit",), ("readback",)]


async def test_authoritative_absence_waits_for_deadline_and_refusal_has_no_absence_receipt(
    world, tmp_path
):
    s = await scenario(world, tmp_path / "absence", approval=False, mode="no_effect")
    row = await s.submit()
    assert row.state == "reconciling"
    world.database.clock.advance(timedelta(seconds=31))
    absent = await s.broker.reconcile(world.request(), reconcile(s, row))
    assert (absent.state, absent.reason) == ("effect_mismatch", "no_effect_observed")
    assert s.instrument.calls(row.id).count(("submit",)) == 1
    s.instrument.mode = "refuse"
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="refused reading")
    refused = await s.broker.request(world.request(), s.case.execution(intent))
    assert (refused.state, refused.reason) == ("effect_mismatch", "target_refused")
    from eaief.ports.action_storage import action_data

    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await action_data(unit)).latest("execution-receipt", refused.id) is None


async def test_verified_original_and_separate_compensation_have_matching_observations(
    world, tmp_path
):
    s = await scenario(world, tmp_path / "correction", approval=False)
    original = await s.submit()
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="corrected reading")
    command = s.case.command(
        RequestCompensation,
        execution=execution_ref(original),
        compensation=intent,
        reason="Correct the observation",
    )
    child = await s.broker.compensation(world.request(), command)
    assert child.state == "verified" and child.compensates == execution_ref(original)
    assert (await s.broker.read(world.request(), execution_ref(original))) == original
    assert await s.broker.disposition(world.request(), execution_ref(original)) == "compensated"
    assert s.instrument.calls(child.id) == [("compensate",), ("readback",)]
    assert await s.broker.compensation(world.request(), command) == child


async def test_broker_recovery_lookup_is_tenant_isolated_and_indexed(world, tmp_path):
    import json

    from sqlalchemy import text

    other = await make_world(world.database)
    first = await scenario(world, tmp_path / "first-tenant", approval=False, mode="lost_reply")
    second = await scenario(other, tmp_path / "second-tenant", approval=False, mode="lost_reply")
    left, right = await first.submit(), await second.submit()
    world.database.clock.advance(timedelta(seconds=61))
    sql = (
        "SELECT execution FROM action_recovery WHERE tenant=:tenant AND state=:state "
        "AND lease_expires<=:end ORDER BY lease_expires, execution LIMIT 1"
    )
    args = {
        "tenant": world.ctx.tenant,
        "state": "unknown_effect",
        "end": int(world.database.clock.now().timestamp() * 1_000_000),
    }
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert (await unit.scope.db.execute(text(sql), args)).scalars().all() == [left.id]
        prefix = (
            "EXPLAIN QUERY PLAN " if world.database.name == "sqlite" else "EXPLAIN (FORMAT JSON) "
        )
        rows = (await unit.scope.db.execute(text(prefix + sql), args)).all()
        plan = json.dumps([list(r) for r in rows])
        assert "INDEX" in plan.upper() and "SEQ SCAN" not in plan.upper(), plan
        print(world.database.name, plan)
    result = await restart(first).recover(world.request(), 2)
    assert [r.id for r in result] == [left.id] and result[0].state == "verified"
    assert second.instrument.calls(right.id) == [("submit",)]
    assert (
        await second.broker.read(other.request(), execution_ref(right))
    ).state == "unknown_effect"


async def test_request_identifier_cannot_submit_two_queued_executions(world, tmp_path):
    s = await scenario(world, tmp_path / "requests", approval=False)
    second = await s.broker.queue(
        world.request(),
        s.case.execution(
            changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="separate observation")
        ),
    )
    ctx = world.request()
    first = await s.broker.submit(ctx, execution_ref(s.queued))
    assert first.state == "verified"
    with pytest.raises(StorageConflict):
        await s.broker.submit(ctx, execution_ref(second))
    assert not s.instrument.calls(second.id)
    assert (await s.broker.submit(world.request(), execution_ref(second))).state == "verified"
