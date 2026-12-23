"""Action assessment, approval, expiry and risk at the task boundary."""

import pytest

from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import rows

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A6", "WP13-A8")
@pytest.mark.case("preflight-before-queue")
async def test_submission_assessment_does_not_queue_or_consume_approval(world, tmp_path):
    from eaief.kernel.errors import StorageConflict
    from eaief.model import ApprovalBinding, Execution, RequestApproval
    from eaief.model.policy import reference
    from eaief.services.approvals import ApprovalRequests
    from eaief.services.execution import Assessment, ExecutionBroker
    from eaief.services.planning import action_digest
    from tests.simulators.actions.scenario import scenario
    from tests.storage.examples import changed

    w = world
    original = await scenario(w, tmp_path / "sample")
    c = original.case
    broker = ExecutionBroker(c.admission, original.broker.routes, secrets={})
    intent = c.intent(
        scope="single", target=original.intent.target, idempotency_key="second sample"
    )
    command = c.execution(intent)
    before = await rows(w, Execution)
    enforce = broker.policy.enforce

    async def denied(ctx, name, *args, **kwargs):
        permit = await enforce(ctx, name, *args, **kwargs)
        if name == "tool.submit":
            return changed(permit, effect="deny")
        return permit

    from eaief.kernel.errors import PolicyDenied

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(broker.policy, "enforce", denied)
        with pytest.raises(PolicyDenied):
            await broker.assess(w.request(), command)
    view = await broker.assess(w.request(), command)
    assert isinstance(view, Assessment)
    assert view.decision.effect == "permit_with_obligations"
    assert view.decision.resource == view.target and view.intent.action_digest == action_digest(
        intent
    )
    assert view.risk == "moderate"
    assert await rows(w, Execution) == before
    request = await ApprovalRequests(w.service).request(
        w.request(),
        c.command(
            RequestApproval,
            binding=ApprovalBinding(
                plan=intent.plan,
                intent_digest=action_digest(intent),
                policy_decision=reference(view.decision),
            ),
            reason="Review the second reading",
        ),
        view.target,
    )
    assert (await broker.approvals.current_request(w.request(), request)).state == "pending"
    assert await rows(w, Execution) == before

    async def refuse(unit, decision):
        raise StorageConflict("Workflow moved.")

    with pytest.raises(StorageConflict, match="Workflow moved"):
        await broker.queue(w.request(), command, check=refuse)
    assert await rows(w, Execution) == before

    # A failed withdrawal must not be mistaken for a confirmed refusal.
    # Replay the durable queued command and require a new check before any send.
    from eaief.kernel.errors import OperationTimeout
    from tests.oracles.actions import external

    async def unavailable(unit, decision):
        raise PolicyDenied()

    async def cannot_confirm(caller, target):
        assert target.id == original.queued.id
        raise OperationTimeout("Withdrawal unavailable.")

    async def replay():
        return await original.broker.request(
            w.request(), original.command, original.request, check=unavailable
        )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(original.broker, "cancel", cannot_confirm)
        with pytest.raises(StorageConflict, match="withdrawal requires recovery"):
            await replay()
    assert await rows(w, Execution) == before
    assert external(original.instrument.path) == ([], [])
    withdrawn = await replay()
    assert withdrawn.id == original.queued.id and withdrawn.state == "cancelled_before_submit"
    assert external(original.instrument.path) == ([], [])


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("approval-steps")
@pytest.mark.parametrize(
    "case",
    [
        "action-approved",
        "action-expiry",
        "action-unconditional",
        "action-risk",
    ],
)
async def test_action_at_the_task_boundary(world, tmp_path, case):
    await embedded_analysis(world, case, tmp_path)


@pytest.mark.ac("WP13-A8")
@pytest.mark.case("action-publication")
@pytest.mark.parametrize(
    "boundary",
    [
        "before",
        "withdraw",
        "successor",
        "missing",
        "denial",
        "timeout",
        "malformed",
        "uncertain",
        "queue-expiry",
    ],
)
async def test_action_refusal_at_publication(world, tmp_path, boundary, caplog):
    from tests.workflow.action_checks import publication

    await embedded_analysis(world, "action-approved", tmp_path, exercise=publication(boundary))
    assert "Private draft text" not in caplog.text


@pytest.mark.ac("WP13-A2", "WP13-A8")
@pytest.mark.case("plan-guards")
async def test_action_plan_boundaries(world, tmp_path):
    from tests.workflow.planning_checks import planning

    await embedded_analysis(world, "action-approved", tmp_path, exercise=planning)


@pytest.mark.ac("WP13-A2", "AC-16")
@pytest.mark.case("erased-plan-basis")
@pytest.mark.parametrize(
    ("when", "plans"),
    [
        pytest.param("read", 0, id="after the observation read"),
        pytest.param("write", 0, id="before the plan write"),
        pytest.param("request", 1, id="before the request write"),
    ],
)
async def test_no_proposal_is_stored_from_a_package_with_an_erased_item(
    world, tmp_path, when, plans
):
    """245.4.4 (#63): the check sits inside each write that stores part of the proposal.

    The planning package's source object is deleted at a fixed point between the RUN-14 call and
    a write. Raw: what is stored; delivered: the task state.
    """
    from tests.workflow.planning_checks import erased_plan

    trail = []
    await embedded_analysis(world, "action-approved", tmp_path, exercise=erased_plan(when, trail))
    assert trail == [("erased", when), ("RUN-14", "blocked"), ("stored", plans, 0)]


@pytest.mark.ac("WP13-A2", "AC-16")
@pytest.mark.case("erased-plan-basis")
async def test_a_proposal_from_an_intact_package_is_stored(world, tmp_path):
    """Control for 245.4.4: the same interleaving points without a deletion store the action."""
    from tests.workflow.planning_checks import erased_plan

    trail = []
    await embedded_analysis(world, "action-approved", tmp_path, exercise=erased_plan(None, trail))
    assert trail == [("RUN-14", "awaiting_approval"), ("stored", 1, 1)]
