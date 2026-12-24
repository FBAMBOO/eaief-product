"""Action assessment, approval, expiry and risk at the task boundary."""

import pytest

from eaief import model as m
from tests.integration.test_knowledge_tasks import current, pending, revoke, route
from tests.oracles.workflow_history import ANALYSIS
from tests.workflow.action_checks import approve, resume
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


ERASED = "record-not-found The package contains erased evidence."


@pytest.mark.ac("WP13-A2", "AC-16")
@pytest.mark.case("erased-plan-basis")
@pytest.mark.parametrize(
    ("when", "expected"),
    [
        pytest.param(
            "admission",
            [("erased", "admission"), ("RUN-15", "blocked", 0)],
            id="before the action is first admitted",
        ),
        pytest.param(
            "approval",
            [("erased", "approval"), ("RUN-15", "blocked", 0)],
            id="before the approval is admitted",
        ),
        pytest.param(
            "dispatch",
            [
                ("RUN-15", "executing", 0),
                ("erased", "dispatch"),
                ("RUN-16", "validating", 0),
                ("RUN-17", "blocked", 0),
            ],
            id="before the dispatch",
        ),
        pytest.param(
            "queued",
            [
                ("RUN-15", "executing", 0),
                ("erased", "queued"),
                ("RUN-16", "reconciling", 1),
                ("RUN-17", "blocked", 1),
            ],
            id="before the submission",
        ),
    ],
)
async def test_no_execution_is_admitted_from_a_package_with_an_erased_item(
    world, tmp_path, when, expected
):
    """249.4 (#63): RUN-15 and RUN-16 check the RUN-14 package again.

    The planning package's source object is deleted after the request write. Raw: the stored
    executions and verdicts; delivered: the task state after each stage. An erasure after the
    queue write leaves the withdrawn execution (cancelled before submission).
    """
    from tests.workflow.planning_checks import erased_admission

    trail = []
    exercise = erased_admission(when, trail)
    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)
    assert trail == [*expected, ("verdicts", [ERASED])]


@pytest.mark.ac("WP13-A2", "AC-16")
@pytest.mark.case("erased-plan-basis")
async def test_an_approval_from_an_intact_package_is_dispatched(world, tmp_path):
    """Control for 249.4: the same stage-by-stage run without a deletion stores one execution."""
    from tests.workflow.planning_checks import erased_admission

    trail = []
    exercise = erased_admission(None, trail)
    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)
    assert trail == [("RUN-15", "executing", 0), ("RUN-16", "validating", 1), ("verdicts", [])]


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-stop-at-submission")
@pytest.mark.parametrize("stopped", ["used", "sibling"])
async def test_a_stop_at_submission_refuses_the_queue_and_returns_the_task_to_reassessment(
    world, tmp_path, stopped
):
    """A stop on the item the task used lands inside RUN-16, after its routing check: the queue's
    own check refuses the submission (task_actions, 229.31) and RUN-17 returns the executing task
    to RUN-05 rather than blocking it. Control: a stop on an item only another consumer used lets
    the submission through."""
    seen = []

    async def exercise(w, ctx, tasks, op, command, s, sent):
        case, active = await current(w, op.task)
        other_case, other = await current(w, w.target("task", "tsk"), "survey")
        await tasks.run(ctx, command)
        await approve(w, s)
        queue = s.broker.queue
        calls = []

        async def intercept(caller, request, *, check):
            if not calls:
                if stopped == "used":
                    await revoke(w, case, active)
                else:
                    await revoke(w, other_case, other)
                calls.append(await pending(w, op.task))
            row = await queue(caller, request, check=check)
            calls.append(row.state)
            return row

        s.broker.queue = intercept
        await tasks.resume(ctx, resume(w, op))
        trail = [(x.stage, x.next_stage) for x in await route(w, op.run)]
        settle = trail.index(("RUN-16", "RUN-17")) + 1
        executions = await rows(w, m.Execution)
        state = (await tasks.read(ctx, op.task)).task.state
        if stopped == "used":
            # Raw: the mark was pending when the queue's check ran; nothing was queued.
            assert calls == [True] and not executions
            # Delivered: RUN-17 sent the executing task back to RUN-05, which settled the mark;
            # the next model call came after that reassessment and the task waits for a ballot.
            assert trail[settle] == ("RUN-17", "RUN-05")
            assert [x for x, _ in trail[settle + 1 :]] == [
                *ANALYSIS[4:8],
                "RUN-13",
                "RUN-14",
                "RUN-15",
            ]
            assert not await pending(w, op.task)
            assert state == "awaiting_approval" and len(sent) == 2
        else:
            assert calls == [False, "queued"] and len(executions) == 1
            assert trail[settle] == ("RUN-17", "RUN-18") and state == "completed"
        seen.append(stopped)

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)
    assert seen
