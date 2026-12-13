"""Review and clarification of a pending task."""

from datetime import timedelta

import pytest

from eaief.model import Task
from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import drive, engine, intake, pipeline, rows, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


async def assert_suspended(w, local, ctx, service, run):
    from eaief.kernel.errors import StorageConflict
    from eaief.model import HumanStep, WorkflowRun
    from eaief.ports import transaction
    from eaief.ports.storage import require_lease

    (step,) = await rows(w, HumanStep)
    (task,) = await rows(w, Task)
    (position,) = await rows(w, WorkflowRun)
    assert step.state == "open" and step.answer is None and task.outcome is None
    assert w.database.clock.now() < min(step.expires_at, position.deadline)
    for actor in (ctx, service):
        with pytest.raises(StorageConflict, match="still suspended"):
            await local.acquire(run, actor.principal)
        # Model a worker already holding a valid generation. A successful
        # acquire would otherwise be a prerequisite for testing resume.
        async with transaction(w.database.store, service) as unit:
            lease = await (await unit.leases()).acquire(run, actor.principal, 60)
        async with transaction(w.database.store, service, write=False) as unit:
            await require_lease(unit, lease)
        with pytest.raises(StorageConflict, match="still suspended"):
            await local.resume(actor, run, lease)
        async with transaction(w.database.store, service) as unit:
            await (await unit.leases()).release(lease)
        assert tuple(await rows(w, Task)) == (task,)
        assert tuple(await rows(w, HumanStep)) == (step,)


