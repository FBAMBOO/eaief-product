"""A fresh governed correction is possible only after definitive evidence of no effect."""

import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import event

from eaief.kernel.canonical import digest
from eaief.kernel.errors import StorageConflict
from eaief.model import (
    ApprovalBinding,
    DecideApproval,
    Execution,
    JsonObject,
    PolicyAuditRecord,
    Receipt,
    RequestApproval,
    RequestCompensation,
)
from eaief.ports import transaction
from eaief.ports.action_storage import action_data
from eaief.ports.tool_dispatch import ToolTargetRefused
from eaief.services.approvals import ApprovalRequests
from eaief.services.capabilities import registry
from eaief.services.capabilities.requests import permission
from eaief.services.execution import broker as execution_broker
from eaief.services.execution.journal import execution_ref
from eaief.services.planning import intents
from tests.integration.test_execution_recovery import reconcile, restart
from tests.oracles.actions import external
from tests.simulators.actions.scenario import action_address, scenario
from tests.storage.examples import changed

pytestmark = [pytest.mark.resilience, pytest.mark.anyio, pytest.mark.ac("WP12-A7")]


def correction(s, original, key):
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key=key)
    return s.case.command(
        RequestCompensation,
        execution=execution_ref(original),
        compensation=intent,
        reason="Correct the observed measurement",
    )


async def approve(world, s, cmd, queued):
    if not s.people:
        return None
    bound = ApprovalBinding(
        intent_digest=action_address(cmd.compensation),
        plan=queued.plan,
        policy_decision=queued.decision,
    )
    ask = s.case.command(RequestApproval, binding=bound, reason="Review this correction")
    request = await ApprovalRequests(world.service).request(world.request(), ask, queued.intent)
    for person in s.people[:2]:
        vote = s.case.command(
            DecideApproval,
            request=request,
            binding_digest=digest(bound.model_dump(mode="json")),
            decision="approved",
            reason="Approve the reviewed correction",
        )
        await s.broker.approvals.decide(world.request(person), vote)
    return request


async def history(world, row):
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        data = await action_data(unit)
        versions = await (await unit.repository(Execution)).history(row.id)
        journal = [await data.get("execution-journal", row.id, v.revision) for v in versions]
        assert versions[-1] == row
        assert all(
            link.target == execution_ref(v) for link, v in zip(journal, versions, strict=True)
        )
        receipt = await data.latest("execution-receipt", row.id)
        return (
            versions,
            journal,
            await (await unit.repository(Receipt)).get(receipt.target) if receipt else None,
        )


async def no_effect(world, s, original, reason):
    cmd = correction(s, original, "initial correction")
    key = cmd.compensation.idempotency_key
    s.instrument.script[key, "compensate"] = "no_effect"
    refusals = []

    async def reply(hand):
        if (
            hand.idempotency_key == key
            and hand.phase == "compensate"
            and reason == "target_refused"
        ):
            evidence = JsonObject({"refusal": "instrument closed"})
            refusals.append(evidence.unpack())
            raise ToolTargetRefused(evidence)

    s.instrument.after = reply
    queued = await s.broker.compensation(world.request(), cmd, submit=False)
    approval = await approve(world, s, cmd, queued)
    row = await s.broker.compensation(world.request(), cmd, approval=approval)
    s.instrument.after = None
    if reason == "no_effect_observed":
        assert row.state == "reconciling"
        world.database.clock.advance(timedelta(seconds=31))
        row = await s.broker.reconcile(world.request(), reconcile(s, row))
        if original.state == "effect_mismatch":
            await s.broker.reconcile(world.request(), reconcile(s, original))
    assert s.instrument.effect_count(row.id) == 0
    _, journal, receipt = await history(world, row)
    if reason == "target_refused":
        assert refusals == [{"refusal": "instrument closed"}]
        assert journal[-1].document.unpack()["detail"] == refusals[0]
        assert receipt is None and s.instrument.calls(row.id) == [("compensate",)]
    else:
        assert not refusals and receipt.comparison == "absent"
        assert receipt.effect_digest == digest({"absent": True})
        assert s.instrument.calls(row.id).count(("readback",)) == 2
    assert (row.state, row.reason) == ("effect_mismatch", reason)
    assert await s.broker.disposition(world.request(), cmd.execution) == "effect_mismatch"
    return cmd, row


