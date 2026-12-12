"""Distinguish target timing, current approval and consumption from the service report."""

from datetime import timedelta

import pytest

from eaief.kernel.errors import InvalidValue
from eaief.model import ActionIntent, PolicyDecision
from eaief.ports import transaction
from eaief.ports.action_storage import action_data
from eaief.services.policy.risk import SubmissionRisk
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_target_sees_durable_authorization(world, tmp_path):
    s = await scenario(world, tmp_path / "boundary", approval=False)
    seen = []

    async def witness(hand):
        # A normal PostgreSQL reader waits on the tenant writer. A separate
        # snapshot observes the last commit even if the transfer is too early.
        reader = await world.database.store._begin(world.ctx, write=False, snapshot=True)
        try:
            marker = await (await action_data(reader)).latest(
                "execution-journal", hand.execution.id
            )
        finally:
            await reader.rollback()
        seen.append(
            (
                hand.phase,
                marker.document.unpack()["point"],
                marker.sequence == hand.execution.revision,
            )
        )

    s.instrument.before = witness
    row = await s.submit()
    assert seen == [
        ("submit", "submit_authorized", True),
        ("readback", "readback_authorized", True),
    ]
    assert row.state == "verified" and s.instrument.effect_count(row.id) == 1


async def test_consumption_cannot_repeat(world, tmp_path):
    s = await scenario(world, tmp_path / "boundary")
    for person in s.people[:2]:
        await s.cast_vote(person)
    row = await s.submit()
    assert row.state == "verified" and len(row.approvals) == 2
    async with transaction(world.database.store, world.ctx) as unit:
        intent = await (await unit.repository(ActionIntent)).get(row.intent)
        decision = await (await unit.repository(PolicyDecision)).get(row.decision)
        with pytest.raises(InvalidValue, match="cannot authorize"):
            await s.broker.approvals.consume(unit, world.ctx, s.request, intent, decision)
    assert s.instrument.effect_count(row.id) == 1


async def test_repeat_voter_never_completes_quorum(world, tmp_path):
    s = await scenario(world, tmp_path / "boundary")
    a = await s.cast_vote(s.people[0])
    assert await s.cast_vote(s.people[0]) == a
    assert (await s.broker.approvals.current_request(world.request(), s.request)).state == "pending"
    await s.cast_vote(s.people[1])
    assert (await s.submit()).state == "verified"


async def test_risk_uses_the_registered_effect_before_description(world, tmp_path, monkeypatch):
    s = await scenario(world, tmp_path / "boundary", approval=False, effect="irreversible_write")
    tool = s.case.registry.tool(s.case.ref("adapter", s.case.manifest))
    tool.capability = changed(tool.capability, effect="none")
    seen = []
    evaluate = SubmissionRisk.evaluate

    def capture(self, lattice):
        result = evaluate(self, lattice)
        seen.append((self.effect, result[0].unpack()["risk"]))
        return result

    monkeypatch.setattr(SubmissionRisk, "evaluate", capture)
    row = await s.submit()
    assert seen and set(seen) == {("irreversible_write", "critical")}
    assert row.reason == "descriptor_mismatch" and not s.instrument.calls(row.id)


async def test_caller_time_cannot_extend_a_ballot(world, tmp_path):
    s = await scenario(world, tmp_path / "boundary")
    first = await s.cast_vote(s.people[0])
    command = s.vote()
    world.database.clock.advance(timedelta(hours=1))
    with pytest.raises(InvalidValue, match="expired"):
        await s.broker.approvals.decide(world.request(s.people[1]), command)
    assert (
        first
        and (await s.broker.approvals.current_request(world.request(), s.request)).state
        == "expired"
    )
