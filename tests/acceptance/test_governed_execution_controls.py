"""Observe access, binding, policy changes and ledger settlement at the broker boundary."""

from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from eaief.kernel.errors import MissingRecord, PolicyDenied
from eaief.model import Execution, PolicyDecision, RequestCompensation, Reservation
from eaief.ports import transaction
from eaief.ports.tool_dispatch import ToolOutcomeUnknown
from eaief.services.execution.journal import execution_ref
from tests.integration.test_execution_recovery import reconcile
from tests.integration.test_governed_replay import deny, latest
from tests.policy.examples import make_world
from tests.simulators.actions import SimulatedTool
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio, pytest.mark.ac("WP12-A5")]


async def reservations(world):
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        return await (await unit.repository(Reservation)).list()


async def assert_charges(world, charges):
    rows = await reservations(world)
    assert len(rows) == len(charges)
    assert all(row.state == "settled" and row.amount == 1 and row.basis == "actual" for row in rows)
    assert sorted(row.observed for row in rows) == sorted(charges)


@pytest.mark.case("execution-reads-under-current-authority")
async def test_present_access_for_broker_reads_and_disposition(world, tmp_path):
    s = await scenario(world, tmp_path / "reads", approval=False)
    row = await s.submit()
    ref = execution_ref(row)
    other = await make_world(world.database)
    for read in (s.broker.read, s.broker.disposition):
        with pytest.raises(MissingRecord):
            await read(other.request(), ref)
    for action in ("execution.read", "intent.read"):
        await deny(world, action)
        for read in (s.broker.read, s.broker.disposition):
            with pytest.raises(MissingRecord):
                await read(world.request(), ref)
        await world.install(*s.rules, destinations={s.route.destination.id: "internal"})
        assert await s.broker.read(world.request(), ref) == row
        assert await s.broker.disposition(world.request(), ref) == "verified"


def forbid_read(action, identifier):
    return {
        "id": "withdraw-read",
        "action": action,
        "effect": "forbid",
        "when": [{"attribute": "resource.id", "op": "equals", "value": identifier}],
    }


@pytest.mark.case("assess-exact-intent-revision")
@pytest.mark.parametrize("withdraw", [True, False], ids=["deny", "permit"])
async def test_assessment_reads_the_admitted_revision(world, tmp_path, withdraw):
    s = await scenario(world, tmp_path / "assessment", approval=False)
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="new reading")
    target = s.case.ref("other_registered", intent)
    forbidden = intent.id if withdraw else s.intent.id
    await world.install(
        *s.rules,
        forbid_read("intent.read", forbidden),
        destinations={s.route.destination.id: "internal"},
    )
    command = s.case.execution(intent)
    if withdraw:
        with pytest.raises(MissingRecord):
            await s.broker.assess(world.request(), command)
    else:
        assert (await s.broker.assess(world.request(), command)).target == target

    # The policy selector sees the ID. The recorded decision also names the revision.
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        decisions = await (await unit.repository(PolicyDecision)).list()
    reads = [d for d in decisions if d.action == "intent.read" and d.resource.id == intent.id]
    assert {d.resource for d in reads} == {target}
    expected = "deny" if withdraw else "permit"
    assert all(d.effect == expected for d in reads)


def change_access_after_read(monkeypatch, world, s, original, withdraw):
    """Change policy only after the first authorised read of the original completes."""
    seen = []
    read = s.broker.read
    forbidden = original.id if withdraw else s.case.ex.ids.new("exe")

    async def read_then_change(ctx, target):
        row = await read(ctx, target)
        assert target == original
        monkeypatch.setattr(s.broker, "read", read)
        await world.install(
            *s.rules,
            forbid_read("execution.read", forbidden),
            destinations={s.route.destination.id: "internal"},
        )
        seen.append(target)
        return row

    monkeypatch.setattr(s.broker, "read", read_then_change)
    return seen


async def denied_execution_reads(world):
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        decisions = await (await unit.repository(PolicyDecision)).list()
    return [d.resource for d in decisions if d.action == "execution.read" and d.effect == "deny"]


