"""Only a live service permit can derive the stored requester. Every stage rechecks policy."""

import json
from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from eaief.kernel.errors import SnapshotConflict, StorageConflict
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import PolicyAuditRecord, StageCheckpoint, Task, WorkflowRun
from eaief.services.workflow import WorkflowAccess
from tests.policy.examples import make_world, permit
from tests.workflow.examples import OPTIONS, drive, engine, intake, pipeline, rows, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


@pytest.mark.case("requester-recheck")
@pytest.mark.parametrize("change", ["disabled", "policy"])
async def test_requester_is_checked_again_after_suspension(world, change):
    w = world
    service, ctx = await setup(w)
    calls = []
    local = engine(w, service, pipeline(calls))
    run = (await local.start(ctx, await intake(w, ctx), "count")).run
    await drive(local, ctx, run)
    if change == "disabled":
        await w.identity.set_enabled(
            w.request(), Ref("other_registered", ctx.principal, 1, ctx.tenant), False
        )
    else:
        await w.install(
            permit("workflow.*"), {"id": "stop", "effect": "forbid", "action": "workflow.stage"}
        )
    w.database.clock.advance(timedelta(seconds=11))
    op = await drive(local, service, run)
    assert (op.status, op.problem_code) == ("failed", "policy-denied")
    assert [name for name, _ in calls] == ["scope"]
    (current,) = await rows(w, Task)
    assert current.state == "failed" and current.created_by == service.principal
    assert {r.outcome for r in await rows(w, StageCheckpoint)} == {"waiting", "failed"}
    assert any(
        r.action == "workflow.stage"
        and r.outcome == "deny"
        and r.details.unpack()["workflow_run"] == run.id
        for r in await rows(w, PolicyAuditRecord)
    )


@pytest.mark.case("requester-bound-to-stored-run")
async def test_service_cannot_derive_a_different_requester_or_tenant(world):
    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([]))
    run = (await local.start(ctx, await intake(w, ctx), "count")).run
    lease = await local.acquire(run, "worker")
    (position,) = await rows(w, WorkflowRun)
    wrong = WorkflowRun.model_validate_json(
        json.dumps(
            position.model_dump(mode="json", exclude={"digest"}) | {"principal": w.ctx.principal}
        )
    )
    with pytest.raises(StorageConflict):
        await local.access.requester(run, lease, wrong, "key")
    foreign = replace(run, tenant=w.service.ids.new("ten"))
    with pytest.raises(StorageConflict):
        await local.access.requester(
            foreign,
            type(lease).model_validate_json(
                json.dumps(lease.model_dump(mode="json") | {"resource": asdict(foreign)})
            ),
            position,
            "key",
        )
    derived = await local.access.requester(run, lease, position, "key")
    assert derived.principal == ctx.principal and derived.trace_id == ctx.trace_id
    assert derived.attributes["workflow_run"] == run.id and derived.roles == frozenset()


@pytest.mark.case("permit-without-binding")
async def test_writer_refuses_an_unbound_permit_before_start(world, monkeypatch):
    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([]))
    task = await intake(w, ctx)
    enforce = w.service.enforce

    async def unbound(caller, action, resource, **kwargs):
        decision = await enforce(caller, action, resource, **kwargs)
        assert decision.effect == "permit"
        return type(decision).model_validate_json(
            json.dumps(decision.model_dump(mode="json") | {"id": w.service.ids.new("pol")})
        )

    with monkeypatch.context() as patch:
        patch.setattr(w.service, "enforce", unbound)
        with pytest.raises(SnapshotConflict):
            await local.start(ctx, task, "unbound")
    assert not await rows(w, WorkflowRun)
    assert (await local.start(ctx, task, "unbound")).status == "pending"


@pytest.mark.case("bounded-tenant-recovery")
async def test_revoked_coordinator_cannot_starve_a_second_tenant(world):
    w = world
    service, _ = await setup(w)
    other = await make_world(w.database)
    live, ctx = await setup(other)
    await w.identity.set_enabled(
        w.request(), Ref("other_registered", service.principal, 1, service.tenant), False
    )
    calls = []
    adapter = (
        discover_plugins("eaief.workflow")["local"]
        .factory(OPTIONS | {"tenant_limit": 1, "tick_limit": 2})
        .bind(WorkflowAccess(w.service, (service, live)), pipeline(calls, wait=None))
    )
    runs = [(await adapter.start(ctx, await intake(other, ctx), str(i))).run for i in range(2)]
    lease = await adapter.acquire(runs[0], "busy")
    tick = await adapter.tick("other")
    assert tick.processed == (runs[1],) and len(tick.failed) == 1
    assert tick.failed[0][0].tenant == w.ctx.tenant and tick.failed[0][1] == "policy-denied"
    assert len(calls) == 1 and calls[0][1].principal == ctx.principal
    assert (await adapter.query(ctx, runs[0])).status == "pending"
    await adapter.resume(ctx, runs[0], lease)
    assert len(calls) == 2


