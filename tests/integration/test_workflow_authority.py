"""Only a live service permit can derive the stored requester. Every stage rechecks policy."""

import json
import re
from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from eaief.kernel.context import ControlMode
from eaief.kernel.errors import SnapshotConflict, StorageConflict
from eaief.kernel.plugins import discover_plugins
from eaief.kernel.refs import Ref
from eaief.model import PolicyAuditRecord, StageCheckpoint, Task, WorkflowRun
from eaief.services.workflow import WorkflowAccess
from tests.policy.examples import make_world, permit
from tests.workflow.examples import OPTIONS, drive, engine, intake, pipeline, rows, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A5")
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


@pytest.mark.ac("WP13-A3")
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


@pytest.mark.ac("WP13-A3")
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


@pytest.mark.ac("WP13-A3")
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


@pytest.mark.ac("WP13-A3")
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


@pytest.mark.ac("WP13-A1", "WP13-A4")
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


async def _pending_intake(w, *, digest=None):
    """Begin one governed intake and return its service, request and binding."""
    from eaief.model import AdapterManifest, CreateTask, OriginalPrompt, RequestEnvelope
    from eaief.ports import transaction
    from eaief.services.requirements.store import reference
    from eaief.services.task_intake import TaskIntake
    from tests.requirements.examples import meta, spec, workshop

    _, requirements = await workshop(w)
    coordinator, _ = await setup(w)
    await w.install(permit("*"))
    ctx = w.request()
    prompt = OriginalPrompt(**meta(w, "prm"), text="Count the inspected components.")
    request = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        control_mode=ctx.control_mode,
        trace_id=ctx.trace_id,
    )
    command = CreateTask(
        **meta(w, "cmd"),
        idempotency_key="intake",
        prompt=reference(prompt),
        request=reference(request),
    )
    manifest = AdapterManifest(
        **meta(w, "adp"),
        name="local",
        version="1",
        port="WorkflowEngine",
        capabilities=("checkpoints",),
        control_modes=tuple(ControlMode),
        observable_fields=(),
        limitations=(),
    )
    async with transaction(w.database.store, ctx) as unit:
        await (await unit.repository(AdapterManifest)).append(manifest, 0)
    local = engine(w, coordinator, pipeline([], wait=None))

    def service(pipeline_digest):
        return TaskIntake(
            local.access,
            requirements,
            lease_seconds=60,
            task_seconds=300,
            pipeline_digest=pipeline_digest,
            minimum=ControlMode.AGENT_AUTONOMOUS,
            manifest=Ref("adapter", manifest.id, 1, ctx.tenant),
        )

    intake_service = service(local.pipeline)
    specification = spec(w)
    pending = await intake_service.begin(ctx, command, prompt, request, specification)
    return service, intake_service, ctx, pending, specification


@pytest.mark.ac("WP13-A4")
@pytest.mark.case("create-replay-binding")
@pytest.mark.parametrize(
    "change", ["principal", "task", "operation", "run", "pipeline", "request", "control"]
)
async def test_create_replay_requires_its_binding(world, change):
    """200.6: the replayed create binding must still name this requester, task and request."""
    from eaief.adapters.workflow.records import ref
    from eaief.model import Operation
    from eaief.ports import transaction
    from eaief.ports.workflow_storage import workflow_data
    from tests.requirements.examples import revise

    w = world
    service, intake_service, ctx, pending, specification = await _pending_intake(w)
    binding, actor, used = pending, ctx, intake_service
    if change == "principal":
        other = w.target(prefix="pri")
        await w.identity.create_principal(w.request(), other, "Second requester")
        actor = replace(w.request(), principal=other.id)
    elif change == "task":
        binding = replace(pending, task=replace(pending.task, id=w.service.ids.new("tsk")))
    elif change == "operation":
        binding = replace(
            pending, operation=replace(pending.operation, id=w.service.ids.new("opr"))
        )
    elif change == "request":
        binding = replace(pending, request=replace(pending.request, id=w.service.ids.new("req")))
    elif change == "pipeline":
        used = service("0" * 64)
    elif change == "run":
        # A stored operation revision that names another run, reached by the run's current head.
        (position,) = await rows(w, WorkflowRun)
        (operation,) = await rows(w, Operation)
        async with transaction(w.database.store, ctx) as unit:
            moved = revise(
                operation,
                revision=operation.revision + 1,
                run=asdict(replace(pending.run, id=w.service.ids.new("wfr"))),
            )
            await (await unit.repository(Operation)).append(moved, operation.revision)
            later = revise(position, revision=position.revision + 1, operation=asdict(ref(moved)))
            await (await unit.repository(WorkflowRun)).append(later, position.revision)
            await (await workflow_data(unit)).track(later, None)
    if change == "control":
        op = await used.finish(actor, binding, spec=specification)
        assert op.status == "running"
        assert await used.finish(actor, binding, spec=specification) == op
        return
    message = (
        "The intake request changed." if change == "request" else "The intake binding changed."
    )
    with pytest.raises(StorageConflict, match=message):
        await used.finish(actor, binding, spec=specification)
    assert not await rows(w, Task)


