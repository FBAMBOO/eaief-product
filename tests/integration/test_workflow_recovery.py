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


@pytest.mark.case("settled-round-recovery")
async def test_settled_round_resumes_without_a_second_call_or_charge(world, monkeypatch):
    from eaief.kernel.errors import StorageConflict
    from eaief.model import (
        EnrichmentRun,
        OriginalPrompt,
        RequestEnvelope,
        TaskSpecification,
        TaskState,
        WorkflowRun,
    )
    from eaief.ports import transaction
    from eaief.services.requirements.store import reference
    from tests.integration.test_budget_ledger import figures
    from tests.integration.test_enrichment import example
    from tests.oracles.enrichment import Scenario, expected
    from tests.policy.examples import permit
    from tests.requirements.examples import meta

    w = world
    case = Scenario("active", "missing", False, (("record", "support"),), 3, 3, 1)
    service, _ = await setup(w)
    loop, cmd, budgets, _, _, _ = await example(w, case)
    await w.install(permit("*"))
    ctx = w.request()
    (s,) = await rows(w, TaskSpecification)
    prompt = OriginalPrompt(**meta(w, "prm"), text="Find the recorded inspection.")
    request = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        trace_id=ctx.trace_id,
        control_mode=ctx.control_mode,
    )
    task = Task(
        **(meta(w, "tsk") | {"id": cmd.task.id}),
        request=reference(request),
        specification=reference(s),
        state=TaskState.RECEIVED,
    )
    async with transaction(w.database.store, ctx) as unit:
        for row in prompt, request, task:
            await (await unit.repository(type(row))).append(row, 0)
    stages = pipeline([], wait=None)
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "enrichment")).run
    for _ in range(2):
        await drive(local, ctx, run)
    (position,) = await rows(w, WorkflowRun)
    end = w.database.clock.now() + timedelta(minutes=10)
    old = await local.acquire(run, "first")
    derived = await local.access.requester(run, old, position, "round")
    entered = []
    execute = loop.retrieval.execute

    async def counted(caller, plan):
        entered.append(plan.id)
        return await execute(caller, plan)

    monkeypatch.setattr(loop.retrieval, "execute", counted)
    evaluate = loop.gate.evaluate

    async def interrupt(*a, **kw):
        if kw.get("retrieved"):
            raise InterruptedError("Stopped just after the round was charged.")
        return await evaluate(*a, **kw)

    monkeypatch.setattr(loop.gate, "evaluate", interrupt)
    with pytest.raises(InterruptedError):
        await loop.run(derived, cmd, round_limit=case.limit, deadline=end, lease=old)
    assert len(entered) == 1 and not await rows(w, EnrichmentRun)
    for budget in budgets:
        assert await figures(loop.ledger, w, budget) == (0, 1, False)
    monkeypatch.setattr(loop.gate, "evaluate", evaluate)
    w.database.clock.advance(timedelta(seconds=61))
    resumed = engine(w, service, stages)
    new = await resumed.acquire(run, "second")
    with pytest.raises(StorageConflict):
        await loop.run(derived, cmd, round_limit=case.limit, deadline=end, lease=old)
    caller = await resumed.access.requester(run, new, position, "round")
    result = await loop.run(caller, cmd, round_limit=case.limit, deadline=end, lease=new)
    assert (result.run.stop_reason, result.report.decision, len(result.run.rounds)) == expected(
        case
    )
    assert [p.id for round in result.run.rounds for p in round.plans] == entered
    assert len(entered) == 1 and len(await rows(w, EnrichmentRun)) == 1
    assert result.run.spend[0].booked.value == 1
    for budget in budgets:
        assert await figures(loop.ledger, w, budget) == (0, 1, False)
    await w.chain()