@pytest.mark.case("queue-rechecks-original-execution")
@pytest.mark.parametrize("withdraw", [True, False], ids=["deny", "permit"])
async def test_correction_queue_requires_the_original_read(world, tmp_path, monkeypatch, withdraw):
    s = await scenario(world, tmp_path / "correction", approval=False)
    original = execution_ref(await s.submit())
    command = s.case.command(
        RequestCompensation,
        execution=original,
        compensation=changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="correction"),
        reason="Restore the reading",
    )
    seen = change_access_after_read(monkeypatch, world, s, original, withdraw)
    if withdraw:
        with pytest.raises(PolicyDenied):
            await s.broker.compensation(world.request(), command, submit=False)
        assert await denied_execution_reads(world) == [original]
        assert await latest(world, "execution-compensation", original.id) is None
    else:
        child = await s.broker.compensation(world.request(), command, submit=False)
        assert child.state == "queued" and child.compensates == original
        link = await latest(world, "execution-compensation", original.id)
        assert link.target == execution_ref(child)
        assert not s.instrument.calls(child.id)
    assert seen == [original]


@pytest.mark.case("disposition-rechecks-execution-after-read")
@pytest.mark.parametrize("withdraw", [True, False], ids=["deny", "permit"])
async def test_disposition_rechecks_access_after_read(world, tmp_path, monkeypatch, withdraw):
    s = await scenario(world, tmp_path / "disposition", approval=False)
    original = execution_ref(s.queued)
    seen = change_access_after_read(monkeypatch, world, s, original, withdraw)
    if withdraw:
        with pytest.raises(MissingRecord):
            await s.broker.disposition(world.request(), original)
        assert await denied_execution_reads(world) == [original]
    else:
        assert await s.broker.disposition(world.request(), original) == "queued"
    assert seen == [original]


@pytest.mark.case("sequential-approval-binding")
async def test_another_target_cannot_consume_an_approved_request(world, tmp_path):
    s = await scenario(world, tmp_path / "approvals")
    for person in s.people[:2]:
        await s.cast_vote(person)
    second = changed(
        s.intent,
        id=s.case.ex.ids.new("act"),
        target=asdict(world.target()),
        idempotency_key="second instrument",
    )
    s.broker.routes[(s.case.cap, second.target)] = s.route
    result = await s.broker.request(world.request(), s.case.execution(second), s.request)
    assert (result.state, result.reason) == ("failed_pre_submit", "approval_invalid")
    assert not s.instrument.calls(result.id)
    assert (
        await s.broker.approvals.current_request(world.request(), s.request)
    ).state == "approved"
    await assert_charges(world, [0])
    original = await s.submit()
    assert original.state == "verified" and len(original.approvals) == 2
    assert s.instrument.calls(original.id) == [("submit",), ("readback",)]
    await assert_charges(world, [0, 1, 1])


@pytest.mark.case("submission-writer-rechecks-after-preparation")
@pytest.mark.parametrize("change", ["destination", "deadline"])
async def test_submission_writer_checks_after_preparation(world, tmp_path, monkeypatch, change):
    s = await scenario(world, tmp_path / "monitor")
    for person in s.people[:2]:
        await s.cast_vote(person)
    enforce = world.service.enforce
    crossed = []

    async def shift(ctx, action, target, **kwargs):
        if action == "tool.submit" and "publish_governed" in kwargs:
            crossed.append(True)
            if change == "destination":
                await world.install(*s.rules, destinations={s.route.destination.id: "public"})
            else:
                world.database.clock.advance(timedelta(seconds=s.route.timeout_seconds))
        return await enforce(ctx, action, target, **kwargs)

    monkeypatch.setattr(world.service, "enforce", shift)
    row = await s.submit()
    assert crossed == [True] and row.state == "failed_pre_submit"
    if change == "destination":
        assert row.reason == "egress_denied"
    assert not s.instrument.calls(row.id)
    assert (
        await s.broker.approvals.current_request(world.request(), s.request)
    ).state == "approved"
    await assert_charges(world, [0])


@pytest.mark.case("unsupported-absence-after-deadline")
async def test_non_authoritative_absence_never_settles(world, tmp_path):
    s = await scenario(world, tmp_path / "meter", mode="no_effect", approval=False)
    s.broker.routes[(s.case.cap, s.intent.target)] = replace(
        s.route, authoritative_absence=False, observation_limit=3
    )
    row = await s.submit()
    world.database.clock.advance(timedelta(seconds=61))
    current = await s.broker.reconcile(world.request(), reconcile(s, row))
    assert current.state == "reconciling"
    assert await latest(world, "execution-receipt", row.id) is None
    assert s.instrument.calls(row.id) == [("submit",), ("readback",), ("status",), ("readback",)]