@pytest.mark.ac("WP13-A3", "WP13-A5")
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


@pytest.mark.ac("WP13-A3", "WP13-A10")
@pytest.mark.case("engine-binds-run-principal")
async def test_engine_refuses_another_principal_of_the_tenant(world):
    """M-1 (210.4): query, signal and cancel by a second requester of the same tenant."""
    from eaief.kernel.errors import PolicyDenied
    from eaief.model import JsonObject, Operation, SignalReceipt, WorkflowSignal, WorkflowTimer
    from tests.workflow.examples import stranger

    service, ctx = await setup(world)
    other = await stranger(world, ctx)
    adapter = engine(world, service, pipeline([]))
    run = (await adapter.start(ctx, await intake(world, ctx), "pause")).run
    current = await drive(adapter, ctx, run)
    (timer,) = await rows(world, WorkflowTimer)
    wake = WorkflowSignal(
        name="continue", idempotency_key="wake", arguments=JsonObject({"step": timer.target.id})
    )
    kinds = (Operation, Task, WorkflowRun, WorkflowTimer, SignalReceipt)

    async def state():
        return [await rows(world, kind) for kind in kinds]

    before = await state()
    raw = {}
    for name, call in (
        ("query", lambda: adapter.query(other, run)),
        ("signal", lambda: adapter.signal(other, run, wake)),
        ("cancel", lambda: adapter.cancel(other, run, "Stop another requester's task")),
    ):
        try:
            result = await call()
            raw[name] = {"returned": getattr(result, "status", result)}
        except Exception as exc:
            raw[name] = {"raised": type(exc).__name__}
    after = await state()
    print("RAW-M1", json.dumps({"raw": raw, "unchanged": after == before}))
    assert raw == {name: {"raised": "PolicyDenied"} for name in ("query", "signal", "cancel")}
    assert after == before
    # The owner's own calls are the positive control.
    assert await adapter.query(ctx, run) == current
    await adapter.signal(ctx, run, wake)
    assert len(await rows(world, SignalReceipt)) == 1
    cancelled = await adapter.cancel(ctx, run, "Stop my task")
    assert (cancelled.status, cancelled.problem_code) == ("cancelled", "cancelled")
    with pytest.raises(PolicyDenied):
        await adapter.cancel(other, run, "Stop another requester's task")


@pytest.mark.ac("WP13-A3")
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


@pytest.mark.ac("WP13-A2")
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
        # 200.6: the entry must name this stage and iteration, and its fingerprint the record.
        other = "RUN-02" if stage != "RUN-02" else "RUN-01"
        changes = ({"stage": other}, {"iteration": 40}, {"fingerprint": digest(["other"])})
        for iteration, change in enumerate(changes, start=len(cases)):
            fields = {k: v for k, v in change.items() if k != "fingerprint"}
            checkpoint = revise(
                source,
                id=world.service.ids.new("wcp"),
                run=asdict(run),
                outputs=[anchor] * minimum,
                **({"stage": stage, "iteration": iteration} | fields),
            )
            await repo.append(checkpoint, 0)
            await index.bind(
                IdempotencyEntry(
                    key=digest([row.id, stage, iteration]),
                    fingerprint=change.get("fingerprint", checkpoint.digest),
                    result=ref(checkpoint),
                )
            )
            with pytest.raises(StorageConflict, match="Required stage has changed"):
                await _result(unit, row, stage, iteration)
        with pytest.raises(StorageConflict, match="Required stage output unavailable"):
            await _result(unit, row, stage, len(cases) + len(changes))


@pytest.mark.ac("WP13-A8")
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


@pytest.mark.ac("WP13-A5")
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