@pytest.mark.case("embedded-inspection")
@pytest.mark.parametrize(
    "case",
    [
        "supported",
        "unsupported",
        "cancelled",
        "041-statement",
        "041-positive-statement",
        "041-abstention",
        "041-positive-abstention",
        "close",
        "rebuild",
        "still-invalid",
        "s2-earlier",
        "s2-earlier-model",
        "s2-later",
        "s2-later-model",
        "s2-missing",
        "s2-clarify",
    ],
)
async def test_embedded_analysis_uses_the_gate_and_one_budgeted_call(world, case, tmp_path):
    import json
    from dataclasses import replace

    from eaief import Engine
    from eaief.kernel.config import Settings
    from eaief.kernel.errors import ConfigurationError
    from eaief.kernel.refs import Ref
    from eaief.model import (
        AdapterManifest,
        CancelTask,
        CreateTask,
        ModelObservation,
        OriginalPrompt,
        RequestEnvelope,
        RunTask,
    )
    from eaief.ports import transaction
    from eaief.services.budget import BudgetedCalls, BudgetLedger
    from eaief.services.requirements import Enrichment, PlanTemplates, RoundBudget
    from eaief.services.requirements.store import reference
    from eaief.services.retrieval import GovernedIndex
    from eaief.services.retrieval.plans import Retrieval
    from eaief.services.task_runtime import Runtime
    from eaief.services.workflow import WorkflowAccess
    from tests.acceptance.s1_verification_scenes import (
        configure_format,
        render_package,
        scripted,
        wire,
    )
    from tests.acceptance.test_s1_verification import SCRIPTS, check_041
    from tests.acceptance.test_verification_delivery import part, raw
    from tests.integration.test_budget_ledger import (
        STAGE,
        definition,
        figures,
        observation,
        quantity,
    )
    from tests.oracles.s1_verification import key
    from tests.policy.examples import permit
    from tests.requirements.examples import meta
    from tests.workflow.examples import OPTIONS
    from tests.workflow.scenes import PREDICATE, QUESTION, inspection_scene, metric_scene

    metrics = case.startswith("s2-")
    w = world
    service, reviewer = await setup(w)
    answer = next((a for a in SCRIPTS["answers"] if a["id"] == case), None)
    if metrics:
        t = await metric_scene(w, tmp_path, case)
        await w.install(
            permit("*"), destinations={t.ctx.destinations[t.adapter].resource.id: "restricted"}
        )
    else:
        t = await inspection_scene(
            w, tmp_path, SCRIPTS["scenes"][answer["scene"]] if answer else None
        )
        if answer:
            await configure_format(t)
    ctx = w.request()
    sent = []

    class Script:
        async def complete_context(self, caller, task, stage, adapter, package, **kwargs):
            async with transaction(w.database.store, caller, write=False) as unit:
                from eaief.ports.context_storage import context_data

                t.package = await (await context_data(unit)).get(package)
            if metrics:
                text = raw(part(t, value=t.facts, predicate=PREDICATE))
            elif answer:
                text = wire(t, answer)
            else:
                text = raw(
                    part(t, value="X" if case in {"supported", "rebuild"} else "Contradiction")
                )
            sent.append((render_package(t.package), text))
            model = scripted(t, sent[-1][0], t.package.output_schema, text)
            return await model.complete_context(caller, task, stage, adapter, package, **kwargs)

    ledger = BudgetLedger(w.service)
    retrieval = Retrieval(GovernedIndex(w.service), sources=t.catalogue.sources)
    loop = Enrichment(
        t.ctx.requirements,
        retrieval,
        ledger,
        PlanTemplates({}),
        RoundBudget(
            frozenset({"calls"}),
            lambda plans: (quantity(len(plans)),),
            lambda results, upper: observation(len(results)),
        ),
    )
    manifest = AdapterManifest(
        **meta(w, "adp"),
        name="local",
        version="1",
        port="WorkflowEngine",
        capabilities=("checkpoints",),
        control_modes=(ctx.control_mode,),
        observable_fields=(),
        limitations=(),
    )
    async with transaction(w.database.store, ctx) as unit:
        await (await unit.repository(AdapterManifest)).append(manifest, 0)
    runtime = Runtime(
        settings=Settings(control_mode=ctx.control_mode),
        location="workshop",
        adapter=t.adapter,
        manifest=Ref("adapter", manifest.id, 1, ctx.tenant),
        access=WorkflowAccess(w.service, (service,)),
        options=OPTIONS,
        delivery=t.gate,
        calls=BudgetedCalls(ledger, {"completion": frozenset({"calls"})}),
        model=Script(),
        enrichment=loop,
        minimum=ctx.control_mode,
        label=STAGE,
        rounds=0 if case == "s2-missing" else 2,
        bounds=(quantity(1),),
        reviewer=reviewer,
        review_seconds=120,
        clarification_seconds=120,
        close_seconds=10,
    )
    for invalid in (replace(runtime, model=None), replace(runtime, location="")):
        with pytest.raises(ConfigurationError):
            Engine(invalid)
    engine = Engine(runtime)
    prompt = OriginalPrompt(
        **meta(w, "prm"),
        text=QUESTION
        if metrics
        else f"Which finding covers {t.s.subjects[0]} and {t.s.subjects[1]}?",
    )
    envelope = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        control_mode=ctx.control_mode,
        trace_id=ctx.trace_id,
    )
    create = CreateTask(
        **meta(w, "cmd"),
        prompt=reference(prompt),
        request=reference(envelope),
        idempotency_key="inspection",
    )
    op = await engine.tasks.create(
        ctx,
        create,
        prompt,
        envelope,
        t.s,
    )
    t.task = op.task
    assert op.status == "running"
    with pytest.raises(ConfigurationError):
        engine.sync(engine.tasks.read, ctx, op.task)
    if case == "cancelled":
        command = CancelTask(
            **meta(w, "cmd"), task=op.task, idempotency_key="withdraw", reason="Changed scope"
        )
        stopped = await engine.tasks.cancel(ctx, command)
        assert stopped.status == "cancelled" and not sent
        assert await engine.tasks.cancel(ctx, command) == stopped
        return
    budgets = [definition(w, op.task, level, 1) for level in ("task", "stage", "tenant")]
    for budget in budgets:
        await ledger.configure(w.request(), budget)
    command = RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="run")
    if case == "close":
        import anyio

        from eaief.kernel.errors import OperationTimeout, StorageConflict
        from eaief.ports.storage import require_lease

        entered = anyio.Event()
        leases = []

        async def pause(name, item):
            leases.append(item.lease)
            entered.set()
            await anyio.sleep_forever()

        async def worker():
            with pytest.raises(OperationTimeout):
                await engine.tasks.run(ctx, command)

        engine.tasks._drive = pause
        with anyio.fail_after(15):
            async with anyio.create_task_group() as group:
                group.start_soon(worker)
                await entered.wait()
                await engine.close()
        assert not engine.tasks._active and not sent
        with pytest.raises(ConfigurationError):
            await engine.tasks.run(ctx, command)
        async with transaction(w.database.store, ctx, False) as unit:
            with pytest.raises(StorageConflict):
                await require_lease(unit, leases[0])
        fresh = Engine(runtime)
        tick = await fresh.tasks.recover()
        assert tick.processed == (op.run,) and not tick.failed
        await fresh.close()
        return
    if case in {"rebuild", "still-invalid"}:
        from eaief.model import ContextBudget
        from eaief.model.context_address import context_ref

        project = t.ctx.project
        projections = []

        async def invalidate_first(caller, request):
            package = await project(caller, request)
            projections.append(context_ref(package))
            if len(projections) == 1:
                assert await t.ctx.invalidate(
                    w.request(), package.items[0].object_ref, "revoked"
                ) == (projections[0],)
                if case == "rebuild":
                    # A new destination ceiling changes the canonical input.
                    t.ctx.destinations[t.adapter] = replace(
                        t.ctx.destinations[t.adapter], budget=ContextBudget(maximum=64000)
                    )
            return package

        t.ctx.project = invalidate_first
    finished = await engine.tasks.run(ctx, command)
    if case == "still-invalid":
        assert len(projections) == 2 and projections[0] == projections[1]
        assert (await engine.tasks.read(ctx, op.task)).task.state == "blocked"
        assert not sent and not await rows(w, ModelObservation)
        return
    if case == "rebuild":
        assert len(projections) == len(set(projections)) == 2
        assert context_ref(t.package) == projections[-1]
    if case == "s2-clarify":
        from eaief.model import ClarifyTask, ResumeTask, StageCheckpoint

        view = await engine.tasks.read(ctx, op.task)
        assert view.task.state == "waiting_human" and view.waiting and not sent, view
        revised = await engine.tasks.clarify(
            ctx,
            ClarifyTask(
                **meta(w, "cmd"),
                task=op.task,
                question=view.waiting.id,
                answer="Yes",
                idempotency_key="confirm",
            ),
        )
        engine = Engine(runtime)
        finished = await engine.tasks.resume(
            ctx,
            ResumeTask(
                **meta(w, "cmd"),
                task=op.task,
                reason="Confirmed",
                idempotency_key="continue",
            ),
        )
        assert (await engine.tasks.read(ctx, op.task)).task.specification == reference(revised)
        marks = await rows(w, StageCheckpoint)
        for stage in ("RUN-05", "RUN-08", "RUN-11"):
            assert sorted(m.iteration for m in marks if m.stage == stage) == [0, 1], stage
    if case == "s2-missing":
        view = await engine.tasks.read(ctx, op.task)
        assert view.task.state == "blocked" and view.gaps, (finished, view)
        assert view.task.delivery is None and not sent
        from eaief.model import ResumeTask

        reopen = ResumeTask(
            **meta(w, "cmd"),
            task=op.task,
            reason="Check for new findings",
            idempotency_key="refresh",
        )
        blocked = await engine.tasks.resume(ctx, reopen)
        refreshed = await engine.tasks.read(ctx, op.task)
        assert refreshed.task.state == "blocked" and refreshed.gaps and not sent
        assert refreshed.task.revision == view.task.revision + 2
        assert await engine.tasks.resume(ctx, reopen) == blocked
        return
    assert finished.status == "completed", finished
    assert (
        await engine.operations.read(ctx, Ref("operation", op.id, op.revision, ctx.tenant))
        == finished
    )
    view = await engine.tasks.read(ctx, op.task)
    assert len(view.modes) == 1 and view.waiting is None
    assert await engine.tasks.run(ctx, command) == finished and len(sent) == 1
    assert all(subject in sent[0][0] for subject in t.s.subjects)
    (seen,) = await rows(w, ModelObservation)
    assert seen.output == sent[0][1]
    delivered = await engine.tasks.delivered(ctx, op.task)
    if answer:
        from eaief.model import Claim, ClaimAssessment
        from eaief.ports.delivery_storage import delivery_data

        ref = view.task.delivery
        async with transaction(w.database.store, ctx, write=False) as unit:
            data = await delivery_data(unit)
            row = await data.get(ref)
            measured = [
                (
                    await (await unit.repository(Claim)).get(item.claim),
                    await (await unit.repository(ClaimAssessment)).get(item.assessment),
                )
                for item in await data.claims(ref)
            ]
        assert row.raw_answer == seen.output
        assert row.disposition == delivered.disposition == key()[case]["disposition"]
        assert delivered.delivered_answer == (
            seen.output if row.disposition == "released" else None
        )
        await check_041(t, answer, ref, row, measured)
    elif metrics:
        assert delivered.disposition == "released" and delivered.delivered_answer == seen.output
        assert json.loads(delivered.delivered_answer)["parts"][0]["claim"]["value"] == t.expected
        if "earlier" in case:
            assert all(
                key not in sent[0][0]
                for key in (
                    "as_known_at_period_3",
                    "late_correction",
                    "components",
                    "change_at_period_3",
                )
            )
    elif case in {"supported", "rebuild"}:
        assert (view.task.state, view.task.outcome) == ("completed", "released")
        assert delivered.delivered_answer == seen.output
    else:
        assert (view.task.state, view.task.outcome) == ("partial", "withheld")
        assert delivered.delivered_answer is None
    for budget in budgets:
        assert await figures(ledger, w, budget) == (0, 1, False)
    await w.chain()