def assert_one_correction(s, original, first, second):
    calls, effects = external(s.instrument.path)
    assert [exe for phase, exe, *_ in calls if phase == "compensate"] == [first.id, second.id]
    assert [exe for exe, *_ in effects if exe != original.id] == [second.id]
    assert s.instrument.calls(second.id) == [("compensate",), ("readback",)]


def reuse_related_permits(world, monkeypatch):
    """Reuse the requester's related-record permits on each side of the final restart.

    Reuse skips repeated lookups of the same permit within a phase, so
    test_one_fresh_correction_wins covers lookups inside a writer transaction
    and denials on repetition.
    """
    # The policy and principals are fixed after scenario setup. Do not share between cases.
    permits = {}
    lookups = {
        "execution.read",
        "intent.read",
        "capability.use",
        "observations.record",
        "plan.read",
        "task.read",
        "plan.profile.read",
    }

    async def lookup(policy, ctx, action, target, attributes=None):
        if (
            policy is not world.service
            or attributes is not None
            or action not in lookups
            or ctx != replace(world.ctx, request_id=ctx.request_id)
        ):
            return await permission(policy, ctx, action, target, attributes)
        key = action, target
        if key not in permits:
            decision = await permission(policy, ctx, action, target)
            if decision is None or decision.effect != "permit":
                return decision
            permits[key] = decision
        return permits[key]

    # The callers still check each identity binding and policy revision with require_current.
    for module in (execution_broker, intents, registry):
        monkeypatch.setattr(module, "permission", lookup)
    return permits


@pytest.mark.case("fresh-compensation-after-no-effect")
@pytest.mark.parametrize("reason", ["target_refused", "no_effect_observed"])
@pytest.mark.parametrize("mutable", [False, True], ids=["verified", "mutable"])
async def test_new_correction_after_no_effect(world, tmp_path, reason, mutable, monkeypatch):
    s = await scenario(world, tmp_path / "instrument", approval=not mutable)
    permits = reuse_related_permits(world, monkeypatch)
    for person in s.people[:2]:
        await s.cast_vote(person)
    s.instrument.mode = "different" if mutable else "normal"
    original = await s.submit()
    s.instrument.mode = "normal"
    assert original.state == ("effect_mismatch" if mutable else "verified")
    ref = execution_ref(original)
    old, first = await no_effect(world, s, original, reason)
    previous = await history(world, first)
    parent = await s.broker.read(world.request(), ref)
    assert parent.state == ("manual" if mutable else "verified")
    assert await restart(s).compensation(world.request(), old) == first
    assert await history(world, first) == previous
    fresh = correction(s, original, "new independently reviewed correction")
    queued = await s.broker.compensation(world.request(), fresh, submit=False)
    assert (
        queued.id != first.id
        and queued.intent != first.intent
        and queued.decision != first.decision
    )
    assert queued.idempotency_key != first.idempotency_key
    assert await s.broker.disposition(world.request(), ref) == "queued"
    linked = await s.broker.read(world.request(), ref)
    if mutable:
        assert linked.state == "compensating" and linked.fence > parent.fence
    else:
        assert linked == original
    assert not s.instrument.calls(queued.id)
    approval = await approve(world, s, fresh, queued)
    second = await s.broker.compensation(world.request(), fresh, approval=approval)
    assert_one_correction(s, original, first, second)
    _, _, receipt = await history(world, second)
    assert receipt.execution.id == second.id and receipt.comparison == "match"
    assert second.state == "verified" and second.compensates == ref
    assert second.decision != first.decision and second.id == queued.id
    if s.people:
        assert len(first.approvals) == len(second.approvals) == 2
        assert {vote.id for vote in first.approvals}.isdisjoint(
            vote.id for vote in second.approvals
        )
    permits.clear()
    broker = restart(s)
    final = await broker.read(world.request(), ref)
    if mutable:
        assert final.state == "compensated" and final.fence > linked.fence
    else:
        assert final == original
    assert await broker.compensation(world.request(), old) == first
    assert await broker.reconcile(world.request(), reconcile(s, first), replay=True) == first
    assert await broker.read(world.request(), execution_ref(first)) == first
    assert await history(world, first) == previous
    assert_one_correction(s, original, first, second)
    assert await broker.disposition(world.request(), ref) == "compensated"