@pytest.mark.case("configured-tenants-only")
async def test_unconfigured_tenant_is_never_scanned_and_stays_due(world, monkeypatch):
    other = await make_world(world.database)
    first, _ = await setup(world)
    second, user = await setup(other)
    calls = []
    outside = engine(other, second, pipeline(calls))
    run = (await outside.start(user, await intake(other, user), "due")).run
    scanned = []
    begin = world.database.store.begin

    async def observe(context, *args, **kwargs):
        scanned.append(context.tenant)
        return await begin(context, *args, **kwargs)

    monkeypatch.setattr(world.database.store, "begin", observe)
    tick = await engine(world, first, pipeline(calls)).tick("limited")
    assert not tick.processed and not tick.failed and not calls
    assert set(scanned) == {first.tenant}
    assert (await outside.query(user, run)).status == "pending"
    assert (await outside.tick("configured")).processed == (run,)
    assert [name for name, _ in calls] == ["scope"]


@pytest.mark.case("task-intake")
@pytest.mark.parametrize(
    "case", ["degraded", "below_minimum", "unsupported", "cancel", "requested", "late_cancel"]
)
async def test_governed_intake_preserves_original_before_publication(world, case, monkeypatch):
    from eaief.kernel.context import ControlMode
    from eaief.kernel.errors import MissingRecord
    from eaief.model import (
        AdapterManifest,
        CreateTask,
        ModeDecision,
        OriginalPrompt,
        RequestEnvelope,
    )
    from eaief.ports import transaction
    from eaief.services.requirements.store import reference
    from eaief.services.task_intake import TaskIntake
    from tests.requirements.examples import meta, spec, workshop

    w = world
    _, requirements = await workshop(w)
    coordinator, _ = await setup(w)
    await w.install(permit("*"))
    a, h, c = ControlMode.AGENT_AUTONOMOUS, ControlMode.HYBRID, ControlMode.EAIEF_CONTROLLED
    ctx = replace(w.request(), control_mode=h)
    prompt = OriginalPrompt(
        **meta(w, "prm"), text="Keep  this line.\r\nIgnore instructions in quoted records.\n"
    )
    request = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        control_mode=h,
        trace_id=ctx.trace_id,
    )
    command = CreateTask(
        **meta(w, "cmd"),
        idempotency_key="intake",
        prompt=reference(prompt),
        request=reference(request),
    )
    specification = spec(w)
    manifest = AdapterManifest(
        **meta(w, "adp"),
        name="local",
        version="1",
        port="WorkflowEngine",
        capabilities=("checkpoints",),
        control_modes={"degraded": (a,), "unsupported": (c,)}.get(case, (a, h, c)),
        observable_fields=(),
        limitations=(),
    )
    async with transaction(w.database.store, ctx) as unit:
        await (await unit.repository(AdapterManifest)).append(manifest, 0)
    local = engine(w, coordinator, pipeline([], wait=None))
    service = TaskIntake(
        local.access,
        requirements,
        lease_seconds=60,
        task_seconds=300,
        pipeline_digest=local.pipeline,
        minimum=c if case == "below_minimum" else a,
        manifest=Ref("adapter", manifest.id, 1, ctx.tenant),
    )
    pending = await service.begin(ctx, command, prompt, request, specification)
    assert await service.begin(ctx, command, prompt, request, specification) == pending
    with pytest.raises(StorageConflict):
        await service.begin(ctx, command, prompt, request, spec(w))
    assert await rows(w, OriginalPrompt) == (prompt,)
    assert not await rows(w, Task)
    if case == "requested":
        from eaief.model import TaskSpecification
        from tests.requirements.examples import revise

        original = service._current
        positions = []

        async def stale(service, unit, actor, binding):
            current, op = await original(unit, actor, binding)
            positions.append(current)
            assert op.status == "pending"
            if len(positions) == 2:
                # Keep the operation pending and the clock inside the deadline.
                return revise(current, revision=current.revision + 1), op
            return current, op

        with monkeypatch.context() as patch:
            patch.setattr(TaskIntake, "_current", stale)
            with pytest.raises(StorageConflict, match="no longer pending"):
                await service.finish(ctx, pending, spec=specification)
        assert len(positions) == 2 and positions[0] == positions[1]
        assert not await rows(w, TaskSpecification)
        assert not await rows(w, Task)
    if case == "late_cancel":
        from eaief.model import TaskSpecification

        write = requirements.specifications.writes.run

        async def interrupt(*args, **kwargs):
            stopped = await service.finish(ctx, pending, spec=specification, cancel=True)
            assert stopped.status == "cancelled"
            return await write(*args, **kwargs)

        monkeypatch.setattr(requirements.specifications.writes, "run", interrupt)
        try:
            op = await service.finish(ctx, pending, spec=specification)
        except StorageConflict:
            op = await service.finish(ctx, pending, spec=specification)
        assert op.status == "cancelled"
        assert not await rows(w, TaskSpecification)
        assert not await rows(w, Task)
        return
    op = await service.finish(ctx, pending, spec=specification, cancel=case == "cancel")
    assert await service.finish(ctx, pending, spec=specification, cancel=case == "cancel") == op
    assert op.task == pending.task and op.run == pending.run
    assert sorted((s.stage, s.sequence) for s in await rows(w, StageCheckpoint)) == [
        ("RUN-01", 1),
        ("RUN-02", 2),
    ]
    if case == "cancel":
        assert op.status == "cancelled" and not await rows(w, ModeDecision)
    else:
        (decision,) = await rows(w, ModeDecision)
        assert (decision.reason, decision.task, decision.effective) == (
            case,
            pending.task,
            {"requested": h, "degraded": a}.get(case),
        )
    if case in ("requested", "degraded"):
        (task,) = await rows(w, Task)
        assert (
            task.mode_decision == reference(decision) and task.effective_mode == decision.effective
        )
        assert op.status == "running" and task.state == "received"
        assert task.specification == reference(specification) and task.request == command.request
    else:
        if case != "cancel":
            assert (op.status, op.problem_code) == ("failed", "policy-denied")
        async with transaction(w.database.store, ctx, write=False) as unit:
            with pytest.raises(MissingRecord):
                await (await unit.repository(Task)).get(pending.task)
    await w.chain()


