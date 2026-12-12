"""Exercise authenticated voting and revocation through the public application services."""

from datetime import timedelta

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.model import (
    Approval,
    ApprovalBinding,
    DecideApproval,
    JsonObject,
    PolicyAuditRecord,
    RequestApproval,
    RevokeApproval,
)
from eaief.model.policy import reference
from eaief.ports import transaction
from eaief.services.approvals import ApprovalDecisions, ApprovalPolicies, ApprovalRequests
from eaief.services.planning import action_digest
from tests.governed_actions import validated
from tests.policy.examples import permit

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP12-A4")]


async def ballot(world, *, rejection_ends=False):
    case = await validated(world)
    people = []
    for name in ("Lee", "Robin", "Sam"):
        person = await world.identity.create_principal(
            world.request(), world.target(prefix="pri"), name
        )
        key = await world.issue_key(world.request(), person)
        people.append(await world.authenticate(key.take()))
    intent = case.intent()
    subject = await case.admission.admit(world.request(), case.execution(intent))
    policy = dict(
        eligible_principals=[x.principal for x in people],
        quorum=2,
        lifetime_seconds=3600,
        separation_of_duties="exclude_requester",
        rejection_ends_request=rejection_ends,
        reapprove_on_resume=True,
    )
    required = "approval." + digest(policy).removeprefix("sha256:")
    await world.install(
        permit("*"),
        permit("admin.approval.policy.install", id="install"),
        permit("tool.submit", id="submit", obligations=[required]),
    )
    await ApprovalPolicies(world.service).install(world.request(), JsonObject(policy))
    decision = await world.service.enforce(
        world.request(), "tool.submit", subject, supported=frozenset({required}), bind_identity=True
    )
    binding = ApprovalBinding(
        intent_digest=action_digest(intent), plan=intent.plan, policy_decision=reference(decision)
    )
    ask = case.command(RequestApproval, binding=binding, reason="Review a synthetic measurement")
    request = await ApprovalRequests(world.service).request(world.request(), ask, subject)

    def vote(choice="approved", address=None):
        return case.command(
            DecideApproval,
            request=request,
            binding_digest=address or digest(binding.model_dump(mode="json")),
            decision=choice,
            reason="Reviewed the reading",
        )

    return case, ApprovalDecisions(world.service), request, people, vote


@pytest.mark.case("distinct-bound-votes-replay-and-revocation")
async def test_two_of_three_excludes_self_and_duplicate_and_rechecks_access(world):
    case, service, request, people, vote = await ballot(world)
    with pytest.raises(InvalidValue, match="eligible"):
        await service.decide(world.request(), vote())
    outsider = await world.identity.create_principal(
        world.request(), world.target(prefix="pri"), "Drew"
    )
    key = await world.issue_key(world.request(), outsider)
    outsider_ctx = await world.authenticate(key.take())
    with pytest.raises(InvalidValue, match="eligible"):
        await service.decide(world.request(outsider_ctx), vote())
    with pytest.raises(InvalidValue, match="binding"):
        await service.decide(world.request(people[0]), vote(address=digest("another binding")))
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        rows = await (await unit.repository(PolicyAuditRecord)).list()
        refusals = [r for r in rows if r.action == "approval.decide"]
        assert {r.actor for r in refusals} == {
            world.ctx.principal,
            outsider_ctx.principal,
            people[0].principal,
        }
        assert all(r.details.unpack()["raw_effect"] == "permit" for r in refusals)
        assert all(r.details.unpack()["operation_outcome"] == "refused" for r in refusals)
        assert await (await unit.repository(Approval)).count() == 0
    first = await service.decide(world.request(people[0]), vote())
    assert first == await service.decide(world.request(people[0]), vote())
    with pytest.raises(StorageConflict):
        await service.decide(world.request(people[0]), vote("rejected"))
    assert (await service.current_request(world.request(), request)).state == "pending"
    second = await service.decide(world.request(people[1]), vote())
    assert (await service.current_request(world.request(), request)).state == "approved"
    assert (await service.read(world.request(), second)).approver == people[1].principal
    revoked = await service.revoke(
        world.request(), case.command(RevokeApproval, approval=first, reason="Evidence withdrawn")
    )
    assert revoked.revision == first.revision + 1
    assert (await service.read(world.request(), first)).state == "revoked"
    assert (await service.current_request(world.request(), request)).state == "revoked"
    await world.install(permit("*"), {"id": "hide", "effect": "forbid", "action": "approval.read"})
    with pytest.raises(MissingRecord):
        await service.read(world.request(), second)
    assert await world.chain() > 0


