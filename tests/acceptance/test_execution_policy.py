"""An admitted intent requires present policy, destination, budget and bound approvals."""

from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import PolicyDenied
from eaief.kernel.secrets import SecretReference
from eaief.model import (
    DecideApproval,
    Execution,
    RequestApproval,
    RevokeApproval,
)
from eaief.ports import transaction
from eaief.services.approvals import ApprovalRequests
from eaief.services.execution.journal import execution_ref
from tests.integration.test_execution_recovery import restart
from tests.policy.examples import permit
from tests.simulators.actions.scenario import scenario
from tests.storage.examples import changed

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio, pytest.mark.ac("WP12-A4")]


@pytest.mark.case("risk-floor-and-unknown-values")
@pytest.mark.parametrize(
    "field,value",
    [
        ("scope", "unclassified scope"),
        ("data_classification", "unclassified data"),
        ("data_classification", "public"),
    ],
)
async def test_unknown_or_below_floor_refuses_even_a_wildcard_permit(world, tmp_path, field, value):
    s = await scenario(world, tmp_path / "readings", approval=False)
    intent = changed(
        s.intent,
        id=s.case.ex.ids.new("act"),
        idempotency_key="a different measurement",
        **{field: value},
    )
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        before = await (await unit.repository(Execution)).count()
    with pytest.raises(PolicyDenied):
        await s.broker.request(world.request(), s.case.execution(intent))
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.repository(Execution)).count() == before
    assert not s.instrument.calls(s.queued.id)
    result = await s.submit()
    assert result.state == "verified" and not result.approvals


@pytest.mark.case("mixed-or-multiple-approval-obligations")
@pytest.mark.parametrize("second", ["other.control", "approval." + "a" * 64])
async def test_no_partial_discharge_of_submission_obligations(world, tmp_path, second):
    s = await scenario(world, tmp_path / "readings", approval=False)
    new = changed(s.intent, id=s.case.ex.ids.new("act"), idempotency_key="new measurement")
    opts = {"destinations": {s.route.destination.id: "internal"}}
    await world.install(
        permit("*"),
        permit("tool.submit", id="submit", obligations=["approval." + "b" * 64, second]),
        **opts,
    )
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        before = await (await unit.repository(Execution)).count()
    with pytest.raises(PolicyDenied):
        await s.broker.request(world.request(), s.case.execution(new))
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.repository(Execution)).count() == before
    await world.install(*s.rules, **opts)
    assert (await s.broker.request(world.request(), s.case.execution(new))).state == "verified"


@pytest.mark.case("real-approval-validity-at-submit")
@pytest.mark.parametrize(
    "failure",
    ["revoke", "expire", "missing", "decision", "successor", "budget", "egress", "secret"],
)
async def test_actual_submit_refuses_failed_preconditions_without_target_call(
    world, tmp_path, failure
):
    s = await scenario(world, tmp_path / "readings")
    votes = [await s.cast_vote(person) for person in s.people]
    route_key = (s.case.cap, s.intent.target)
    if failure == "revoke":
        await s.broker.approvals.revoke(
            world.request(),
            s.case.command(
                RevokeApproval, approval=votes[0], reason="Withdraw measurement authority"
            ),
        )
    elif failure == "expire":
        world.database.clock.advance(timedelta(hours=1))
    elif failure == "decision":
        await world.install(
            *s.rules[:-1],
            s.rules[-1] | {"id": "changed-rule"},
            destinations={s.route.destination.id: "internal"},
        )
    elif failure == "successor":
        await s.case.planning.propose(
            world.request(),
            s.case.proposed(
                changed(s.case.plan, revision=2, previous=asdict(s.case.ref("plan", s.case.plan)))
            ),
        )
    elif failure == "budget":
        s.broker.routes[route_key] = replace(
            s.route, charge=type(s.route.charge)(dimension="calls", value=101, unit="calls")
        )
    elif failure == "egress":
        await world.install(*s.rules, destinations={s.route.destination.id: "public"})
    elif failure == "secret":
        s.broker.routes[route_key] = replace(
            s.route, credentials={"calibration": SecretReference("missing", "calibration")}
        )
    if failure == "missing":
        result = await s.broker.submit(
            replace(world.request(), attributes={"skip_approval": True}), execution_ref(s.queued)
        )
    else:
        result = await s.submit()
    assert result.state == "failed_pre_submit"
    expected = {
        "budget": "budget_denied",
        "egress": "egress_denied",
        "secret": "secret_unavailable",
    }
    assert result.reason == expected.get(failure, "approval_invalid")
    assert not s.instrument.calls(result.id)
    for vote in votes[1:]:
        assert (await s.broker.approvals.read(world.request(), vote)).state == "approved"


@pytest.mark.case("resume-reapproval-from-stored-policy")
@pytest.mark.parametrize("required,fresh", [(False, False), (True, False), (True, True)])
async def test_resume_obeys_stored_policy_and_fresh_vote_boundary(world, tmp_path, required, fresh):
    s = await scenario(world, tmp_path / "readings", reapprove=required)
    for person in s.people[:2]:
        await s.cast_vote(person)
    broker = restart(s)
    await broker.resume(world.request(), execution_ref(s.queued))
    request = s.request
    if fresh:
        ask = s.case.command(RequestApproval, binding=s.bound, reason="Review after resumption")
        request = await ApprovalRequests(world.service).request(
            world.request(), ask, s.queued.intent
        )
        for person in s.people[:2]:
            vote = s.case.command(
                DecideApproval,
                request=request,
                binding_digest=digest(s.bound.model_dump(mode="json")),
                decision="approved",
                reason="Reviewed after resumption",
            )
            await broker.approvals.decide(world.request(person), vote)
    result = await broker.submit(world.request(), execution_ref(s.queued), request)
    refused = required and not fresh
    assert (result.state == "failed_pre_submit") if refused else (result.state == "verified")
    assert s.instrument.effect_count(result.id) == int(not refused)