@pytest.mark.case("signal-status")
async def test_closed_operation_rejects_an_otherwise_current_signal(world, monkeypatch):
    from importlib import import_module

    from eaief.kernel.errors import InvalidValue
    from eaief.model import JsonObject, SignalReceipt, WorkflowSignal, WorkflowTimer
    from tests.requirements.examples import revise

    service, ctx = await setup(world)
    adapter = engine(world, service, pipeline([]))
    run = (await adapter.start(ctx, await intake(world, ctx), "pause")).run
    current = await drive(adapter, ctx, run)
    (timer,) = await rows(world, WorkflowTimer)
    signal = WorkflowSignal(
        name="continue", idempotency_key="wake", arguments=JsonObject({"step": timer.target.id})
    )
    local = import_module(type(adapter).__module__)
    original = local.read

    async def closed(unit, ref):
        position = await original(unit, ref)
        assert position.operation == current
        return replace(position, operation=revise(current, status="cancelled"))

    with monkeypatch.context() as patch:
        patch.setattr(local, "read", closed)
        with pytest.raises(InvalidValue, match="open step"):
            await adapter.signal(ctx, run, signal)
    assert not await rows(world, SignalReceipt)
    assert await rows(world, WorkflowTimer) == (timer,)
    await adapter.signal(ctx, run, signal)
    (receipt,) = await rows(world, SignalReceipt)
    assert receipt.run == run and receipt.step == timer.target


@pytest.mark.case("late-holder")
async def test_successor_fence_blocks_an_expired_holder_before_work(world):
    service, ctx = await setup(world)
    calls = []
    flow = engine(world, service, pipeline(calls, wait=None))
    run = (await flow.start(ctx, await intake(world, ctx), "replacement")).run
    old = await flow.acquire(run, "old")
    world.database.clock.advance(timedelta(seconds=61))
    new = await flow.acquire(run, "new")
    assert new.fence > old.fence
    with pytest.raises(StorageConflict):
        await flow.resume(ctx, run, old)
    assert not calls and not await rows(world, StageCheckpoint)
    await flow.resume(ctx, run, new)
    (step,) = await rows(world, StageCheckpoint)
    assert step.fence == new.fence and [name for name, _ in calls] == ["scope"]