async def refused(world, original):
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        return sum(
            row.details.unpack().get("original", {}).get("id") == original.id
            and row.details.unpack().get("operation_outcome") == "refused"
            for row in records
        )


@pytest.mark.case("retain-claim-with-effect-or-uncertainty")
@pytest.mark.parametrize("reason", ["effect_differs", "readback_unavailable"])
async def test_retain_claim(world, tmp_path, reason):
    s = await scenario(world, tmp_path / "instrument", approval=False)
    original = await s.submit()
    cmd = correction(s, original, "first correction")
    if reason == "effect_differs":
        s.instrument.mode = "different"
    else:
        s.instrument.script[cmd.compensation.idempotency_key, "readback"] = "unavailable"
    first = await s.broker.compensation(world.request(), cmd)
    if reason == "readback_unavailable":
        assert first.state == "reconciling"
        with pytest.raises(StorageConflict, match="live compensation"):
            await restart(s).compensation(
                world.request(), correction(s, original, "premature correction")
            )
        assert await refused(world, original) == 1
        first = await s.broker.reconcile(world.request(), reconcile(s, first))
    _, _, receipt = await history(world, first)
    assert s.instrument.effect_count(first.id) == 1
    if reason == "effect_differs":
        assert (
            receipt.comparison == "different" and receipt.effect_digest != receipt.expected_effect
        )
        assert first.state == "effect_mismatch"
    else:
        assert receipt is None and s.instrument.calls(first.id).count(("readback",)) == 2
        assert first.state == "manual"
    assert first.reason == reason
    s.instrument.mode = "normal"
    with pytest.raises(StorageConflict, match="live compensation"):
        await restart(s).compensation(
            world.request(), correction(s, original, "blocked correction")
        )
    assert await refused(world, original) == (2 if reason == "readback_unavailable" else 1)
    assert await s.broker.disposition(world.request(), cmd.execution) == first.state
    assert len(external(s.instrument.path)[1]) == 2


@pytest.mark.case("concurrent-fresh-compensation-after-release")
async def test_one_fresh_correction_wins(world, tmp_path):
    s = await scenario(world, tmp_path / "instrument", approval=False)
    original = await s.submit()
    _, first = await no_effect(world, s, original, "target_refused")
    s.instrument.honor_fence = False
    engine = world.database.store.engine.sync_engine
    connections = set()

    def checked_out(dbapi, *_):
        connections.add(id(dbapi))

    event.listen(engine, "checkout", checked_out)
    try:
        results = await asyncio.gather(
            *(
                restart(s).compensation(world.request(), correction(s, original, key))
                for key in ("north correction", "east correction", "west correction")
            ),
            return_exceptions=True,
        )
    finally:
        event.remove(engine, "checkout", checked_out)
    assert len(connections) >= 2
    assert sum(isinstance(value, StorageConflict) for value in results) == 2, results
    (child,) = [value for value in results if isinstance(value, Execution)]
    assert_one_correction(s, original, first, child)
    assert child.state == "verified" and await refused(world, original) == 2
    assert await s.broker.disposition(world.request(), execution_ref(original)) == "compensated"
    with pytest.raises(StorageConflict, match="live compensation"):
        await restart(s).compensation(world.request(), correction(s, original, "late correction"))
    assert await refused(world, original) == 3
    assert_one_correction(s, original, first, child)