@pytest.mark.case("one-rejection-or-impossible-quorum")
@pytest.mark.parametrize("early", [True, False])
async def test_rejections_close_at_policy_boundary(world, early):
    _, service, request, people, vote = await ballot(world, rejection_ends=early)
    await service.decide(world.request(people[0]), vote("rejected"))
    if not early:
        assert (await service.current_request(world.request(), request)).state == "pending"
        await service.decide(world.request(people[1]), vote("rejected"))
    assert (await service.current_request(world.request(), request)).state == "rejected"
    with pytest.raises(InvalidValue, match="closed"):
        await service.decide(world.request(people[2]), vote())


@pytest.mark.case("expiry-refuses-even-previously-admitted-vote")
async def test_expiry_is_recorded_before_even_an_exact_vote_replay(world):
    _, service, request, people, vote = await ballot(world)
    ctx, cmd = world.request(people[0]), vote()
    await service.decide(ctx, cmd)
    world.database.clock.advance(timedelta(seconds=3600))
    with pytest.raises(InvalidValue, match="expired"):
        await service.decide(ctx, cmd)
    assert (await service.current_request(world.request(), request)).state == "expired"
    async with transaction(world.database.store, world.ctx, write=False) as reader:
        assert await (await reader.repository(Approval)).count() == 1


@pytest.mark.case("request-expiry-on-observation")
async def test_current_read_expires_without_a_vote(world):
    _, svc, request, _, _ = await ballot(world)
    world.database.clock.advance(timedelta(seconds=3601))
    expired = await svc.current_request(world.request(), request)
    assert expired.state == "expired" and expired.revision == 2
    assert await svc.current_request(world.request(), request) == expired


@pytest.mark.case("late-revocation-of-a-stored-consumed-approval")
async def test_late_revocation_records_reason_without_changing_consumed_vote(world):
    from eaief.model.state_machines import ApprovalState
    from eaief.ports.action_storage import action_data
    from tests.storage.examples import changed

    case, svc, _request, people, vote = await ballot(world)
    first = await svc.decide(world.request(people[0]), vote())
    await svc.decide(world.request(people[1]), vote())
    approved = await svc.read(world.request(), first)
    # Seed the consumed input that the submission transaction will provide at the next milestone.
    async with transaction(world.database.store, world.ctx) as unit:
        consumed = await svc._save(
            unit, world.ctx, changed(approved, revision=2, state="consumed"), ApprovalState.APPROVED
        )
    cmd = case.command(RevokeApproval, approval=first, reason="Withdraw the review")
    ctx = world.request()
    assert await svc.revoke(ctx, cmd) == consumed == await svc.revoke(ctx, cmd)
    assert (await svc.read(world.request(), first)).state == "consumed"
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        end = await (await action_data(unit)).latest("late-approval-revocation", first.id)
        assert (
            end.sequence == 1
            and end.target == consumed
            and end.document.unpack()["reason"] == cmd.reason
        )


@pytest.mark.case("duplicate-vote-race-and-atomic-event")
async def test_racing_duplicate_counts_once_and_event_failure_rolls_back(world, monkeypatch):
    from asyncio import gather

    from eaief.adapters.storage.outbox import EventQueue

    _, svc, request, people, vote = await ballot(world)
    refs = await gather(*(svc.decide(world.request(people[0]), vote()) for _ in range(2)))
    assert refs[0] == refs[1]
    assert (await svc.current_request(world.request(), request)).state == "pending"
    original = EventQueue.append

    async def fail(self, event):
        if event.type == "eaief.approval.pending_to_approved.v1":
            raise RuntimeError("Injected approval event failure")
        await original(self, event)

    ctx, cmd = world.request(people[1]), vote()
    with monkeypatch.context() as patch:
        patch.setattr(EventQueue, "append", fail)
        with pytest.raises(PolicyDenied):
            await svc.decide(ctx, cmd)
    assert (await svc.current_request(world.request(), request)).state == "pending"
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.repository(Approval)).count() == 1
    await svc.decide(ctx, cmd)
    assert (await svc.current_request(world.request(), request)).state == "approved"


@pytest.mark.case("expiry-during-vote-preparation")
async def test_vote_crossing_expiry_before_recording_is_refused(world, monkeypatch):
    from eaief.services.approvals import decisions

    _, svc, request, people, vote = await ballot(world)
    await svc.decide(world.request(people[0]), vote())
    load = decisions.stored_policy

    async def cross_deadline(unit, address):
        rules = await load(unit, address)
        world.database.clock.advance(timedelta(seconds=3600))
        return rules

    monkeypatch.setattr(decisions, "stored_policy", cross_deadline)
    with pytest.raises(InvalidValue, match="expired"):
        await svc.decide(world.request(people[1]), vote())
    assert (await svc.current_request(world.request(), request)).state == "expired"
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.repository(Approval)).count() == 1