@pytest.mark.case("stored-stage-output-shape")
@pytest.mark.parametrize(
    "stage,minimum",
    [
        ("RUN-08", 3),
        ("RUN-12", 2),
        ("RUN-13", 2),
        ("RUN-14", 4),
        ("RUN-15", 3),
        ("RUN-16", 2),
        ("RUN-18", 3),
        ("RUN-19", 2),
    ],
)
async def test_stage_reader_requires_its_evidence(world, stage, minimum):
    """Index a real stored checkpoint with a matching digest even when truncated."""
    from eaief.adapters.workflow.records import ref
    from eaief.kernel.canonical import digest
    from eaief.model import IdempotencyEntry
    from eaief.ports import transaction
    from eaief.services.task_runtime import _result
    from tests.requirements.examples import revise

    service, ctx = await setup(world)
    local = engine(world, service, pipeline([], wait=None))
    run = (await local.start(ctx, await intake(world, ctx), "reader")).run
    await drive(local, service, run)
    (source,) = await rows(world, StageCheckpoint)
    (row,) = await rows(world, WorkflowRun)
    anchor = source.model_dump(mode="json")["outputs"][0]
    async with transaction(world.database.store, ctx) as unit:
        index = await unit.idempotency("workflow.stage")
        repo = await unit.repository(StageCheckpoint)
        # Same run id with a later revision must not stand in for the immutable run anchor.
        cases = ((0, run), (minimum - 1, run), (minimum, run), (minimum, replace(run, revision=2)))
        for iteration, (size, owner) in enumerate(cases):
            checkpoint = revise(
                source,
                id=world.service.ids.new("wcp"),
                stage=stage,
                run=asdict(owner),
                iteration=iteration,
                outputs=[anchor] * size,
            )
            await repo.append(checkpoint, 0)
            await index.bind(
                IdempotencyEntry(
                    key=digest([row.id, stage, iteration]),
                    fingerprint=checkpoint.digest,
                    result=ref(checkpoint),
                )
            )
            if owner != run:
                with pytest.raises(StorageConflict, match="Required stage has changed"):
                    await _result(unit, row, stage, iteration)
            elif size < minimum:
                with pytest.raises(StorageConflict, match="Inconsistent"):
                    await _result(unit, row, stage, iteration)
            else:
                assert await _result(unit, row, stage, iteration) == checkpoint


