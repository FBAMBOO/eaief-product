"""Durable task and authority evidence for local workflow recovery."""

from datetime import timedelta

import pytest

from eaief.model import PolicyAuditRecord, StageCheckpoint, Task, WorkflowTimer
from tests.workflow.examples import drive, engine, intake, pipeline, rows, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


@pytest.mark.case("recover-after-downtime")
async def test_resume_after_downtime_preserves_step_and_requester(world):
    w = world
    service, ctx = await setup(w)
    calls = []
    stages = pipeline(calls)
    local = engine(w, service, stages)
    task = await intake(w, ctx)
    run = (await local.start(ctx, task, "count")).run
    op = await drive(local, service, run)
    assert op.status == "running" and op.task.revision == 2
    assert not (await local.tick("early")).processed
    w.database.clock.advance(timedelta(seconds=11))
    restarted = engine(w, service, stages)
    for _ in range(2):
        tick = await restarted.tick("second")
        assert tick.processed == (run,) and not tick.failed
    assert not (await restarted.tick("again")).processed
    assert (await restarted.query(ctx, run)).status == "completed"
    assert [name for name, _ in calls] == ["scope", "assess", "finish"]
    assert all(
        c.principal == ctx.principal
        and c.attributes["workflow_run"] == run.id
        and c.attributes["workflow_coordinator"] == service.principal
        for _, c in calls
    )
    assert len({c.request_id for _, c in calls}) == 3
    (timer,) = await rows(w, WorkflowTimer)
    assert (timer.state, timer.revision) == ("fired", 2)
    (current,) = await rows(w, Task)
    assert (current.state, current.outcome, current.run) == ("partial", "ungated", run)
    steps = sorted(await rows(w, StageCheckpoint), key=lambda row: row.sequence)
    assert [r.stage for r in steps] == ["scope", "assess", "finish"]
    assert [len(r.events) for r in steps] == [1, 1, 1]
    audits = await rows(w, PolicyAuditRecord)
    continued = [r for r in audits if r.action == "workflow.stage"]
    assert len(continued) == 3 and all(
        r.actor == ctx.principal and r.details.unpack()["workflow_coordinator"] == service.principal
        for r in continued
    )
    assert all(
        "workflow_run" not in r.details.unpack() for r in audits if r.action == "workflow.start"
    )
    assert await w.chain() > len(continued)


@pytest.mark.case("startup-and-claim")
async def test_startup_recovers_a_due_run_and_leaves_a_live_claim_alone(world):
    import anyio

    w = world
    service, ctx = await setup(w)
    calls = []
    stop = anyio.Event()

    def finish(point, record):
        if point == "committed":
            stop.set()

    local = engine(w, service, pipeline(calls), barrier=finish, tenant_limit=1)
    busy, ready = [(await local.start(ctx, await intake(w, ctx), str(i))).run for i in range(2)]
    await local.acquire(busy, "busy")
    await local.serve("startup", stop)
    assert (await local.query(ctx, busy)).status == "pending"
    assert (await local.query(ctx, ready)).status == "running"
    assert len(calls) == 1
    assert not (await local.tick("later")).processed


@pytest.mark.case("stale-initial-revision")
async def test_old_received_task_cannot_start_another_run(world):
    from eaief.kernel.errors import StorageConflict
    from eaief.model import TaskState
    from eaief.ports import transaction

    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([]))
    old = await intake(w, ctx)
    async with transaction(w.database.store, w.ctx) as unit:
        advanced = Task(
            id=old.id,
            revision=2,
            tenant=old.tenant,
            request=old.request,
            specification=old.specification,
            state=TaskState.SCOPED,
            created_at=old.created_at,
            created_by=old.created_by,
        )
        await (await unit.repository(Task)).append(advanced, 1)
    with pytest.raises(StorageConflict):
        await local.start(ctx, old, "fresh")
    assert (await local.start(ctx, await intake(w, ctx), "fresh")).status == "pending"


@pytest.mark.case("cancel-held-run")
async def test_cancellation_withdraws_worker_and_replays_only_the_same_reason(world):
    from eaief.kernel.errors import StorageConflict
    from eaief.ports import transaction
    from eaief.ports.storage import require_lease

    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([]))
    run = (await local.start(ctx, await intake(w, ctx), "cancel")).run
    lease = await local.acquire(run, "admitted")
    op = await local.cancel(ctx, run, "Finished elsewhere")
    assert op.status == "cancelled" and await local.cancel(ctx, run, "Finished elsewhere") == op
    with pytest.raises(StorageConflict):
        await local.cancel(ctx, run, "Different reason")
    with pytest.raises(StorageConflict):
        await local.cancel(w.request(ctx), run, "Finished elsewhere")
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        with pytest.raises(StorageConflict):
            await require_lease(unit, lease)
    assert not await rows(w, StageCheckpoint)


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
    question = await reviews.prepare(reviewer, run, t.task, target, row.digest, 120)
    for _ in range(5):
        op = await drive(local, ctx, run)
    assert op.status == "running"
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