@pytest.mark.ac("WP13-A1")
@pytest.mark.case("service-configuration")
async def test_workflow_services_refuse_incoherent_configuration(world):
    """185.7: coordinators need one context per tenant; intake needs one store and positive bounds."""
    from eaief.adapters.policy.builtin import BuiltinEngine
    from eaief.adapters.storage import SQLStore
    from eaief.kernel.errors import ConfigurationError
    from eaief.services.policy import Enforcement
    from eaief.services.requirements import Requirements
    from eaief.services.task_intake import TaskIntake

    w = world
    first = w.request()
    second = replace(w.request(), principal=w.target(prefix="pri").id)
    # workflow-31.1 (no coordinator) and workflow-31.2 (two coordinators for one tenant).
    for coordinators in ((), (first, second)):
        with pytest.raises(ConfigurationError, match="exactly one workflow coordinator per served"):
            WorkflowAccess(w.service, coordinators)
    access = WorkflowAccess(w.service, (first,))
    assert access.coordinators == (first,)
    clock = w.database.clock
    elsewhere = Enforcement(
        SQLStore(w.database.store.engine, clock), clock, lambda: BuiltinEngine(clock)
    )
    shared = Requirements(w.service, None)

    def build(requirements, **bounds):
        return TaskIntake(
            access,
            requirements,
            **(dict(lease_seconds=60, task_seconds=300) | bounds),
            pipeline_digest="0" * 64,
            minimum=ControlMode.AGENT_AUTONOMOUS,
            manifest=w.target(prefix="adp"),
        )

    # task_intake-106.1 (another store) and task_intake-106.2 (a non-positive bound).
    for requirements, bounds in (
        (Requirements(elsewhere, None), {}),
        (shared, {"lease_seconds": 0}),
        (shared, {"task_seconds": -1}),
    ):
        with pytest.raises(ConfigurationError, match="needs a shared store and positive bounds"):
            build(requirements, **bounds)
    assert build(shared).access is access


def _request_rows(w, actor, key, *, linked=None, stated=None, **claims):
    """A prompt, its envelope and a create command owned by ``actor``, optionally inconsistent."""
    from eaief.model import CreateTask, OriginalPrompt, RequestEnvelope
    from eaief.services.requirements.store import reference
    from tests.requirements.examples import meta

    def owned(prefix):
        return meta(w, prefix) | {"created_by": actor.principal}

    prompt = OriginalPrompt(**owned("prm"), text="Count the inspected components.")
    linked = linked or reference(prompt)
    envelope = RequestEnvelope(
        **owned("req"),
        **(
            dict(
                prompt=stated or linked,
                principal=actor.principal,
                purpose=actor.purpose,
                control_mode=actor.control_mode,
                trace_id=actor.trace_id,
            )
            | claims
        ),
    )
    command = CreateTask(
        **owned("cmd"), idempotency_key=key, prompt=linked, request=reference(envelope)
    )
    return command, prompt, envelope


@pytest.mark.ac("WP13-A4")
@pytest.mark.case("intake-authenticated-request")
async def test_intake_begin_requires_the_authenticated_request(world):
    """185.7: each disjunct of task_intake-182 refuses before any run is written."""
    from eaief.kernel.errors import InvalidValue
    from tests.requirements.examples import revise

    w = world
    _, service, ctx, pending, specification = await _pending_intake(w)
    coordinator = replace(service.access.coordinators[0], request_id=w.service.ids.new("req"))
    elsewhere = w.target(prefix="prm")
    before = await rows(w, WorkflowRun)

    def authored(rows_):
        command, prompt, envelope = rows_
        return revise(command, created_by=coordinator.principal), prompt, envelope

    def misdirected(rows_):
        command, prompt, envelope = rows_
        other = replace(command.request, id=w.service.ids.new("req"))
        return revise(command, request=asdict(other)), prompt, envelope

    cases = {
        "182.1-author": (ctx, authored(_request_rows(w, ctx, "author"))),
        "182.2-request": (ctx, misdirected(_request_rows(w, ctx, "request"))),
        "182.3-prompt": (ctx, _request_rows(w, ctx, "prompt", linked=elsewhere)),
        "182.4-envelope-prompt": (ctx, _request_rows(w, ctx, "stated", stated=elsewhere)),
        "182.5-claims": (ctx, _request_rows(w, ctx, "claims", purpose="Another purpose")),
        "182.6-coordinator": (coordinator, _request_rows(w, coordinator, "coordinator")),
    }
    for name, (actor, (command, prompt, envelope)) in cases.items():
        with pytest.raises(
            InvalidValue, match=re.escape("Intake must match the authenticated request.")
        ):
            await service.begin(actor, command, prompt, envelope, specification)
        assert await rows(w, WorkflowRun) == before, name
    fresh = await service.begin(ctx, *_request_rows(w, ctx, "fresh"), specification)
    assert fresh.run != pending.run and len(await rows(w, WorkflowRun)) == len(before) + 1