@pytest.mark.case("revocation-after-real-consumption")
async def test_late_revocation_preserves_delivered_execution_and_vote(world, tmp_path):
    s = await scenario(world, tmp_path / "readings")
    votes = [await s.cast_vote(person) for person in s.people[:2]]
    result = await s.submit()
    revocation = s.case.command(
        RevokeApproval, approval=votes[0], reason="New review after submission"
    )
    late = await s.broker.approvals.revoke(world.request(), revocation)
    assert (await s.broker.approvals.read(world.request(), late)).state == "consumed"
    assert await s.broker.read(world.request(), execution_ref(s.queued)) == result
    assert s.instrument.effect_count(result.id) == 1


@pytest.mark.case("each-bound-field-is-recomputed-in-the-submitting-writer")
@pytest.mark.parametrize(
    "field", ["target", "parameters", "capability", "expected_effect", "idempotency_key", "step"]
)
async def test_changed_stored_action_cannot_consume_previous_approvals(
    world, tmp_path, monkeypatch, field
):
    """Present a stale digest on a changed read in both preflight and the final writer."""
    from eaief.adapters.storage.records import RevisionRepository
    from eaief.model import ActionIntent
    from eaief.services.planning import action_digest

    s = await scenario(world, tmp_path / "instrument")
    for person in s.people[:2]:
        await s.cast_vote(person)
    ctx = world.request()
    async with transaction(world.database.store, ctx, write=False) as unit:
        original = await (await unit.repository(ActionIntent)).get(s.queued.intent)
    variants = {
        "target": asdict(world.target()),
        "parameters": {"reading": 7},
        "capability": asdict(replace(original.capability, revision=2)),
        "expected_effect": digest("other reading"),
        "idempotency_key": "another key",
        "step": "confirm",
    }
    altered = changed(original, **{field: variants[field]})
    assert (
        altered.action_digest == original.action_digest
        and action_digest(altered) != original.action_digest
    )
    # Let preflight resolve exactly the modified subject. The submission writer must still
    # recompute the stored digest before using any recorded quorum.
    subject = await s.broker._subject(ctx, s.queued.intent)

    async def prepared_subject(_ctx, ref):
        assert ref == s.queued.intent
        return replace(subject, intent=altered)

    raw_get = RevisionRepository.get

    async def changed_read(repo, ref):
        result = await raw_get(repo, ref)
        return altered if isinstance(result, ActionIntent) and ref == s.queued.intent else result

    monkeypatch.setattr(s.broker, "_subject", prepared_subject)
    monkeypatch.setattr(RevisionRepository, "get", changed_read)
    result = await s.submit()
    assert (result.state, result.reason) == ("failed_pre_submit", "approval_invalid")
    assert (
        await s.broker.approvals.current_request(world.request(), s.request)
    ).state == "approved"
    assert not s.instrument.calls(result.id)


@pytest.mark.case("two-distinct-intents-cannot-consume-one-approving-set")
async def test_one_approving_set_cannot_submit_distinct_actions(world, tmp_path):
    import asyncio

    s = await scenario(world, tmp_path / "instrument")
    for person in s.people[:2]:
        await s.cast_vote(person)
    # Different targets can compete in independent dispatch claims and writer transactions.
    second = changed(
        s.intent,
        id=s.case.ex.ids.new("act"),
        target=asdict(world.target()),
        idempotency_key="second measurement",
    )
    s.broker.routes[(s.case.cap, second.target)] = s.route
    queued = await s.broker.queue(world.request(), s.case.execution(second))
    valid, other = await asyncio.gather(
        s.submit(), s.broker.submit(world.request(), execution_ref(queued), s.request)
    )
    assert valid.state == "verified" and len(valid.approvals) == 2
    assert (other.state, other.reason, other.approvals) == (
        "failed_pre_submit",
        "approval_invalid",
        (),
    )
    assert s.instrument.effect_count(valid.id) == 1 and not s.instrument.calls(other.id)


@pytest.mark.case("queued-execution-loses-submission-permission")
async def test_denial_after_queue_is_audited_without_egress_or_dispatch(world, tmp_path):
    from eaief.model import PolicyAuditRecord
    from eaief.ports.action_storage import action_data

    s = await scenario(world, tmp_path / "instrument", approval=False)
    await world.install(
        permit("*"),
        {"id": "closed", "action": "tool.submit", "effect": "forbid"},
        destinations={s.route.destination.id: "internal"},
    )
    row = await s.submit()
    assert row.state == "failed_pre_submit" and not s.instrument.calls(row.id)
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        data = await action_data(unit)
        stopped = await data.latest("execution-point-pre_submit_stopped", row.id)
        details = stopped.document.unpack()
        assert details["error"] == "policy-denied"
        audits = await (await unit.repository(PolicyAuditRecord)).list()
        assert any(a.decision.id == details["decision"] and a.outcome == "deny" for a in audits)
        assert not any(a.action == "egress.tool" for a in audits)
