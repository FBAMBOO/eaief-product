"""Separate untrusted reports from independent evidence, including terminal negative outcomes."""

import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue
from eaief.model import RequestCompensation
from eaief.ports import transaction
from eaief.ports.action_storage import action_data
from eaief.ports.tool_dispatch import ToolAuthorityError
from eaief.services.execution.dispatch import TransferGate
from eaief.services.execution.journal import Point, execution_ref
from tests.integration.test_execution_recovery import reconcile, restart
from tests.simulators.actions import SimulatedTool
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.parametrize(
    "fault", ["different", "no-readback", "bad-output", "gate", "deadline", "cancelled"]
)
async def test_post_submission_uncertainty_and_supported_observations(world, tmp_path, fault):
    s = await scenario(
        world,
        tmp_path / "instrument",
        approval=False,
        operations=("status", "cancel")
        if fault == "no-readback"
        else ("status", "readback", "cancel"),
    )
    ref = s.case.ref("adapter", s.case.manifest)

    class Report(SimulatedTool):
        async def submit(self, ctx, intent, fence):
            if fault == "gate":
                return await super().submit(ctx, intent, fence + 1)
            result = await super().submit(ctx, intent, fence)
            return changed(result, output={"value": 42}) if fault == "bad-output" else result

        async def readback(self, ctx, ref):
            receipt = await super().readback(ctx, ref)
            return (
                changed(receipt, effect_digest=digest("other measurement"))
                if fault == "different"
                else receipt
            )

    s.case.registry.configured[ref] = Report(s.case.registry.tool(ref).capability, s.instrument)

    async def after(hand):
        if hand.phase != "submit":
            return
        if fault == "deadline":
            world.database.clock.advance(timedelta(seconds=s.route.timeout_seconds))
        if fault == "cancelled":
            raise asyncio.CancelledError()

    s.instrument.after = after
    if fault == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await s.submit()
        row = await s.broker.read(world.request(), execution_ref(s.queued))
    else:
        row = await s.submit()
    if fault == "different":
        assert (row.state, row.reason) == ("effect_mismatch", "effect_differs")
    elif fault == "no-readback":
        assert (row.state, row.reason) == ("manual", "readback_unavailable")
    else:
        assert row.state == "unknown_effect"
        if fault == "bad-output":
            assert row.reason == "invalid_result" and row.output is None
        if fault == "gate":
            assert not s.instrument.calls(row.id)
            async with transaction(world.database.store, world.ctx, write=False) as unit:
                entry = await (await action_data(unit)).latest(
                    "execution-point-submit_observed", row.id
                )
                assert entry.document.unpack()["dispatch_error"] == "tool-fence-mismatch"
        world.database.clock.advance(timedelta(seconds=61))
        final = await restart(s).reconcile(world.request(), reconcile(s, row))
        assert final.state == ("effect_mismatch" if fault == "gate" else "verified")
    assert s.instrument.calls(row.id).count(("submit",)) == int(fault != "gate")


async def test_explicit_replay_bound_and_gate_refuses_nonidempotent_revision(world, tmp_path):
    s = await scenario(
        world, tmp_path / "instrument", idempotent=True, mode="replay_needed", approval=False
    )
    route = replace(s.route, observation_limit=6)
    s.broker.routes[(s.case.cap, s.intent.target)] = route
    row = await s.submit()
    world.database.clock.advance(timedelta(seconds=61))
    ctx = world.request()
    assert row.state == "unknown_effect"
    row = await s.broker.reconcile(ctx, reconcile(s, row), replay=True)
    assert s.instrument.calls(row.id).count(("replay",)) == 1
    row = await s.broker.reconcile(world.request(), reconcile(s, row), replay=True)
    assert s.instrument.calls(row.id).count(("replay",)) == 1
    assert row.state == "reconciling"
    async with transaction(world.database.store, ctx, write=False) as unit:
        data = await action_data(unit)
        authorized = await data.latest("execution-point-" + Point.REPLAY_AUTHORIZED.value, row.id)
        assert authorized.sequence == 1
    # Even a broker bug which asks the gate to replay a non-idempotent revision
    # must not reach the transport. A real lease and the same intent are used.
    subject = await s.broker._subject(ctx, row.intent)
    permit = await world.service.enforce(
        ctx, "execution.reconcile", execution_ref(row), bind_identity=True
    )
    async with s.broker.claims.target_claim(subject.claim):
        acquired, lease = await s.broker._lease(ctx, row, subject, permit)
        try:
            marked = await s.broker._record(
                ctx, permit, acquired, lease, Point.REPLAY_AUTHORIZED, acquired.state
            )
            gate = TransferGate(
                world.service,
                ctx,
                lease,
                changed(subject.cap, supports_idempotency=False),
                "replay",
                marked,
                subject.intent,
                world.database.clock.now() + timedelta(seconds=30),
                {},
            )
            calls = s.instrument.calls(row.id)
            with pytest.raises(ToolAuthorityError):
                await gate.dispatch(s.case.registry.tool(subject.cap.adapter))
            assert s.instrument.calls(row.id) == calls
        finally:
            await s.broker._release(ctx, lease)