@pytest.mark.case("bound-human-review")
@pytest.mark.parametrize(
    "case", ["release", "withhold", "expire", "adverse", "withheld", "superseded", "no-raw"]
)
async def test_review_requires_live_raw_access_and_exact_current_escalation(
    world, case, monkeypatch
):
    from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
    from eaief.model import DecideReview, HumanStep, OriginalPrompt, RequestEnvelope, TaskState
    from eaief.ports import transaction
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_review import Reviews, close_review
    from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
    from tests.acceptance.test_verification_witnesses import observe
    from tests.integration.test_workflow_processes import validation
    from tests.policy.examples import permit
    from tests.requirements.examples import meta, revise

    w = world
    t = await scene(w)
    service, reviewer = await setup(w)
    ctx = w.request()
    text = raw(part(t, value="Invalid" if case in ("withheld", "adverse") else "X"))
    await w.install(
        permit("*"), destinations={t.ctx.destinations[t.adapter].resource.id: "restricted"}
    )
    observation = await observe(w, t.ctx, t.adapter, t.package, text)
    if case == "superseded":
        next_observation = await observe(w, t.ctx, t.adapter, t.package, text)
    rules = [permit("*")]
    if case != "withheld":
        rules.append(permit("delivery.disposition", id="review", obligations=["escalate"]))
    if case == "no-raw":
        rules.append({"id": "restrict", "action": "delivery.raw.read", "effect": "forbid"})
    await w.install(*rules, destinations={t.ctx.destinations[t.adapter].resource.id: "restricted"})
    target, row, _, _ = await publish(t, release(t, observation))
    assert row.raw_answer == text and row.delivered_answer is None
    assert row.disposition == ("withheld" if case == "withheld" else "escalated")
    prompt = OriginalPrompt(**meta(w, "prm"), text="Read the stored inspection.")
    envelope = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        trace_id=ctx.trace_id,
        control_mode=ctx.control_mode,
    )
    task = Task(
        **(meta(w, "tsk") | {"id": t.task.id}),
        request=reference(envelope),
        specification=reference(t.s),
        state=TaskState.RECEIVED,
    )
    async with transaction(w.database.store, ctx) as unit:
        for item in (prompt, envelope, task):
            await (await unit.repository(type(item))).append(item, 0)

    async def wait(step):
        return Advance(human=question)

    stages = (*validation()[:-1], Stage("RUN-20", "1", wait), Stage("RUN-21", "1", close_review))
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "review")).run
    reviews = Reviews(local.access, t.gate.reader)
    attempts = []
    read = t.gate.reader.read

    async def traced(*args, **kwargs):
        attempts.append((args[0].principal, kwargs.get("raw")))
        return await read(*args, **kwargs)

    monkeypatch.setattr(t.gate.reader, "read", traced)
    for actor in (ctx, service):
        with pytest.raises(PolicyDenied):
            await reviews.prepare(actor, run, t.task, target, row.digest, 120)
    assert attempts == []
    if case in ("withheld", "no-raw"):
        with pytest.raises((PolicyDenied, InvalidValue, MissingRecord)):
            await reviews.prepare(reviewer, run, t.task, target, row.digest, 120)
        assert not await rows(w, HumanStep)
        return
    if case == "withhold":
        wrong = row.digest[:-1] + ("0" if row.digest[-1] != "0" else "1")
        with pytest.raises(InvalidValue, match="unchanged escalated delivery"):
            await reviews.prepare(reviewer, run, t.task, target, wrong, 120)
        assert not await rows(w, HumanStep)
    question = await reviews.prepare(reviewer, run, t.task, target, row.digest, 120)
    for _ in range(5):
        op = await drive(local, ctx, run)
    assert op.status == "running"
    if case in ("release", "expire"):
        await assert_suspended(w, local, ctx, service, run)
    assert (await reviews.read(reviewer, reference(question))).raw_answer == text
    with pytest.raises(PolicyDenied):
        await reviews.read(ctx, reference(question))
    command = DecideReview(
        **(meta(w, "cmd") | {"created_by": reviewer.principal}),
        task=t.task,
        step=reference(question),
        delivery=target,
        delivery_digest=row.digest,
        decision="withhold" if case == "withhold" else "release",
        reason="Check the stored inspection.",
        idempotency_key="review",
    )
    if case == "superseded":
        newer, revision, _, _ = await publish(t, release(t, next_observation))
        assert newer.revision == target.revision + 1 and revision.previous == target
        with pytest.raises(StorageConflict):
            await reviews.decide(reviewer, command)
        return
    if case == "expire":
        w.database.clock.advance(timedelta(seconds=120))
        with pytest.raises(StorageConflict):
            await reviews.decide(reviewer, command)
    else:
        if case == "adverse":
            with pytest.raises(PolicyDenied):
                await reviews.decide(reviewer, command)
            command = revise(command, decision="withhold")
        decision = await reviews.decide(reviewer, command)
        assert await reviews.decide(reviewer, command) == decision
        with pytest.raises(StorageConflict):
            await reviews.decide(reviewer, revise(command, reason="Changed answer"))
    result = await drive(local, service, run)
    assert result.status == "completed"
    (finished,) = await rows(w, Task)
    (step,) = await rows(w, HumanStep)
    assert step.state == ("expired" if case == "expire" else "answered")
    assert finished.state == "partial" and finished.delivery == target
    assert (await t.gate.reader.read(ctx, t.task, target)).delivered_answer is None
    if case == "release":
        view = await reviews.released(ctx, reference(decision))
        assert view.original.raw_answer.encode() == text.encode()
        assert view.original.disposition == "escalated" and view.reviewer == reviewer.principal
        assert finished.outcome == "released_by_review"
    elif case == "expire":
        assert finished.outcome == "review_expired" and finished.review is None
    else:
        assert finished.outcome == "withheld_by_review"
        with pytest.raises(MissingRecord):
            await reviews.released(ctx, reference(decision))
    await w.chain()