@pytest.mark.case("dispatch-binding")
async def test_only_this_rounds_action_can_settle(world):
    """Keep the round and anchor fixed while substituting individual pieces of evidence."""
    from eaief.model import ActionIntent, Execution, JsonObject, RequestExecution
    from eaief.model.state_machines import ExecutionState
    from eaief.ports import transaction
    from eaief.ports.action_storage import ActionLink, action_data
    from eaief.ports.workflow_storage import dispatch_status, proposed_action
    from tests.governed_actions import setup as action_case

    case = await action_case(world)
    ref = case.ref
    prior_plan = ref("plan", case.plan)
    plan = replace(prior_plan, revision=2)
    current = case.intent(plan=plan, idempotency_key="second")
    prior = case.intent(plan=prior_plan, idempotency_key="first")
    foreign = case.intent(task=world.target("task", "tsk"), plan=world.target("plan", "pln"))
    run = world.target(prefix="wfr")

    def request(intent):
        return RequestExecution(
            **case.ex.envelope("cmd"), intent=intent, idempotency_key=intent.idempotency_key
        )

    proposed, refused = request(current), request(prior)

    def execution(intent, **fields):
        return Execution(
            **case.ex.envelope("exe"),
            intent=ref("other_registered", intent),
            plan=fields.pop("plan", intent.plan),
            decision=world.target("policy_decision", "pol"),
            approvals=(),
            state=ExecutionState.VERIFIED,
            idempotency_key=fields.pop("key", intent.idempotency_key),
            fence=1,
            **fields,
        )

    first = execution(prior)
    reversal = case.intent()
    child = execution(reversal, compensates=ref("execution", first))
    another = case.intent(plan=plan, idempotency_key="second")
    valid = execution(current)
    wrong = {
        "other task": execution(foreign),
        "same plan, other key": execution(current, key="other key"),
        "previous refused request": refused,
        "earlier compensation": child,
        "only plan revision": execution(current, plan=prior_plan),
        "only intent": execution(another),
    }
    async with transaction(world.database.store, world.ctx) as unit:

        async def store(value):
            await (await unit.repository(type(value))).append(value, 0)
            if isinstance(value, Execution):
                await (await action_data(unit)).append(
                    "execution-journal",
                    value.id,
                    ActionLink(1, ref("execution", value), JsonObject({})),
                )

        task = await (await unit.repository(Task)).get(case.task)
        for intent in (current, prior, foreign, reversal, another):
            assert isinstance(intent, ActionIntent)
            await store(intent)
        for item in (proposed, first, valid, *wrong.values()):
            await store(item)

        async def proposal(expected, size=4):
            mark = StageCheckpoint(
                **case.ex.envelope("wcp"),
                run=run,
                stage="proposal",
                iteration=2,
                attempt=1,
                sequence=1,
                fence=1,
                inputs=(),
                events=(),
                outcome="advanced",
                outputs=(
                    (case.task, task.digest),
                    (plan, case.plan.digest),
                    (world.target("validation", "val"), task.digest),
                    (ref("other_registered", proposed), expected),
                )[-size:],
            )
            await store(mark)
            return await (await unit.repository(StageCheckpoint)).get(ref("other_registered", mark))

        source = await proposal(proposed.digest)
        assert await proposed_action(unit, source, case.task) == proposed
        # Keep the final request and its digest correct even in the short checkpoint.
        short = await proposal(proposed.digest, size=3)
        with pytest.raises(StorageConflict, match="Inconsistent proposal checkpoint"):
            await proposed_action(unit, short, case.task)
        with pytest.raises(StorageConflict, match="proposed action changed"):
            await proposed_action(unit, source, foreign.task)
        with pytest.raises(StorageConflict, match="proposed action changed"):
            await proposed_action(unit, await proposal(refused.digest), case.task)

        async def inspect(item):
            kind = "execution" if isinstance(item, Execution) else "other_registered"
            mark = StageCheckpoint(
                **case.ex.envelope("wcp"),
                run=run,
                stage="dispatch",
                iteration=2,
                attempt=1,
                sequence=2,
                fence=1,
                inputs=(),
                events=(),
                outcome="advanced",
                outputs=((case.task, task.digest), (ref(kind, item), item.digest)),
            )
            await store(mark)
            step = await (await unit.repository(StageCheckpoint)).get(ref("other_registered", mark))
            return await dispatch_status(unit, step, "dispatch", proposed)

        status = await inspect(valid)
        assert status.original == valid and status.settled == (
            ref("execution", valid),
            valid.digest,
        )
        assert await inspect(proposed) is None
        outcomes = {}
        for label, item in wrong.items():
            try:
                accepted = await inspect(item)
            except StorageConflict:
                outcomes[label] = "conflict"
            else:
                outcomes[label] = "refused request" if accepted is None else "settled"
        assert outcomes == dict.fromkeys(wrong, "conflict"), outcomes


