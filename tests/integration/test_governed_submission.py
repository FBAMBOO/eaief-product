"""Exercise the request head, recorded votes and external target independently."""

import asyncio
from dataclasses import asdict

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, StorageConflict
from eaief.model import PolicyAuditRecord
from eaief.ports import transaction
from eaief.ports.action_storage import action_data
from eaief.services.execution.journal import execution_ref
from tests.simulators.actions.scenario import scenario

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP12-A4")]


async def audits(world, action):
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        rows = await (await unit.repository(PolicyAuditRecord)).list()
        return [row.details.unpack() for row in rows if row.action == action]


@pytest.mark.case("post-quorum-veto-and-nonveto")
@pytest.mark.parametrize("veto", [True, False])
async def test_policy_controls_post_quorum_rejection_and_real_submission(world, tmp_path, veto):
    s = await scenario(world, tmp_path / "readings.sqlite", veto=veto)
    decisions = s.broker.approvals
    affirmative = [await s.cast_vote(person) for person in s.people[:2]]
    final_vote = await s.cast_vote(s.people[2], "rejected")
    assert (await decisions.read(world.request(), final_vote)).state == "rejected"
    head = await decisions.current_request(world.request(), s.request)
    assert head.state == ("revoked" if veto else "approved")
    if veto:
        async with transaction(world.database.store, world.ctx, write=False) as unit:
            link = await (await action_data(unit)).latest("approval-request-head", s.request.id)
        cause = {"vote": asdict(final_vote), "approval_policy_digest": digest(s.policy.unpack())}
        assert link.document.unpack() == cause
        assert any(entry.get("cause") == cause for entry in await audits(world, "approval.decide"))
    result = await s.submit()
    if veto:
        assert (result.state, result.reason, result.approvals) == (
            "failed_pre_submit",
            "approval_invalid",
            (),
        )
        assert s.instrument.calls(result.id) == []
        assert all(
            v == "approved"
            for v in [(await decisions.read(world.request(), ref)).state for ref in affirmative]
        )
    else:
        assert result.state == "verified"
        assert s.instrument.calls(result.id) == [("submit",), ("readback",)]
        assert (
            len(result.approvals) == 2
            and (await decisions.current_request(world.request(), s.request)).state == "consumed"
        )


@pytest.mark.case("consumed-request-refuses-late-vote")
async def test_rejection_after_consumption_is_audited_and_has_no_effect(world, tmp_path):
    s = await scenario(world, tmp_path / "readings.sqlite")
    for person in s.people[:2]:
        await s.cast_vote(person)
    result = await s.submit()
    assert result.state == "verified"
    with pytest.raises(InvalidValue, match="closed"):
        await s.cast_vote(s.people[2], "rejected")
    assert (await audits(world, "approval.decide"))[-1]["operation_outcome"] == "refused"
    assert await s.broker.read(world.request(), execution_ref(result)) == result
    assert s.instrument.calls(result.id) == [("submit",), ("readback",)]
    for ref in result.approvals:
        assert (await s.broker.approvals.read(world.request(), ref)).state == "consumed"


@pytest.mark.case("veto-races-with-submission")
async def test_veto_and_submission_have_one_serial_order(world, tmp_path):
    s = await scenario(world, tmp_path / "readings.sqlite")
    for person in s.people[:2]:
        await s.cast_vote(person)
    vote, result = await asyncio.gather(
        s.cast_vote(s.people[2], "rejected"), s.submit(), return_exceptions=True
    )
    head = await s.broker.approvals.current_request(world.request(), s.request)
    if head.state == "consumed":
        assert (
            isinstance(vote, InvalidValue)
            and result.state == "verified"
            and len(result.approvals) == 2
        )
        assert s.instrument.calls(result.id) == [("submit",), ("readback",)]
    else:
        assert (
            head.state == "revoked"
            and (await s.broker.approvals.read(world.request(), vote)).state == "rejected"
        )
        assert (
            result.state == "failed_pre_submit"
            and result.approvals == ()
            and s.instrument.calls(result.id) == []
        )


@pytest.mark.case("four-invalid-post-quorum-rejections")
async def test_wrong_rejectors_and_bindings_are_each_refused_after_quorum(world, tmp_path):
    s = await scenario(world, tmp_path / "readings.sqlite")
    for person in s.people[:2]:
        await s.cast_vote(person)
    outsider = await world.identity.create_principal(
        world.request(), world.target(prefix="pri"), "Dana"
    )
    visitor = await world.authenticate((await world.issue_key(world.request(), outsider)).take())
    for principal, cmd, error in [
        (world.ctx, s.vote("rejected"), InvalidValue),
        (visitor, s.vote("rejected"), InvalidValue),
        (s.people[2], s.vote("rejected", digest("other reading")), InvalidValue),
        (s.people[0], s.vote("rejected"), StorageConflict),
    ]:
        before = len(await audits(world, "approval.decide"))
        with pytest.raises(error):
            await s.broker.approvals.decide(world.request(principal), cmd)
        history = await audits(world, "approval.decide")
        assert len(history) == before + 1 and history[-1]["operation_outcome"] == "refused"
    assert (
        await s.broker.approvals.current_request(world.request(), s.request)
    ).state == "approved"