@pytest.mark.case("unavailable-observation-bound")
async def test_unavailable_observations_stop_exactly_at_limit(world, tmp_path):
    s = await scenario(world, tmp_path / "meter", mode="replay_needed", approval=False)
    row = await s.submit()
    for attempt in range(1, s.route.observation_limit + 1):
        row = await s.broker.reconcile(world.request(), reconcile(s, row))
        assert s.instrument.calls(row.id).count(("readback",)) == attempt
        assert row.state == ("manual" if attempt == s.route.observation_limit else "reconciling")
    before = s.instrument.calls(row.id)
    assert await s.broker.reconcile(world.request(), reconcile(s, row)) == row
    assert s.instrument.calls(row.id) == before
    await assert_charges(world, [1] * len(before))


@pytest.mark.case("known-scope-below-floor")
async def test_single_scope_below_group_floor_has_no_execution(world, tmp_path):
    s = await scenario(world, tmp_path / "meter", approval=False)
    s.broker.routes[(s.case.cap, s.intent.target)] = replace(s.route, minimum_scope="group")
    intent = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="individual value")
    assert intent.scope == "single"
    with pytest.raises(PolicyDenied):
        await s.broker.request(world.request(), s.case.execution(intent))
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.repository(Execution)).list() == (s.queued,)
    assert not await reservations(world)
    s.broker.routes[(s.case.cap, s.intent.target)] = s.route
    assert (await s.submit()).state == "verified"


@pytest.mark.case("reserve-every-exchange")
@pytest.mark.parametrize("operation", ["cancel", "compensate", "replay"])
async def test_each_transfer_has_one_settled_charge(world, tmp_path, operation):
    s = await scenario(
        world,
        tmp_path / "meter",
        approval=False,
        mode={"cancel": "lost_reply", "compensate": "normal", "replay": "replay_needed"}[operation],
        idempotent=operation == "replay",
    )
    observed = []

    async def at_transport(hand):
        records = await reservations(world)
        (held,) = [r for r in records if r.state == "reserved"]
        observed.append((hand.phase, held.id))

    s.instrument.before = at_transport
    row = await s.submit()
    expected = ["submit"]
    if operation == "compensate":
        cmd = s.case.command(
            RequestCompensation,
            execution=execution_ref(row),
            compensation=changed(
                s.intent, id=s.case.ex.ids.new("act"), idempotency_key="correction"
            ),
            reason="Restore the reading",
        )
        child = await s.broker.compensation(world.request(), cmd)
        assert child.state == "verified"
        expected.extend(["readback", "compensate", "readback"])
    elif operation == "cancel":
        await s.broker.cancel(world.request(), execution_ref(row))
        expected.extend(["cancel", "readback"])
    else:
        world.database.clock.advance(timedelta(seconds=61))
        await s.broker.reconcile(world.request(), reconcile(s, row), replay=True)
        expected.extend(["status", "readback", "replay"])
    assert [phase for phase, _ in observed] == expected
    assert len({identifier for _, identifier in observed}) == len(expected)
    await assert_charges(world, [1] * len(expected))


@pytest.mark.case("refused-readback-charge")
async def test_readback_reservation_refused_before_transfer(world, tmp_path):
    s = await scenario(world, tmp_path / "meter", approval=False)
    s.broker.routes[(s.case.cap, s.intent.target)] = replace(
        s.route, charge=type(s.route.charge)(dimension="calls", unit="calls", value=100)
    )
    row = await s.submit()
    assert row.state == "reconciling"
    assert s.instrument.calls(row.id) == [("submit",)]
    (hold,) = await reservations(world)
    assert hold.state == "settled" and hold.observed == 100


@pytest.mark.case("port-redacts-transport-exception-chain")
async def test_handoff_translates_before_the_broker_sees_transport_text(world, tmp_path):
    s = await scenario(world, tmp_path / "meter", approval=False)
    caught = []

    class Inspect(SimulatedTool):
        async def submit(self, context, intent, fence):
            try:
                return await super().submit(context, intent, fence)
            except Exception as exc:
                caught.append(exc)
                raise

    async def failed(hand):
        raise RuntimeError("Synthetic private transport text")

    ref = s.case.ref("adapter", s.case.manifest)
    s.case.registry.configured[ref] = Inspect(s.case.registry.tool(ref).capability, s.instrument)
    s.instrument.before = failed
    row = await s.submit()
    (exc,) = caught
    assert type(exc) is ToolOutcomeUnknown
    assert exc.__cause__ is None and exc.__context__ is None
    assert "private transport" not in str(exc)
    assert row.state == "unknown_effect"
    await assert_charges(world, [1])