async def test_no_observed_effect_cannot_be_compensated(world, tmp_path):
    s = await scenario(world, tmp_path / "instrument", mode="refuse", approval=False)
    original = await s.submit()
    cmd = s.case.command(
        RequestCompensation,
        execution=execution_ref(original),
        compensation=changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="correction"),
        reason="Review the instrument",
    )
    with pytest.raises(InvalidValue, match="receipt"):
        await s.broker.compensation(world.request(), cmd)
    assert s.instrument.calls(original.id) == [("submit",)]


@pytest.mark.parametrize("irreversible", [False, True])
async def test_unsupported_compensation_is_manual_and_has_no_child_effect(
    world, tmp_path, irreversible
):
    s = await scenario(
        world,
        tmp_path / "instrument",
        approval=False,
        operations=("readback", "compensate") if irreversible else ("readback",),
        effect="irreversible_write" if irreversible else "reversible_write",
    )
    original = await s.submit()
    assert original.state == "verified"
    cmd = s.case.command(
        RequestCompensation,
        execution=execution_ref(original),
        compensation=changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="correction"),
        reason="Review the instrument",
    )
    assert await s.broker.compensation(world.request(), cmd) == original
    assert await s.broker.disposition(world.request(), execution_ref(original)) == "manual"
    assert s.instrument.calls(original.id) == [("submit",), ("readback",)]


async def test_concurrent_compensations_and_later_duplicate_are_refused_and_audited(
    world, tmp_path
):
    from eaief.kernel.errors import StorageConflict
    from eaief.model import PolicyAuditRecord

    s = await scenario(world, tmp_path / "instrument", approval=False)
    original = await s.submit()

    def correction(key):
        return s.case.command(
            RequestCompensation,
            execution=execution_ref(original),
            compensation=changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key=key),
            reason="Adjust the instrument",
        )

    first, second = await asyncio.gather(
        *(
            s.broker.compensation(world.request(), correction(key))
            for key in ("first correction", "another correction")
        ),
        return_exceptions=True,
    )
    results = [first, second]
    assert sum(isinstance(result, StorageConflict) for result in results) == 1
    (child,) = [result for result in results if not isinstance(result, BaseException)]
    assert child.state == "verified" and s.instrument.effect_count(child.id) == 1
    with pytest.raises(StorageConflict):
        await s.broker.compensation(world.request(), correction("late correction"))
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        assert (
            sum(
                row.details.unpack().get("original", {}).get("id") == original.id
                and row.details.unpack().get("operation_outcome") == "refused"
                for row in records
            )
            == 2
        )


async def test_uncertain_compensation_holds_claim_until_its_own_readback(world, tmp_path):
    from eaief.kernel.errors import StorageConflict

    s = await scenario(world, tmp_path / "instrument", approval=False)
    original = await s.submit()
    ref = execution_ref(original)

    def correct(key):
        return s.case.command(
            RequestCompensation,
            execution=ref,
            compensation=changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key=key),
            reason="Correct a measured sample",
        )

    s.instrument.mode = "lost_reply"
    child = await s.broker.compensation(world.request(), correct("correct sample"))
    assert (
        child.state == "unknown_effect"
        and await s.broker.disposition(world.request(), ref) == "unknown_effect"
    )
    with pytest.raises(StorageConflict):
        await s.broker.compensation(world.request(), correct("second correction"))
    world.database.clock.advance(timedelta(seconds=61))
    recovered = await restart(s).recover(world.request(), 5)
    assert [row.id for row in recovered] == [child.id] and recovered[0].state == "verified"
    assert await s.broker.disposition(world.request(), ref) == "compensated"
    assert await s.broker.read(world.request(), ref) == original
    assert s.instrument.calls(child.id) == [("compensate",), ("status",), ("readback",)]


async def test_mismatch_original_enters_recovery_as_soon_as_child_is_linked(world, tmp_path):
    s = await scenario(world, tmp_path / "instrument", approval=False)
    measured = changed(
        s.intent,
        id=s.case.ex.ids.new("act"),
        idempotency_key="compare measurement",
        expected_effect=digest("expected a different reading"),
    )
    original = await s.broker.request(world.request(), s.case.execution(measured))
    assert original.state == "effect_mismatch"
    ref = execution_ref(original)
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="repair measurement")
    command = s.case.command(
        RequestCompensation,
        execution=ref,
        compensation=intent,
        reason="Correct the recorded measurement",
    )
    child = await s.broker.compensation(world.request(), command, submit=False)
    assert (await restart(s).read(world.request(), ref)).state == "compensating"
    assert not s.instrument.calls(child.id)
    assert (await s.broker.submit(world.request(), execution_ref(child))).state == "verified"
    world.database.clock.advance(timedelta(seconds=61))
    settled = await restart(s).recover(world.request(), 8)
    assert [(item.id, item.state) for item in settled] == [(original.id, "compensated")]
    assert s.instrument.calls(child.id) == [("compensate",), ("readback",)]