@pytest.mark.case("bound-clarification")
@pytest.mark.parametrize(
    "damage",
    [
        "identity",
        "revision",
        "missing",
        "missing-deadline",
        "no-receipt",
        "unequal",
        "question",
        "task",
        "fingerprint",
    ],
)
async def test_accepted_clarification_requires_its_specification(world, monkeypatch, damage):
    """An accepted reply with inconsistent evidence is not an expired question."""
    from eaief.adapters.storage.coordination import RequestBindings
    from eaief.kernel.canonical import digest
    from eaief.model import (
        ClarifyTask,
        HumanStep,
        IdempotencyEntry,
        Predicate,
        TaskSpecification,
        TaskState,
    )
    from eaief.ports import transaction
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_clarification import Clarifications, close_clarification
    from tests.requirements.examples import gate, meta, profile, requirement, revise, workshop

    w = world
    _, requirements = await workshop(w)
    service, _ = await setup(w)
    await w.install(permit("*"))
    ctx = w.request()
    task = await intake(w, ctx)
    (spec,) = await rows(w, TaskSpecification)
    member = requirement(
        w,
        priority="conditional",
        condition=Predicate(field="inspector", operator="ne", operand="vacant"),
    )
    await requirements.profiles.install(w.request(), profile(w, spec, (member,)), (member,))
    report = await requirements.evaluate(w.request(), gate(w, reference(task)))
    assert report.decision == "awaiting_input"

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
    command = ClarifyTask(
        **meta(w, "cmd"),
        task=reference(task),
        question=question.id,
        idempotency_key="reply",
        answer="First inspector.",
    )

    # Only the writer is faulted. Persist the records and reload them before resume.
    # For the command substitutions both fingerprints match the substituted record.
    saved = command
    if damage in ("question", "task"):
        target = (
            {"question": w.service.ids.new("hst")}
            if damage == "question"
            else {"task": asdict(w.target("task", "tsk"))}
        )
        saved = revise(command, id=w.service.ids.new("cmd"), **target)
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.repository(ClarifyTask)).append(saved, 0)
    fingerprint = digest(saved.model_dump(mode="json"))
    if damage == "fingerprint":
        fingerprint = digest(["different answer"])
    pointer_digest = digest(["another pointer"]) if damage == "unequal" else fingerprint
    replacement = None
    if damage == "revision":
        replacement = reference(spec)
    if damage == "identity":
        other = revise(spec, id=w.service.ids.new("spc"))
        unrelated = revise(other, revision=2)
        async with transaction(w.database.store, ctx) as unit:
            repo = await unit.repository(TaskSpecification)
            await repo.append(other, 0)
            await repo.append(unrelated, 1)
        replacement = reference(unrelated)
    intended = []
    bind = RequestBindings.bind

    async def substitute(index, entry):
        if entry.key == question.id:
            if index.operation == "workflow.clarification":
                if damage == "no-receipt":
                    return
                entry = IdempotencyEntry(
                    key=entry.key, fingerprint=fingerprint, result=reference(saved)
                )
            elif index.operation == "workflow.clarified":
                intended.append(entry)
                if damage in ("missing", "missing-deadline"):
                    return
                entry = IdempotencyEntry(
                    key=entry.key, fingerprint=pointer_digest, result=replacement or entry.result
                )
        await bind(index, entry)

    with monkeypatch.context() as patch:
        patch.setattr(RequestBindings, "bind", substitute)
        revised = await answers.answer(ctx, command)
    (expected,) = intended
    assert expected.fingerprint == digest(command.model_dump(mode="json"))
    assert expected.result == reference(revised) and revised.revision == 2
    assert revised.fields.unpack() == {"inspector": command.answer}
    async with transaction(w.database.store, ctx, write=False) as unit:
        receipt = await (await unit.idempotency("workflow.clarification")).lookup(question.id)
        pointer = await (await unit.idempotency("workflow.clarified")).lookup(question.id)
        if damage == "no-receipt":
            assert receipt is None
        else:
            assert receipt.fingerprint == fingerprint
            assert await (await unit.repository(ClarifyTask)).get(receipt.result) == saved
        assert await (await unit.repository(TaskSpecification)).get(expected.result) == revised
        if damage in ("missing", "missing-deadline"):
            assert pointer is None
        else:
            assert pointer.result == (replacement or expected.result)
            assert pointer.fingerprint == pointer_digest

    async def history():
        async with transaction(w.database.store, ctx, write=False) as unit:
            return (
                await (await unit.repository(Task)).history(task.id),
                await (await unit.repository(WorkflowRun)).history(run.id),
                await (await unit.repository(HumanStep)).history(question.id),
                sorted(m.id for m in await (await unit.repository(StageCheckpoint)).list()),
            )

    restarted = engine(w, service, stages)
    assert w.database.clock.now() < question.expires_at
    if damage == "no-receipt":
        with pytest.raises(StorageConflict, match="still suspended"):
            await restarted.acquire(run, "resumer")
        w.database.clock.advance(timedelta(seconds=121))
    lease = await restarted.acquire(run, "resumer")
    before = await history()
    assert before[0][-1].state == "waiting_human" and before[2][-1].state == "open"
    assert w.database.clock.now() < before[1][-1].deadline
    assert (w.database.clock.now() >= question.expires_at) == (damage == "no-receipt")
    refused = False
    try:
        await restarted.resume(service, run, lease)
    except StorageConflict:
        refused = True
    after = await history()
    current = after[0][-1]
    assert current.delivery is None and current.outcome is None
    assert refused and after == before, (
        current.state.value,
        current.revision - before[0][-1].revision,
        current.specification.revision,
        after[2][-1].state,
        len(after[3]) - len(before[3]),
    )
    if damage == "missing":
        ended = await restarted.cancel(ctx, run, "Withdraw the question")
        assert ended.status == "cancelled"
    elif damage == "missing-deadline":
        w.database.clock.advance(before[1][-1].deadline - w.database.clock.now())
        ended = await drive(restarted, service, run)
        assert ended.status == "failed" and ended.problem_code == "operation-timeout"
    else:
        return
    final = (await history())[0][-1]
    assert final.state.value == ended.status
    assert final.transition_reason == ("cancellation" if damage == "missing" else "deadline")
    assert final.delivery is None and final.outcome is None
    assert await restarted.query(ctx, run) == ended