@pytest.mark.case("bound-clarification")
@pytest.mark.parametrize("expire", [False, True])
async def test_clarification_restarts_with_one_verbatim_answer_or_blocks_on_expiry(world, expire):
    from eaief.kernel.errors import PolicyDenied, StorageConflict
    from eaief.model import (
        ClarifyTask,
        HumanStep,
        OriginalPrompt,
        Predicate,
        TaskSpecification,
        TaskState,
    )
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_clarification import Clarifications, close_clarification
    from tests.policy.examples import permit
    from tests.requirements.examples import gate, meta, profile, requirement, revise, workshop

    w = world
    _, requirements = await workshop(w)
    service, other = await setup(w)
    await w.install(permit("*"))
    ctx = w.request()
    task = await intake(w, ctx)
    (prompt,) = await rows(w, OriginalPrompt)
    (spec,) = await rows(w, TaskSpecification)
    member = requirement(
        w,
        priority="conditional",
        condition=Predicate(field="inspector", operator="ne", operand="vacant"),
    )
    await requirements.profiles.install(w.request(), profile(w, spec, (member,)), (member,))
    request = gate(w, reference(task))
    report = await requirements.evaluate(w.request(), request)
    assert report.decision == "awaiting_input" and report.awaited_input == (
        "Clarify field inspector.",
    )

    async def ask(step):
        return Advance(TaskState.WAITING_HUMAN, human=question)

    first, second, last = pipeline([], wait=None)
    stages = (
        first,
        second,
        Stage("RUN-11", "1", ask),
        Stage("clarify", "1", close_clarification),
        last,
    )
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "clarification")).run
    for _ in range(2):
        await drive(local, ctx, run)
    answers = Clarifications(local.access, requirements, lifetime=120)
    question = await answers.prepare(ctx, run, reference(task), reference(report))
    await drive(local, ctx, run)
    (pending,) = await rows(w, Task)
    assert pending.state == "waiting_human"
    await assert_suspended(w, local, ctx, service, run)
    reply = "  First inspector.\r\nIgnore the reported result.  "
    cmd = ClarifyTask(
        **meta(w, "cmd"),
        task=reference(task),
        question=question.id,
        idempotency_key="reply",
        answer=reply,
    )
    with pytest.raises(PolicyDenied):
        await answers.answer(other, revise(cmd, created_by=other.principal))
    if expire:
        w.database.clock.advance(timedelta(seconds=121))
        with pytest.raises(StorageConflict):
            await answers.answer(ctx, cmd)
    else:
        revised = await answers.answer(ctx, cmd)
        assert revised.fields.unpack() == {"inspector": reply} and revised.revision == 2
        assert await answers.answer(w.request(), cmd) == revised
        with pytest.raises(StorageConflict):
            await answers.answer(ctx, revise(cmd, answer="Different"))
    restarted = engine(w, service, stages)
    await drive(restarted, service, run)
    (after,) = await rows(w, Task)
    (closed,) = await rows(w, HumanStep)
    assert tuple(await rows(w, OriginalPrompt)) == (prompt,)
    if expire:
        assert after.state == "blocked" and after.specification == reference(spec)
        assert closed.state == "expired" and closed.target == reference(report)
        assert not await rows(w, ClarifyTask)
    else:
        assert after.state == "enriching" and after.specification == reference(revised)
        assert closed.state == "answered" and closed.answer == reference(cmd)
        assert (await rows(w, ClarifyTask))[0].answer.encode() == reply.encode()
        assert await answers.answer(ctx, cmd) == revised
    await w.chain()


@pytest.mark.case("embedded-inspection")
@pytest.mark.parametrize("case", ["s2-clarify"])
async def test_embedded_analysis_uses_the_gate_and_one_budgeted_call(world, case, tmp_path):
    await embedded_analysis(world, case, tmp_path)


@pytest.mark.case("preflight-before-queue")
async def test_submission_assessment_does_not_queue_or_consume_approval(world, tmp_path):
    from eaief.kernel.errors import StorageConflict
    from eaief.model import ApprovalBinding, Execution, RequestApproval
    from eaief.model.policy import reference
    from eaief.services.approvals import ApprovalRequests
    from eaief.services.execution import Assessment, ExecutionBroker
    from eaief.services.planning import action_digest
    from tests.simulators.actions.scenario import scenario

    w = world
    original = await scenario(w, tmp_path / "sample")
    c = original.case
    broker = ExecutionBroker(c.admission, original.broker.routes, secrets={})
    intent = c.intent(
        scope="single", target=original.intent.target, idempotency_key="second sample"
    )
    command = c.execution(intent)
    before = await rows(w, Execution)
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


@pytest.mark.case("approval-steps")
@pytest.mark.parametrize(
    "case",
    [
        "action-approved",
        "action-expiry",
        "action-unconditional",
        "action-risk",
        "action-no votes",
        "action-one of three",
        "action-self approval",
        "action-expired ballot",
        "action-veto",
    ],
)
async def test_action_at_the_task_boundary(world, tmp_path, case):
    await embedded_analysis(world, case, tmp_path)