@pytest.mark.ac("WP13-A4")
@pytest.mark.case("intake-finish-binding")
async def test_intake_finish_requires_its_binding_and_a_pending_current_run(world, monkeypatch):
    """185.7: task_intake-291, 309.2, 309.3, 320 and 349 each refuse before a task exists."""
    from eaief.kernel.errors import ConfigurationError
    from eaief.model import JsonObject, TaskSpecification
    from eaief.ports import transaction
    from eaief.services.requirements.store import reference
    from eaief.services.task_intake import TaskIntake
    from tests.requirements.examples import revise, spec

    w = world
    _, service, ctx, pending, specification = await _pending_intake(w)
    specifications = service.requirements.specifications

    async def tasks():
        return {t.id for t in await rows(w, Task)}

    async def specified():
        return {s.id for s in await rows(w, TaskSpecification)}

    # task_intake-291.2: the finish arguments differ from the bound create arguments.
    with pytest.raises(StorageConflict, match=re.escape("The create arguments changed.")):
        await service.finish(ctx, pending, spec=spec(w))
    # task_intake-291.1: the create binding is absent (only reachable by hiding the lookup).
    async with transaction(w.database.store, ctx, write=False) as unit:
        bindings = type(await unit.idempotency("workflow.create"))
    lookup = bindings.lookup

    async def absent(self, key):
        return None if self.operation == "workflow.create" else await lookup(self, key)

    with monkeypatch.context() as patch:
        patch.setattr(bindings, "lookup", absent)
        with pytest.raises(StorageConflict, match=re.escape("The create arguments changed.")):
            await service.finish(ctx, pending, spec=specification)
    # task_intake-309.2: the same run position, but its operation is no longer pending.
    current = TaskIntake._current
    seen = []

    async def settled(self, unit, actor, binding):
        position, operation = await current(self, unit, actor, binding)
        seen.append(operation.status)
        if len(seen) == 2:
            return position, revise(operation, status="running")
        return position, operation

    with monkeypatch.context() as patch:
        patch.setattr(TaskIntake, "_current", settled)
        with pytest.raises(StorageConflict, match=re.escape("The intake is no longer pending.")):
            await service.finish(ctx, pending, spec=specification)
    assert seen == ["pending", "pending"] and not await specified()
    # task_intake-349.1: a later specification supersedes the one this finish resolved.
    submit = specifications.submit_bound

    async def superseded(child, task, fingerprint, prepare, *, initial=False):
        resolved = await submit(child, task, fingerprint, prepare, initial=initial)
        later = revise(resolved, revision=2, objective="Determine a later finding.")
        async with transaction(w.database.store, child) as unit:
            await (await unit.repository(TaskSpecification)).append(later, 1)
            await (await unit.security()).put(
                "task-specification", task.id, JsonObject(asdict(reference(later)))
            )
        return resolved

    with monkeypatch.context() as patch:
        patch.setattr(specifications, "submit_bound", superseded)
        with pytest.raises(StorageConflict, match=re.escape("The specification was superseded.")):
            await service.finish(ctx, pending, spec=specification)
    assert specification.id in await specified() and not await tasks()
    # Positive control: an unaltered intake publishes its task.
    command, prompt, envelope = _request_rows(w, ctx, "control")
    control_spec = spec(w)
    control = await service.begin(ctx, command, prompt, envelope, control_spec)
    op = await service.finish(ctx, control, spec=control_spec)
    assert op.status == "running" and await tasks() == {control.task.id}
    # task_intake-320: neither a specification nor a budget; the error becomes the outcome.
    command, prompt, envelope = _request_rows(w, ctx, "unbudgeted")
    unbudgeted = await service.begin(ctx, command, prompt, envelope, None)
    raised = []
    init = ConfigurationError.__init__

    def observe(self, *args, **kwargs):
        raised.append(args)
        init(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ConfigurationError, "__init__", observe)
        op = await service.finish(ctx, unbudgeted, spec=None)
    assert raised == [("A model-assisted task needs a budget.",)]
    assert (op.status, op.problem_code) == ("failed", "invalid-configuration")
    assert await tasks() == {control.task.id}
    # task_intake-309.3: the run deadline passed before the specification was submitted.
    command, prompt, envelope = _request_rows(w, ctx, "late")
    late_spec = spec(w)
    late = await service.begin(ctx, command, prompt, envelope, late_spec)
    w.database.clock.advance(timedelta(seconds=service.task_seconds))
    with pytest.raises(StorageConflict, match=re.escape("The intake is no longer pending.")):
        await service.finish(ctx, late, spec=late_spec)
    assert late_spec.id not in await specified() and await tasks() == {control.task.id}


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("coordinator-open")
async def test_workflow_open_requires_tenant_coordinator_and_current_authority(world, monkeypatch):
    """185.7: workflow-43, 46 and each disjunct of workflow-66 refuse inside open."""
    from eaief.kernel.errors import StorageConflict

    w = world
    service, ctx = await setup(w)
    access = WorkflowAccess(w.service, (service,))
    target = w.target(prefix="wfr")
    foreign = replace(w.request(), tenant=w.service.ids.new("ten"))
    for actor, resource in (
        (ctx, replace(target, tenant=foreign.tenant)),  # workflow-43.1
        (foreign, replace(target, tenant=foreign.tenant)),  # workflow-46.1
    ):
        with pytest.raises(StorageConflict, match=re.escape("Workflow unavailable.")):
            async with access.open(actor, "create", resource, write=True):
                pytest.fail("A tenant without its coordinator was opened.")
    coordinator = Ref("other_registered", service.principal, 1, service.tenant)
    enforce = w.service.enforce
    planned = []

    async def changed(caller, action, resource, **kwargs):
        decision = await enforce(caller, action, resource, **kwargs)
        if action != "workflow.coordinate" or not planned:
            return decision
        change = planned.pop()
        if change == "caller":
            await w.identity.set_enabled(w.request(), coordinator, False)
        elif change == "epoch":
            await w.install(
                permit("workflow.*"),
                {"id": "unused", "effect": "forbid", "action": "workflow.unused"},
            )
        elif change == "stamp":
            return type(decision).model_validate_json(
                json.dumps(decision.model_dump(mode="json") | {"id": w.service.ids.new("pol")})
            )
        elif change == "binding":
            await w.identity.assign_roles(w.request(), coordinator, ())
        return decision

    # workflow-66.1 caller, 66.2 epoch, 66.3 stamp, 66.4 binding.
    for change in ("caller", "epoch", "stamp", "binding"):
        planned.append(change)
        with monkeypatch.context() as patch:
            patch.setattr(w.service, "enforce", changed)
            with pytest.raises(
                StorageConflict, match=re.escape("Workflow coordinator authority changed.")
            ):
                async with access.open(ctx, "create", target, write=True):
                    pytest.fail(f"Opened after a {change} change.")
        assert not planned
        if change == "caller":
            await w.identity.set_enabled(w.request(), coordinator, True)
    async with access.open(ctx, "create", target, write=True) as (_, decision):
        assert decision.effect == "permit"


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("requester-stored-binding")
async def test_requester_requires_its_lease_and_stored_requester(world):
    """185.7: workflow-82.2, 88.2, 92.1 and 92.2 refuse to derive a requester."""
    from eaief.ports import transaction
    from eaief.ports.workflow_storage import workflow_data
    from tests.requirements.examples import revise

    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([]))
    run = (await local.start(ctx, await intake(w, ctx), "first")).run
    other = (await local.start(ctx, await intake(w, ctx), "second")).run
    lease = await local.acquire(run, "worker")
    heads = {}
    for row in await rows(w, WorkflowRun):
        if row.revision > heads.get(row.id, row).revision or row.id not in heads:
            heads[row.id] = row
    # workflow-82.2: a live lease on one run cannot derive another run's requester.
    with pytest.raises(StorageConflict, match=re.escape("Workflow unavailable.")):
        await local.access.requester(other, lease, heads[other.id], "key")

    async def stored(**fields):
        current = heads[run.id]
        later = revise(current, revision=current.revision + 1, **fields)
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.repository(WorkflowRun)).append(later, current.revision)
            await (await workflow_data(unit)).track(later, None)
        heads[run.id] = later
        return later

    invalid, changed = "Invalid requester binding.", "Workflow requester changed."
    for fields, message in (
        ({"principal": w.ctx.principal}, invalid),  # workflow-92.1
        ({"principal": ctx.principal, "trace_id": w.service.ids.new("trc")}, invalid),  # 92.2
        ({"principal": service.principal, "trace_id": ctx.trace_id}, changed),  # workflow-88.2
    ):
        tampered = await stored(**fields)
        with pytest.raises(StorageConflict, match=re.escape(message)):
            await local.access.requester(run, lease, tampered, "key")
    restored = await stored(principal=ctx.principal, trace_id=ctx.trace_id)
    derived = await local.access.requester(run, lease, restored, "key")
    assert (derived.principal, derived.trace_id) == (ctx.principal, ctx.trace_id)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("ordered-page-capability")