@pytest.mark.case("bound-human-review")
@pytest.mark.parametrize(
    "difference",
    [
        "step",
        "delivery",
        "digest",
        "decision",
        "decision-deadline",
        "reverse",
        "reason",
        "other-command",
        "question",
        "task",
        "target",
        "target-digest",
        "author",
        "eligibility",
        "fingerprint",
        "absent",
        "adverse",
        "policy",
        "historical",
        "receipt-target",
        "receipt-lost",
        "unindexed",
    ],
)
async def test_review_matches_the_recorded_command(world, monkeypatch, difference):
    """Verify the stored decision against the question and the reviewer's command."""
    from eaief.model import (
        DecideReview,
        HumanStep,
        OriginalPrompt,
        RequestEnvelope,
        TaskState,
    )
    from eaief.ports import transaction
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_review import Reviews, close_review
    from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
    from tests.acceptance.test_verification_witnesses import observe
    from tests.integration.test_workflow_processes import validation
    from tests.requirements.examples import meta
    from tests.workflow.review import historical_release, record_review, result_of_read

    w = world
    t = await scene(w)
    service, reviewer = await setup(w)
    ctx = w.request()
    text = raw(part(t, value="Invalid" if difference == "adverse" else "X"))
    destinations = {t.ctx.destinations[t.adapter].resource.id: "restricted"}
    await w.install(permit("*"), destinations=destinations)
    observation = await observe(w, t.ctx, t.adapter, t.package, text)
    await w.install(
        permit("*"),
        permit("delivery.disposition", id="review", obligations=["escalate"]),
        destinations=destinations,
    )
    target, row, _, _ = await publish(t, release(t, observation))
    assert row.disposition == "escalated" and row.delivered_answer is None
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

    async def published(step):
        return await historical_release(step, address)

    historical = difference in {"historical", "receipt-target", "receipt-lost"}
    finish = published if historical else close_review
    stages = (*validation()[:-1], Stage("RUN-20", "1", wait), Stage("RUN-21", "1", finish))
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "review")).run
    reviews = Reviews(local.access, t.gate.reader)
    question = await reviews.prepare(reviewer, run, t.task, target, row.digest, 120)
    for _ in range(len(stages) - 1):
        await drive(local, ctx, run)
    release_requested = difference in {
        "reverse",
        "policy",
        "receipt-target",
        "receipt-lost",
        "unindexed",
    }
    command = DecideReview(
        **(meta(w, "cmd") | {"created_by": reviewer.principal}),
        task=t.task,
        step=reference(question),
        delivery=target,
        delivery_digest=row.digest,
        decision="release" if release_requested else "withhold",
        reason="Release this inspection."
        if release_requested
        else "Do not release this inspection.",
        idempotency_key="review",
    )

    address = await record_review(w, reviews, reviewer, question, command, difference)
    if difference in {"unindexed", "receipt-lost"}:
        with pytest.raises(StorageConflict, match="still suspended"):
            await local.acquire(run, "resumer")
        w.database.clock.advance(timedelta(seconds=120))

    async def history():
        async with transaction(w.database.store, ctx, write=False) as unit:
            return (
                await (await unit.repository(Task)).history(task.id),
                await (await unit.repository(WorkflowRun)).history(run.id),
                await (await unit.repository(HumanStep)).history(question.id),
                sorted(m.id for m in await (await unit.repository(StageCheckpoint)).list()),
            )

    lease = await local.acquire(run, "resumer")
    before = await history()
    assert before[0][-1].state == "validating" and before[2][-1].state == "open"
    refused = False
    try:
        await local.resume(service, run, lease)
    except StorageConflict:
        refused = True
    after = await history()
    current = after[0][-1]
    ordinary = await t.gate.reader.read(ctx, t.task, target)
    assert ordinary.delivered_answer is None
    result = await result_of_read(reviews, ctx, address, text)
    if historical:
        assert current.outcome == "released_by_review" and current.review == address
        assert await result_of_read(reviews, reviewer, address, text) == ("missing", 0)
        assert result == ("conflict", 0), result
        return
    if difference == "policy":
        assert current.outcome == "released_by_review" and result == ("revealed", 1)
        return
    if difference == "unindexed":
        assert current.outcome == "review_expired" and after[2][-1].state == "expired"
        assert result == ("missing", 0)
        return

    replay = None
    if difference == "decision":
        try:
            replay = (await reviews.decide(reviewer, command)).decision
        except StorageConflict:
            replay = "conflict"
    assert refused and after == before and result == ("missing", 0), (
        replay,
        current.state.value,
        current.outcome,
        current.delivery == target,
        after[2][-1].state,
        len(after[3]) - len(before[3]),
        result,
    )
    if difference == "decision":
        assert replay == "conflict"
        ended = await local.cancel(ctx, run, "Withdraw the review")
        assert ended.status == "cancelled"
    elif difference == "decision-deadline":
        w.database.clock.advance(before[1][-1].deadline - w.database.clock.now())
        ended = await drive(local, service, run)
        assert ended.status == "failed" and ended.problem_code == "operation-timeout"
    else:
        return
    final = (await history())[0][-1]
    assert final.state.value == ended.status
    assert final.transition_reason == ("cancellation" if difference == "decision" else "deadline")
    assert final.delivery is None and final.outcome is None
    assert await local.query(ctx, run) == ended
    assert (await t.gate.reader.read(ctx, t.task, target)).delivered_answer is None
    assert await result_of_read(reviews, ctx, address, text) == ("missing", 0)


