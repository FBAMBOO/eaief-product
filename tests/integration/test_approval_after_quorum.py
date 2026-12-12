"""Additional decisions and present revocation authority on a satisfied approval request."""

import pytest

from eaief.kernel.errors import PolicyDenied
from eaief.model import PolicyAuditRecord, RevokeApproval
from eaief.ports import transaction
from tests.integration.test_approval_decisions import ballot
from tests.policy.examples import permit

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP12-A4")]


@pytest.mark.case("revocation-with-an-independent-quorum")
async def test_three_votes_and_one_revocation_close_the_request(world):
    case, decisions, request, people, make_vote = await ballot(world)
    votes = []
    for person in people:
        votes.append(await decisions.decide(world.request(person), make_vote()))
    head = await decisions.current_request(world.request(), request)
    assert (head.state, head.revision, head.quorum) == ("approved", 2, 2)
    command = case.command(RevokeApproval, approval=votes[0], reason="Withdraw the measurement")
    await decisions.revoke(world.request(), command)
    assert (await decisions.current_request(world.request(), request)).state == "revoked"
    assert [(await decisions.read(world.request(), ref)).state for ref in votes] == [
        "revoked",
        "approved",
        "approved",
    ]


@pytest.mark.case("read-does-not-authorize-revocation")
async def test_refused_revocation_preserves_vote_and_is_audited(world):
    case, decisions, request, people, make_vote = await ballot(world)
    vote = await decisions.decide(world.request(people[0]), make_vote())
    await world.install(
        permit("*"), {"id": "retain", "action": "approval.revoke", "effect": "forbid"}
    )
    assert (await decisions.read(world.request(), vote)).state == "approved"
    command = case.command(RevokeApproval, approval=vote, reason="Withdraw the measurement")
    with pytest.raises(PolicyDenied):
        await decisions.revoke(world.request(), command)
    assert (await decisions.read(world.request(), vote)).state == "approved"
    assert (await decisions.current_request(world.request(), request)).state == "pending"
    async with transaction(world.database.store, world.ctx, write=False) as reader:
        audits = await (await reader.repository(PolicyAuditRecord)).list()
        assert any(
            entry.action == "approval.revoke" and entry.outcome == "deny" for entry in audits
        )
        assert await (await reader.audit()).verify() > 0