async def test_recovery_requires_ordered_pages_at_construction(world, monkeypatch):
    from eaief.adapters.storage.workflow import SQLWorkflowData
    from eaief.kernel.errors import ConfigurationError

    service, _ = await setup(world)
    with monkeypatch.context() as patch:
        patch.delattr(SQLWorkflowData, "due_page")
        with pytest.raises(ConfigurationError, match="ordered due pages"):
            engine(world, service, pipeline([]))
    with monkeypatch.context() as patch:
        patch.delattr(type(world.database.store), "supports_due_pages")
        with pytest.raises(ConfigurationError, match="ordered due pages"):
            engine(world, service, pipeline([]))
    assert engine(world, service, pipeline([])).options.model_dump() == OPTIONS


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("ordered-page-capability")
@pytest.mark.parametrize(
    ("supports_workflow", "message"),
    [(True, "ordered due pages"), (False, "indexed work and lease renewal")],
)
async def test_legacy_workflow_store_reports_missing_capability(
    world, monkeypatch, supports_workflow, message
):
    from types import SimpleNamespace

    from eaief.kernel.errors import ConfigurationError

    service, _ = await setup(world)
    # Use a different type. Runtime protocols may cache a previous SQLStore match.
    store = SimpleNamespace(supports_workflow=lambda: supports_workflow)
    monkeypatch.setattr(world.service, "store", store)
    with pytest.raises(ConfigurationError) as error:
        engine(world, service, pipeline([]))
    assert str(error.value) == f"Workflow scheduling requires {message}."


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("bounded-tenant-recovery")
async def test_one_slot_left_continues_the_right_tenant(world):
    w = world
    other = await make_world(w.database)
    first, user = await setup(w)
    second, peer = await setup(other)
    adapter = (
        discover_plugins("eaief.workflow")["local"]
        .factory(OPTIONS | {"tenant_limit": 2, "tick_limit": 3})
        .bind(WorkflowAccess(w.service, (first, second)), pipeline([]))
    )
    held = []
    for owner, service, ctx in ((w, first, user), (other, second, peer)):
        old = engine(owner, service, pipeline([]))
        group = [(await old.start(ctx, await intake(owner, ctx), str(i))).run for i in range(3)]
        held.append(sorted(group, key=lambda r: r.id))
    a, b = held
    quotas = []

    async def record(ctx, limit):
        quotas.append((ctx.tenant, limit))

    for expected in (a[:2] + b[:1], a[2:] + b[1:], a[:2] + b[:1]):
        tick = await adapter.tick("live", sweep=record)
        assert tick.failed == tuple((run, "storage-conflict") for run in expected)
        assert not tick.processed
    assert quotas == [
        (first.tenant, 2),
        (second.tenant, 1),
        (first.tenant, 2),
        (second.tenant, 2),
        (first.tenant, 2),
        (second.tenant, 1),
    ]


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("bounded-tenant-recovery")
async def test_repeated_denial_and_engine_reconstruction(world):
    w = world
    service, ctx = await setup(w)
    calls = []

    def build():
        return engine(w, service, pipeline(calls), tick_limit=1, tenant_limit=2)

    live = build()
    denied, ready = sorted(
        [(await live.start(ctx, await intake(w, ctx), str(i))).run for i in range(2)],
        key=lambda r: r.id,
    )
    await w.install(
        permit("workflow.*"),
        {
            "id": "hold",
            "effect": "forbid",
            "action": "workflow.acquire",
            "when": [{"attribute": "resource.id", "op": "equals", "value": denied.id}],
        },
    )
    first = await live.tick("live")
    assert first.failed == ((denied, "policy-denied"),) and not first.processed
    assert await build().tick("rebuilt") == first  # #150: no position survives reconstruction.
    assert not calls
    second = await live.tick("live")
    assert second.processed == (ready,) and not second.failed and len(calls) == 1
    assert await live.tick("wrap") == first
    assert (
        sum(
            r.action == "workflow.acquire" and r.outcome == "deny" and r.resource == denied
            for r in await rows(w, PolicyAuditRecord)
        )
        == 3
    )