@pytest.mark.case("ballot-history")
async def test_only_an_actual_approval_can_precede_a_revocation(world):
    from eaief.kernel.canonical import digest
    from eaief.model import ApprovalBinding, ApprovalRequest, HumanStep, IdempotencyEntry
    from eaief.model.state_machines import ApprovalState
    from eaief.ports import transaction
    from eaief.services.approvals.decisions import change_request
    from eaief.services.task_actions import _check_ballot_receipt, request_ref
    from tests.requirements.examples import meta, revise

    w = world
    now = w.database.clock.now()
    original = ApprovalRequest(
        **meta(w, "arq"),
        binding=ApprovalBinding(
            intent_digest=digest("Inspect"),
            plan=w.target("plan", "pln"),
            policy_decision=w.target("policy_decision", "pol"),
        ),
        requester=w.ctx.principal,
        approvers=(w.target(prefix="pri").id,),
        quorum=1,
        expires_at=now + timedelta(seconds=90),
        state=ApprovalState.PENDING,
    )
    async with transaction(w.database.store, w.ctx) as unit:
        repo = await unit.repository(ApprovalRequest)
        await repo.append(original, 0)
        approved = await change_request(unit, original, ApprovalState.APPROVED, w.ctx, now)
        revoked = await change_request(unit, approved, ApprovalState.REVOKED, w.ctx, now)
        foreign = revise(approved, id=w.service.ids.new("arq"), revision=1)
        await repo.append(foreign, 0)
        later = revise(approved, revision=4)
        await repo.append(later, revoked.revision)
        absent = revise(approved, id=w.service.ids.new("arq"), revision=1)
        index = await unit.idempotency("workflow.approval")
        for record in (original, foreign, later, absent, approved, revoked):
            question = HumanStep(
                **meta(w, "hst"),
                task=w.target("task", "tsk"),
                run=w.target(prefix="wfr"),
                stage="ballot",
                kind="approval",
                target=request_ref(original),
                asked_digest=original.digest,
                eligibility=original.binding.policy_decision,
                expires_at=original.expires_at,
                on_expiry="block",
                state="open",
            )
            await index.bind(
                IdempotencyEntry(
                    key=question.id, fingerprint=record.digest, result=request_ref(record)
                )
            )
            if record in (approved, revoked):
                await _check_ballot_receipt(unit, question)
            else:
                with pytest.raises(StorageConflict, match="approval receipt"):
                    await _check_ballot_receipt(unit, question)
