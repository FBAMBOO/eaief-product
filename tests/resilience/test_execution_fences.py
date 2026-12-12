"""Old holders must fail both before authorization and at the transport boundary."""

from dataclasses import replace
from datetime import timedelta

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.ports.tool_dispatch import ToolAuthorityError, ToolFenceMismatch
from eaief.services.execution.dispatch import TransferGate
from eaief.services.execution.journal import Point, execution_ref
from tests.integration.test_execution_recovery import restart
from tests.integration.test_governed_replay import latest
from tests.simulators.actions.scenario import scenario

pytestmark = [pytest.mark.resilience, pytest.mark.anyio]


async def holder(world, broker, target):
    ctx = world.request()
    row = await broker.read(ctx, target)
    subject = await broker._subject(ctx, row.intent)
    permit = await world.service.enforce(ctx, "execution.reconcile", target, bind_identity=True)
    row, lease = await broker._lease(ctx, row, subject, permit)
    return row, lease


async def test_pre_submit_takeover_blocks_old_authorization(world, tmp_path):
    s = await scenario(world, tmp_path / "meter", approval=False)
    ctx = world.request()
    target = execution_ref(s.queued)
    subject = await s.broker._subject(ctx, s.queued.intent)
    permit = await world.service.enforce(
        ctx, "tool.submit", s.queued.intent, submission=subject.risk, bind_identity=True
    )
    # Resume the interrupted continuation after its physical claim has gone away.
    async with s.broker.claims.target_claim(subject.claim):
        old, expired = await s.broker._lease(ctx, s.queued, subject, permit)
    world.database.clock.advance(timedelta(seconds=61))
    fresh = restart(s)
    async with fresh.claims.target_claim(subject.claim):
        current, lease = await holder(world, fresh, target)
        assert lease.fence > expired.fence
        with pytest.raises(StorageConflict):
            await s.broker._submit_owned(ctx, old, subject, expired, permit, None)
        assert await latest(world, "execution-point-submit_authorized", old.id) is None
        assert await fresh.read(world.request(), target) == current
        assert not s.instrument.calls(old.id)
        await fresh._release(world.request(), lease)
    assert (await fresh.submit(world.request(), target)).state == "verified"


@pytest.mark.parametrize("takeover", [False, True])
async def test_stale_authorized_holder_cannot_transfer(world, tmp_path, monkeypatch, takeover):
    s = await scenario(world, tmp_path / "meter", approval=False)
    s.broker.routes[(s.case.cap, s.intent.target)] = replace(s.route, lease_seconds=5)
    pending = []

    async def suspend(ctx, subject, row, lease, decision, phase, call, deadline):
        pending.append(
            (
                TransferGate(
                    world.service,
                    ctx,
                    lease,
                    subject.cap,
                    phase,
                    row,
                    subject.intent,
                    deadline,
                    call.secrets,
                ),
                call.tool,
            )
        )
        return row

    monkeypatch.setattr(s.broker, "_send", suspend)
    submitted = await s.submit()
    assert submitted.state == "submitted"
    gate, tool = pending[0]
    target = execution_ref(submitted)
    world.database.clock.advance(timedelta(seconds=6))
    assert world.database.clock.now() < gate.payload.deadline
    fresh = restart(s)
    if takeover:
        newer, lease = await holder(world, fresh, target)
        assert newer.fence == lease.fence > submitted.fence
    marker = await latest(world, "execution-journal", submitted.id)
    with pytest.raises(ToolFenceMismatch):
        await gate.dispatch(tool)
    assert await latest(world, "execution-journal", submitted.id) == marker
    assert not s.instrument.calls(submitted.id)
    world.database.clock.advance(timedelta(seconds=61))
    (recovered,) = await fresh.recover(world.request(), 3)
    assert (recovered.state, recovered.reason) == ("effect_mismatch", "no_effect_observed")
    assert s.instrument.calls(submitted.id) == [("status",), ("readback",)]


async def test_live_fence_does_not_authorize_the_wrong_journal_phase(world, tmp_path):
    s = await scenario(world, tmp_path / "meter", approval=False)
    ctx = world.request()
    subject = await s.broker._subject(ctx, s.queued.intent)
    target = execution_ref(s.queued)
    async with s.broker.claims.target_claim(subject.claim):
        row, lease = await holder(world, s.broker, target)
        marker = await latest(world, "execution-journal", row.id)
        assert marker.document.unpack()["point"] == Point.LEASE_ACQUIRED
        gate = TransferGate(
            world.service,
            ctx,
            lease,
            subject.cap,
            "submit",
            row,
            subject.intent,
            world.database.clock.now() + timedelta(seconds=25),
            {},
        )
        with pytest.raises(ToolAuthorityError):
            await gate.dispatch(s.case.registry.tool(subject.cap.adapter))
        assert not s.instrument.calls(row.id)
        await s.broker._release(ctx, lease)
    assert (await s.submit()).state == "verified"
