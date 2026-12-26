"""Action assessment, approval, expiry and risk at the task boundary."""

from dataclasses import asdict

import pytest

from eaief import model as m
from eaief.services.execution.journal import execution_ref
from tests.acceptance.test_retrieval_findings import plan_for
from tests.integration.test_knowledge_tasks import pending, revoke, route
from tests.oracles.workflow_history import ANALYSIS
from tests.requirements.examples import revise
from tests.workflow.action_checks import approve, resume
from tests.workflow.active_knowledge import in_use
from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import rows
from tests.workflow.outcomes import reversal_of
from tests.workflow.planning_checks import erased_routes
from tests.workflow.repeats import Repeats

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
        case, active = await in_use(w, op.task)
        other = await in_use(w, w.target("task", "tsk"), "survey")
        if stopped == "sibling":
            case, active = other
        await tasks.run(ctx, command)
        await approve(w, s)
        queue = s.broker.queue
        calls = []

        async def intercept(caller, request, *, check):
            if not calls:
                await revoke(w, case, active)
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


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
@pytest.mark.parametrize("cause", ["withdrawal", "erasure", "small_window"])
async def test_a_resumed_task_does_not_repeat_its_action_without_an_approval(
    world, tmp_path, cause, record_property
):
    """#114, 262.3 rows 1, 2 and 4: the policy permits the action without an approval.

    The first action is verified, then RUN-18 blocks the task for ``cause``. Each resume reaches
    RUN-15 and blocks there. Raw: the instrument's calls and effects; delivered: the task state
    and the stored verdict. ``small_window`` loses no evidence.
    """

    async def exercise(*args):
        r = Repeats(*args, replans=2)
        await r.first(cause)
        counts, spent = r.counts(), await r.spent()
        costs = []
        for resumed in (1, 2):
            assert await r.again() == ("blocked", "RUN-15")
            assert await r.executions() == [r.earlier] and r.counts() == counts
            assert await r.refusals() == [r.ran()] * resumed
            now = await r.spent()
            costs.append((now[0] - spent[0], now[1] - spent[1]))
            spent = now
        # One futile resume costs one planning call and one unit of the call budget.
        record_property("futile-resume-cost", str(costs))
        assert costs == [(1, 1), (1, 1)]

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
async def test_a_resumed_task_repeats_its_action_on_a_new_approval(world, tmp_path):
    """#114, 262.3 row 3: the earlier approval does not carry over; a new one admits the action,
    and both RUN-15 records name the earlier execution."""

    async def exercise(*args):
        r = Repeats(*args)
        await r.first("withdrawal")
        first = r.counts()
        assert await r.again() == ("awaiting_approval", "RUN-15")
        named = (execution_ref(r.earlier), r.earlier.digest)
        assert named in (await r.last()).outputs
        assert await r.executions() == [r.earlier] and r.counts() == first
        await approve(r.w, r.s)
        assert await r.again() == ("completed", "RUN-21")
        executions = await r.executions()
        assert len(executions) == 2 and {x.state for x in executions} == {"verified"}
        assert not set.intersection(*(set(x.approvals) for x in executions))
        assert r.counts() == tuple(2 * n for n in first) and not await r.refusals()
        ballots = await rows(r.w, m.ApprovalRequest)
        assert [x.state for x in ballots] == ["consumed", "consumed"]
        admitted = [x for x in await route(r.w, r.op.run) if x.stage == "RUN-15"]
        assert [named in x.outputs for x in admitted] == [False, False, True, True]

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
async def test_a_resumed_task_runs_an_action_that_left_no_effect(world, tmp_path):
    """#114, 262.3 row 6, the positive control: the first execution was withdrawn before its
    submission, so the resumed task runs the permitted action, once."""

    async def exercise(*args):
        r = Repeats(*args)
        broker = r.tasks.actions.broker
        queue = broker.queue

        async def queued(*args, **kwargs):
            row = await queue(*args, **kwargs)
            broker.queue = queue
            await r.erasure()
            return row

        broker.queue = queued
        await r.tasks.run(r.ctx, r.command)
        assert await r.state() == ("blocked", "RUN-17")
        (withdrawn,) = await r.executions()
        assert withdrawn.state == "cancelled_before_submit" and r.counts() == (0, 0)
        assert await r.again() == ("completed", "RUN-21")
        states = sorted(x.state for x in await r.executions())
        assert states == ["cancelled_before_submit", "verified"] and r.counts()[1] == 1
        assert await r.refusals() == [ERASED]

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
async def test_no_action_is_admitted_while_an_earlier_one_is_unsettled(world, tmp_path):
    """#114, 262.2 item 4: a blocked task can be resumed while an operator reverses its action.

    The compensation is queued when the task is resumed: RUN-15 blocks before it asks anybody.
    Control: once the compensation is cancelled, the effect is settled and in place, so the next
    resume asks for an approval and names the first execution.
    """

    async def exercise(*args):
        r = Repeats(*args, replans=2)
        await r.first("withdrawal")
        asked, before, broker = await rows(r.w, m.ApprovalRequest), r.counts(), r.s.broker
        command = reversal_of(r.s, r.earlier, await rows(r.w, m.RequestExecution))
        child = await broker.compensation(r.w.request(), command, submit=False)
        assert child.state == "queued"
        assert await r.again() == ("blocked", "RUN-15")
        assert await r.refusals() == [r.unsettled()] and r.counts() == before
        assert await rows(r.w, m.ApprovalRequest) == asked
        child = await broker.cancel(r.w.request(), execution_ref(child))
        assert child.state == "cancelled_before_submit"
        assert await r.again() == ("awaiting_approval", "RUN-15")
        assert (execution_ref(r.earlier), r.earlier.digest) in (await r.last()).outputs
        assert len(await r.refusals()) == 1 and r.counts() == before

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A5", "WP13-A6", "WP13-A8")
@pytest.mark.case("repeated-action")
@pytest.mark.parametrize("case", ["action-unconditional", "action-approved"])
async def test_the_queue_write_checks_the_earlier_actions_again(world, tmp_path, case):
    """#114, 262.2 item 3: RUN-15 admitted the action, and the queue write refuses it.

    RUN-15 saw no earlier action, as an admission from before the rule. Approved: the reversal of
    the first action was queued before the task planned again.
    """
    approved = case == "action-approved"

    async def exercise(*args):
        r = Repeats(*args)
        await r.first("withdrawal")
        steps, broker = r.tasks.actions, r.tasks.actions.broker
        queue, asked, counts = broker.queue, [], r.counts()

        async def unseen(item, command):
            return ()

        async def reversing(*args, **kwargs):
            asked.append(await r.state())
            broker.queue = queue
            return await queue(*args, **kwargs)

        if approved:
            command = reversal_of(r.s, r.earlier, await rows(r.w, m.RequestExecution))
            child = await broker.compensation(r.w.request(), command, submit=False)
            assert child.state == "queued"
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(steps, "_earlier", unseen)
            if approved:
                assert await r.again() == ("awaiting_approval", "RUN-15")
                await approve(r.w, r.s)
            broker.queue = reversing
            assert await r.again() == ("blocked", "RUN-17")
        assert asked == [("executing", "RUN-15")]
        assert await r.executions() == [r.earlier] and r.counts() == counts
        assert await r.refusals() == [r.unsettled() if approved else r.ran()]

    await embedded_analysis(world, case, tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A8", "AC-16")
@pytest.mark.case("erased-answer-basis")
@pytest.mark.parametrize("case", ["action-approved", "action-unconditional"])
async def test_an_erasure_after_an_action_blocks_the_answer_and_names_its_cause(
    world, tmp_path, case
):
    """261.4 (a): the package an action rested on loses an item to an erasure before RUN-18.

    Raw: the action stays verified and the instrument is not called again. Delivered: the task
    blocks without an answer and the stored verdict names the erasure without content. An explicit
    resume then follows the rule of #114. `action-approved`: the only source is erased and every
    service read is walked. `action-unconditional`: an independent source of the same finding
    stays readable throughout. Control: the last test of the erased-plan-basis case.
    """
    approved = case == "action-approved"

    async def exercise(*args):
        r = Repeats(*args)
        await r.first("erasure")
        counts = r.counts()
        assert r.earlier.state == "verified" and len(r.sent) == 1
        assert list(r.blocks.values()) == [ERASED] and not await rows(r.w, m.Delivery)
        if approved:
            (made,) = [x for x in await route(r.w, r.op.run) if x.stage == "RUN-12"]
            package = made.outputs[-1][0]
            shown = await erased_routes(r.w, r.ctx, r.tasks, r.op, r.s, package)
            assert shown == dict.fromkeys(shown, False)
            assert await r.again() == ("awaiting_approval", "RUN-15")
            assert not await r.refusals()
        else:
            r.undo = None
            assert await r.again() == ("blocked", "RUN-15")
            assert await r.refusals() == [r.ran()]
        assert r.counts() == counts and await r.executions() == [r.earlier]

    await embedded_analysis(world, case, tmp_path, exercise=exercise, second=not approved)


@pytest.mark.ac("WP13-A8", "AC-16")
@pytest.mark.case("resume-without-a-source")
@pytest.mark.parametrize("cause", ["withdrawal", "erasure"])
async def test_a_resume_without_a_readable_source_ends_as_the_pipeline_can_search(
    world, tmp_path, cause
):
    """262.4 item 3: the resume finds a retrievable gap. A pipeline that offers a search blocks.

    Contrast, first: the shared scene's pipeline declares two rounds and no search for the gap,
    which is a configuration error for any task, resumed or new.
    """

    async def exercise(*args):
        r = Repeats(*args)
        await r.first(cause)
        r.undo, seen = None, r.counts()
        (source,) = {x.provenance.source for x in await rows(r.w, m.InformationObject)}
        plan = plan_for(r.w, (source,), "inspection", ("live",))
        plan = revise(plan, task=asdict(r.op.task))
        searched = []

        async def planner(ctx, spec, member, gap, number):
            searched.append((gap.reason, number))
            return (plan,)

        r.tasks.config.enrichment.planner = planner
        assert await r.again() == ("blocked", "RUN-11")
        assert searched and {reason for reason, _ in searched} == {"missing"}
        assert r.counts() == seen and await r.executions() == [r.earlier]
        assert not await rows(r.w, m.Delivery)

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)


@pytest.mark.ac("WP13-A8")
@pytest.mark.case("resume-without-a-source")
async def test_a_pipeline_without_a_search_is_misconfigured_for_a_new_task_too(world, tmp_path):
    """The contrast of 262.4 item 3 on a task that never blocked: the cause is the pipeline."""

    async def exercise(*args):
        r = Repeats(*args)
        await r.withdrawal()
        await r.tasks.run(r.ctx, r.command)
        view = await r.tasks.read(r.ctx, r.op.task)
        (failure,) = [x.transition_reason for x in await rows(r.w, m.Task) if x.state == "failed"]
        assert (view.task.state, failure) == ("failed", "stage_failure")
        assert not await r.executions()

    await embedded_analysis(world, "action-unconditional", tmp_path, exercise=exercise)
