"""Exercise separate workers against one durable run on both database engines."""

import asyncio
import json
import signal
import sys
from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import (
    ActionIntent,
    Execution,
    ExecutionState,
    HumanStep,
    IdempotencyEntry,
    JsonObject,
    Operation,
    RequestExecution,
    ResumeTask,
    SignalReceipt,
    StageCheckpoint,
    Task,
    TaskState,
    WorkflowRun,
    WorkflowSignal,
    WorkflowTimer,
)
from eaief.ports import transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.ports.workflow import Advance, Stage
from eaief.ports.workflow_storage import workflow_data
from tests.oracles.workflow_history import KIT, completed_history
from tests.requirements.examples import revise
from tests.workflow.examples import drive, engine, intake, pipeline, rows, setup, temporary_failure

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def workers(
    w, service, run, point, lease=None, count=1, *, dispatch=None, script=None, requester=None
):
    db = w.database
    schema = None
    if db.name == "postgres":
        async with db.store.engine.connect() as connection:
            schema = (await connection.exec_driver_sql("SELECT current_schema()")).scalar_one()
    data = {
        "service": dict(vars_from_context(service)),
        "run": asdict(run) if run else None,
        "lease": lease.model_dump(mode="json") if lease else None,
        "now": db.clock.now().isoformat(),
        "point": point,
        "schema": schema,
        "url": db.store.engine.url.render_as_string(hide_password=False),
    }
    if dispatch is not None:
        data["dispatch"] = dispatch
    if script is not None:
        data["script"] = script
    if requester is not None:
        # 210.4.1: query and cancel belong to the run's principal, not the coordinator.
        data["requester"] = dict(vars_from_context(requester))
    children = []
    try:
        for _ in range(count):
            p = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "tests.workflow.worker",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
            children.append(p)
            p.stdin.write(json.dumps(data).encode() + b"\n")
        for p in children:
            assert await p.stdout.readline() == b"ready\n"
        outputs = await asyncio.gather(*(p.communicate(b"go\n") for p in children))
        return sorted(
            (p.returncode, result[0].decode().strip())
            for p, result in zip(children, outputs, strict=True)
        )
    finally:
        for p in children:
            if p.returncode is None:
                p.kill()
                await p.wait()


def vars_from_context(ctx):
    return dict(
        tenant=ctx.tenant,
        principal=ctx.principal,
        roles=[],
        attributes={},
        purpose=ctx.purpose,
        request_id=ctx.request_id,
        trace_id=ctx.trace_id,
        control_mode=ctx.control_mode,
    )


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("worker-race")
async def test_distinct_processes_execute_each_step_once(world):
    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([], wait=None))
    run = (await local.start(ctx, await intake(w, ctx), "race")).run
    for stage in ("scope", "assess", "finish"):
        lease = await local.acquire(run, "workers")
        result = await workers(w, service, run, None, lease, 2)
        status = "completed" if stage == "finish" else "running"
        assert result == sorted([(0, "stale []"), (0, f"{status} ['{stage}']")])
    assert len(await rows(w, StageCheckpoint)) == 3
    assert (await local.query(ctx, run)).status == "completed"


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("killed-stage-publication")
@pytest.mark.parametrize("point", ["publishing", "committed"])
async def test_real_kill_on_each_side_of_publication(world, point):
    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([], wait=None))
    run = (await local.start(ctx, await intake(w, ctx), "interrupt")).run
    lease = await local.acquire(run, "doomed")
    assert await workers(w, service, run, point, lease) == [(-signal.SIGKILL, point)]
    assert len(await rows(w, StageCheckpoint)) == int(point == "committed")
    assert (await local.query(ctx, run)).task.revision == 1 + int(point == "committed")
    w.database.clock.advance(timedelta(seconds=61))
    next_lease = await local.acquire(run, "fresh")
    stage = "scope" if point == "publishing" else "assess"
    assert await workers(w, service, run, None, next_lease) == [(0, f"running ['{stage}']")]
    assert len(await rows(w, StageCheckpoint)) == 1 + int(point == "committed")
    assert await w.chain() > 0


def validation():
    def edge(target):
        async def work(step):
            return Advance(target, outcome="released" if target == TaskState.COMPLETED else None)

        return Stage(target.value, "1", work)

    return tuple(
        map(
            edge,
            (
                TaskState.SCOPED,
                TaskState.ENRICHING,
                TaskState.PLANNING,
                TaskState.VALIDATING,
                TaskState.COMPLETED,
            ),
        )
    )


@pytest.mark.ac("WP13-A3", "WP13-A4")
@pytest.mark.case("atomic-two-edge-cancellation")
async def test_kill_between_validation_and_cancellation_rolls_back_both_edges(world):
    w = world
    service, ctx = await setup(w)
    local = engine(w, service, validation())
    run = (await local.start(ctx, await intake(w, ctx), "review")).run
    for _ in range(4):
        await drive(local, service, run)
    before = await local.query(ctx, run)
    assert await workers(w, service, run, "intermediate", requester=ctx) == [
        (-signal.SIGKILL, "intermediate")
    ]
    assert await local.query(ctx, run) == before
    (current,) = await rows(w, Task)
    assert current.state == "validating"
    op = await local.cancel(ctx, run, "Withdraw the count")
    assert op.status == "cancelled" and op.task.revision == before.task.revision + 2
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        history = await (await unit.repository(Task)).history(current.id)
        assert [(r.state, r.transition_reason) for r in history[-2:]] == [
            ("blocked", "cancellation"),
            ("cancelled", "cancellation"),
        ]


@pytest.mark.ac("WP13-A3", "WP13-A4")
@pytest.mark.case("atomic-two-edge-deadline")
@pytest.mark.parametrize("prior,via", [("scoped", "blocked"), ("retry_wait", "enriching")])
async def test_deadline_does_not_strand_an_intermediate_revision(world, prior, via, monkeypatch):
    async def temporary(step):
        raise temporary_failure(monkeypatch, "Temporary failure")

    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([], wait=None, work=temporary))
    run = (await local.start(ctx, await intake(w, ctx), "deadline")).run
    for _ in range(1 if prior == "scoped" else 3):
        await drive(local, service, run)
    before = await local.query(ctx, run)
    w.database.clock.advance(timedelta(seconds=3601))
    lease = await local.acquire(run, "interrupted")
    assert await workers(w, service, run, "intermediate", lease) == [
        (-signal.SIGKILL, "intermediate")
    ]
    assert await local.query(ctx, run) == before
    (current,) = await rows(w, Task)
    assert current.state == prior
    w.database.clock.advance(timedelta(seconds=61))
    op = await drive(local, service, run)
    assert op.status == "failed" and op.problem_code == "operation-timeout"
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        history = await (await unit.repository(Task)).history(current.id)
    assert [(r.state, r.transition_reason) for r in history[-2:]] == [
        (via, "deadline"),
        ("failed", "deadline"),
    ]


@pytest.mark.ac("WP13-A3", "WP13-A9")
@pytest.mark.case("kill-after-each-kit-stage")
@pytest.mark.parametrize("last", KIT)
async def test_fresh_process_finishes_only_the_suffix(world, last):
    service, ctx = await setup(world)
    calls = []
    local = engine(world, service, pipeline(calls, wait=None))
    stored = world.database.store
    control = (await local.start(ctx, await intake(world, ctx), "control")).run
    for _ in KIT:
        final = await drive(local, service, control)
    assert [name for name, _ in calls] == list(KIT)
    op, task, _, expected = await completed_history(stored, ctx, control, KIT)
    assert final == op and (task.state, task.outcome) == ("partial", "ungated")

    interrupted = (await local.start(ctx, await intake(world, ctx), "interrupted")).run
    stop = KIT.index(last)
    for _ in range(stop):
        await drive(local, service, interrupted)
    lease = await local.acquire(interrupted, "initial")
    assert await workers(world, service, interrupted, "committed", lease) == [
        (-signal.SIGKILL, "committed")
    ]
    marks = sorted(
        (m for m in await rows(world, StageCheckpoint) if m.run == interrupted),
        key=lambda mark: mark.sequence,
    )
    assert [m.stage for m in marks] == list(KIT[: stop + 1])
    assert marks[-1].fence == lease.fence
    world.database.clock.advance(timedelta(seconds=61))
    assert await workers(world, service, interrupted, "recover", requester=ctx) == [
        (0, f"completed {list(KIT[stop + 1 :])}")
    ]
    recovered, _, _, actual = await completed_history(stored, ctx, interrupted, KIT)
    assert recovered == await local.query(ctx, interrupted)
    assert actual == expected


@pytest.mark.ac("WP13-A3", "WP13-A4")
@pytest.mark.case("invalid-replan")
async def test_undeclared_replan_rolls_back_without_failing_the_task(world):
    from eaief.kernel.errors import InvalidValue

    service, ctx = await setup(world)
    bad = True

    async def first(step):
        if bad:
            return Advance(TaskState.VALIDATING, replan=True)
        return Advance(TaskState.SCOPED)

    local = engine(world, service, (Stage("scope", "1", first), *pipeline([])[1:]))
    op = await local.start(ctx, await intake(world, ctx), "replan")
    lease = await local.acquire(op.run, "worker")
    before = await rows(world, Task)
    with pytest.raises(InvalidValue, match="configured earlier stage"):
        await local.advance(ctx, op.run, lease)
    assert await local.query(ctx, op.run) == op
    assert await rows(world, Task) == before
    assert not await rows(world, StageCheckpoint)
    bad = False
    fresh = await local.resume(ctx, op.run, lease)
    assert fresh.status == "running" and fresh.task.revision == op.task.revision + 1
    assert (await rows(world, Task))[0].state == TaskState.SCOPED


@pytest.mark.ac("WP13-A3", "WP13-A8")
@pytest.mark.case("undeclared-reconciliation")
async def test_cancel_undeclared_reconciliation(world):
    service, ctx = await setup(world)
    stages = validation()

    async def execute(step):
        return Advance(TaskState.EXECUTING)

    async def reconcile(step):
        return Advance(TaskState.RECONCILING)

    route = (
        *stages[:3],
        Stage("execute", "1", execute),
        Stage("check", "1", reconcile),
        *stages[3:],
    )
    local = engine(world, service, route)
    run = (await local.start(ctx, await intake(world, ctx), "ordinary")).run
    for _ in route[:5]:
        await drive(local, service, run)
    (task,) = await rows(world, Task)
    assert task.state == "reconciling"
    result = await local.cancel(ctx, run, "End this run")
    assert result.status == "cancelled" and result.task.revision == task.revision + 1
    (ended,) = await rows(world, Task)
    assert (ended.state, ended.transition_reason) == ("cancelled", "cancellation")


@pytest.mark.ac("WP13-A2")
@pytest.mark.case("dispatch-declaration")
async def test_dispatch_declaration_binds_the_pipeline(world):
    from dataclasses import replace

    from eaief.kernel.errors import ConfigurationError

    service, _ = await setup(world)
    first, second, last = pipeline([], wait=None)

    async def prepare(item):
        return first.apply

    prepared = replace(first, prepare=prepare)
    settlement = replace(second, settles=first.name, proposal="proposal")
    proposal = replace(prepared, name="proposal")
    other = replace(prepared, name="alternative")
    for invalid in (
        (settlement, prepared, last),
        (prepared, replace(settlement, settles=last.name), last),
        (first, settlement, last),
        (proposal, prepared, replace(settlement, proposal=None), last),
        (proposal, prepared, replace(settlement, settles=None), last),
        (proposal, prepared, replace(settlement, proposal=last.name), last),
        (replace(proposal, prepare=None), prepared, settlement, last),
        (proposal, prepared, replace(settlement, settles=last.name), last),
        (proposal, first, settlement, last),
    ):
        with pytest.raises(ConfigurationError, match="unique, versioned"):
            engine(world, service, invalid)
    declared = engine(world, service, (proposal, other, prepared, settlement, last))
    alternate = replace(settlement, proposal=other.name)
    assert (
        declared.pipeline
        != engine(world, service, (proposal, other, prepared, alternate, last)).pipeline
    )
    plain = engine(world, service, (proposal, other, prepared, second, last))
    assert declared.pipeline != plain.pipeline
    assert declared.pipeline == engine(world, service, declared.stages).pipeline


# 185.7 refusal survey for adapters/workflow/local.py. Each parameter is named after the
# condition it makes true; "control" is the unaltered path through the same setup.


def _values(w, prefix, tenant, author):
    return dict(
        id=w.service.ids.new(prefix),
        tenant=tenant,
        revision=1,
        created_at=w.database.clock.now(),
        created_by=author,
    )


def _anchor(run_id, tenant):
    return Ref("other_registered", run_id, 1, tenant)


async def _tamper(w, ctx, run, **fields):
    """Store a later run revision and head, as a damaged or concurrently changed store would."""
    async with transaction(w.database.store, ctx) as unit:
        data = await workflow_data(unit)
        repo = await unit.repository(WorkflowRun)
        row = await repo.get(await data.head(run))
        later = revise(row, revision=row.revision + 1, **fields)
        await repo.append(later, row.revision)
        await data.track(later, w.database.clock.now())
    return later


async def _run(w, ctx, run):
    async with transaction(w.database.store, ctx, write=False) as unit:
        return await (await unit.repository(WorkflowRun)).get(
            await (await workflow_data(unit)).head(run)
        )


def _resume_command(w, ctx, task, **changes):
    return ResumeTask(
        **(_values(w, "cmd", ctx.tenant, ctx.principal) | changes),
        idempotency_key="reassess",
        task=task,
        reason="Assess the count again.",
    )


def _wake(step_id, name="continue"):
    return WorkflowSignal(
        name=name, idempotency_key="wake", arguments=JsonObject({"step": step_id})
    )


def _stage(name, result, **options):
    async def apply(step):
        return result(step) if callable(result) else result

    return Stage(name, "1", apply, **options)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("local-configuration-refusals")
@pytest.mark.parametrize(
    "case",
    [
        "126.2-incapable-store",
        "153.1-no-stages",
        "153.2-forward-answer",
        "153.2-negative-answer",
        "153.4-duplicate-stage",
        "153.5-blank-name",
        "153.5-blank-version",
        "153.5-negative-iteration",
        "control",
    ],
)
async def test_local_configuration_refusals(world, monkeypatch, case):
    service = world.request()
    first, second, last = pipeline([], wait=None)
    stages = {
        "153.1-no-stages": (),
        "153.2-forward-answer": (first, replace(second, after_answer=1), last),
        "153.2-negative-answer": (first, replace(second, after_answer=-1), last),
        "153.4-duplicate-stage": (first, second, replace(last, name=second.name)),
        "153.5-blank-name": (first, replace(second, name=" "), last),
        "153.5-blank-version": (first, replace(second, version=" "), last),
        "153.5-negative-iteration": (first, replace(second, iteration=-1), last),
    }.get(
        case, (first, replace(second, after_answer=0), replace(last, name=second.name, iteration=1))
    )
    if case == "126.2-incapable-store":
        monkeypatch.setattr(world.service.store, "supports_workflow", lambda: False)
        message = "indexed work and lease renewal"
    else:
        message = "unique, versioned workflow stages"
    if case == "control":
        assert engine(world, service, stages).stages == stages
        return
    with pytest.raises(ConfigurationError, match=message):
        engine(world, service, stages)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("local-start-refusals")
@pytest.mark.parametrize(
    "case",
    [
        "182.1-unserved-tenant",
        "193.1-coordinator",
        "212.1-stale-copy",
        "212.2-later-state",
        "212.3-bound-run",
        "212.4-later-revision",
        "212.6-other-requester",
        "214.1-second-run",
        "control",
    ],
)
async def test_local_start_refusals(world, case):
    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([], wait=None))
    task = await intake(w, ctx)
    actor = ctx
    if case == "182.1-unserved-tenant":
        elsewhere = _anchor(w.service.ids.new("wfr"), w.service.ids.new("ten"))
        with pytest.raises(MissingRecord, match="No coordinator for this tenant"):
            await local.acquire(elsewhere, "worker")
        assert (await local.start(ctx, task, "served")).status == "pending"
        return
    if case == "193.1-coordinator":
        actor, error, message = service, InvalidValue, "coordinator cannot request"
    else:
        error, message = StorageConflict, "requester's initial task"
    if case == "212.1-stale-copy":
        later = (w.database.clock.now() + timedelta(seconds=1)).isoformat()
        task = revise(task, created_at=later)
    elif case in ("212.2-later-state", "212.3-bound-run", "212.4-later-revision"):
        changes = {
            "212.2-later-state": dict(id=w.service.ids.new("tsk"), state="scoped"),
            "212.3-bound-run": dict(
                id=w.service.ids.new("tsk"),
                run=asdict(_anchor(w.service.ids.new("wfr"), ctx.tenant)),
            ),
            "212.4-later-revision": dict(revision=2),
        }[case]
        stored = revise(task, **changes)
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.repository(Task)).append(stored, stored.revision - 1)
        task = stored
    elif case == "212.6-other-requester":
        other = w.target(prefix="pri")
        await w.identity.create_principal(w.request(), other, "Second requester")
        actor = replace(w.request(), principal=other.id)
    elif case == "214.1-second-run":
        first = await local.start(ctx, task, "first")
        assert first.status == "pending"
        message = "already has a run"
    if case == "control":
        op = await local.start(ctx, task, "control")
        assert op.status == "pending" and op.task == Ref("task", task.id, 1, ctx.tenant)
        assert len(await rows(w, WorkflowRun)) == 1
        return
    with pytest.raises(error, match=message):
        await local.start(actor, task, "again")
    assert len(await rows(w, WorkflowRun)) == int(case == "214.1-second-run")


@pytest.mark.ac("WP13-A3", "WP13-A5")
@pytest.mark.case("local-signal-refusals")
@pytest.mark.parametrize(
    "case",
    [
        "366.2-other-pipeline",
        "366.3-no-timer",
        "366.4-no-step",
        "366.5-first-cursor",
        "370.1-retry-timer",
        "control",
    ],
)
async def test_local_signal_refusals(world, monkeypatch, case):
    w = world
    service, ctx = await setup(w)
    first, second, last = pipeline([])
    stages = (first, second, last)
    if case == "366.5-first-cursor":
        # A replan that parks at the first stage: no earlier stage names its wake signal.
        again = Advance(TaskState.ENRICHING, replan=True, wait_seconds=10)
        stages = (
            replace(first, signal=None, apply=_stage("scope", Advance(TaskState.SCOPED)).apply),
            _stage("assess", again, after_answer=0),
            replace(last, signal="continue"),
        )
    elif case == "370.1-retry-timer":

        async def temporary(step):
            raise temporary_failure(monkeypatch, "Temporary failure")

        first, second, last = pipeline([], wait=None, work=temporary)
        stages = (first, replace(second, signal="continue"), last)
    local = engine(w, service, stages)
    run = (await local.start(ctx, await intake(w, ctx), "signal")).run
    for _ in range(3 if case == "370.1-retry-timer" else 2 if case == "366.5-first-cursor" else 1):
        await drive(local, service, run)
    row = await _run(w, ctx, run)
    assert row.waiting is not None and row.timer is not None
    (timer,) = [t for t in await rows(w, WorkflowTimer) if t.state == "pending"]
    wake = _wake(row.waiting.id)
    actor, error, message = local, InvalidValue, "does not address an open step"
    if case == "366.2-other-pipeline":
        actor = engine(w, service, stages, retries=2)
    elif case == "366.3-no-timer":
        await _tamper(w, ctx, run, timer=None)
    elif case == "366.4-no-step":
        await _tamper(w, ctx, run, waiting=None)
    elif case == "366.5-first-cursor":
        assert row.cursor == 0 and timer.kind == "wake"
    elif case == "370.1-retry-timer":
        assert timer.kind == "retry" and row.cursor == 2
        error, message = StorageConflict, "waiting step has expired"
    if case == "control":
        await local.signal(ctx, run, wake)
        (receipt,) = await rows(w, SignalReceipt)
        assert receipt.run == run and receipt.step == row.waiting
        return
    with pytest.raises(error, match=message):
        await actor.signal(ctx, run, wake)
    assert not await rows(w, SignalReceipt)
    assert [t for t in await rows(w, WorkflowTimer) if t.state == "pending"] == [timer]


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("local-reopen-refusals")
@pytest.mark.parametrize(
    "case",
    [
        "394.1-no-restart",
        "394.1-two-restarts",
        "407.1-other-principal",
        "407.2-other-task",
        "407.3-other-tenant",
        "407.4-other-author",
        "407.5-other-pipeline",
        "413.1-not-blocked",
        "413.2-expired",
        "416.1-no-timer",
        "416.2-wake-timer",
        "control",
    ],
)
async def test_local_reopen_refusals(world, case):
    w = world
    service, ctx = await setup(w)
    first, _, last = pipeline([], wait=None)
    stages = (first, _stage("assess", Advance(TaskState.BLOCKED), after_answer=0), last)
    local = engine(w, service, stages)
    op = await local.start(ctx, await intake(w, ctx), "reopen")
    run = op.run
    for _ in range(1 if case == "413.1-not-blocked" else 2):
        await drive(local, service, run)
    actor, caller = local, ctx
    command = _resume_command(w, ctx, op.task)
    error, message = PolicyDenied, None
    if case == "394.1-no-restart":
        actor = engine(w, service, pipeline([], wait=None))
        error, message = ConfigurationError, "no unique reassessment stage"
    elif case == "394.1-two-restarts":
        actor = engine(w, service, (*stages[:2], replace(last, after_answer=1)))
        error, message = ConfigurationError, "no unique reassessment stage"
    elif case == "407.1-other-principal":
        other = w.target(prefix="pri")
        await w.identity.create_principal(w.request(), other, "Second requester")
        caller = replace(w.request(), principal=other.id)
        command = _resume_command(w, caller, op.task)
    elif case == "407.2-other-task":
        command = _resume_command(w, ctx, replace(op.task, id=w.service.ids.new("tsk")))
    elif case == "407.3-other-tenant":
        command = _resume_command(w, ctx, op.task, tenant=w.service.ids.new("ten"))
    elif case == "407.4-other-author":
        command = _resume_command(w, ctx, op.task, created_by=service.principal)
    elif case == "407.5-other-pipeline":
        actor = engine(w, service, stages, retries=2)
    elif case in ("413.1-not-blocked", "413.2-expired"):
        error, message = StorageConflict, "live blocked task is required"
        if case == "413.2-expired":
            w.database.clock.advance(timedelta(seconds=3601))
    elif case == "416.1-no-timer":
        await _tamper(w, ctx, run, timer=None, waiting=None)
        error, message = StorageConflict, "suspension has changed"
    elif case == "416.2-wake-timer":
        (timer,) = await rows(w, WorkflowTimer)
        assert timer.kind == "deadline"
        wake = revise(timer, revision=2, kind="wake")
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.repository(WorkflowTimer)).append(wake, 1)
        await _tamper(w, ctx, run, timer=asdict(Ref("other_registered", wake.id, 2, ctx.tenant)))
        error, message = StorageConflict, "suspension has changed"
    before = await local.query(ctx, run)
    if case == "control":
        assert before.task.revision == 3
        assert await local.reopen(ctx, run, command) is True
        (task,) = [t for t in await rows(w, Task) if t.revision == 4]
        assert task.state == TaskState.ENRICHING and (await _run(w, ctx, run)).cursor == 0
        return
    with pytest.raises(error, match=message):
        await actor.reopen(caller, run, command)
    assert await local.query(ctx, run) == before
    assert max(t.revision for t in await rows(w, Task)) == before.task.revision


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("local-admission-refusals")
@pytest.mark.parametrize(
    "case",
    [
        "442.1-closed-acquire",
        "480.1-other-run-lease",
        "485.1-closed-advance",
        "485.2-other-pipeline",
        "551.1-changed-before-preparation",
        "589.1-changed-after-admission",
        "628.1-blocked-partial",
        "718.1-undeclared-restart",
        "control",
    ],
)
async def test_local_admission_refusals(world, monkeypatch, case):
    w = world
    service, ctx = await setup(w)
    first, second, last = pipeline([], wait=None)
    prepared = []

    async def prepare(invocation):
        prepared.append(invocation.iteration)
        return first.apply

    stages = (replace(first, prepare=prepare), second, last)
    if case == "589.1-changed-after-admission":
        stages = (first, second, last)
    elif case == "628.1-blocked-partial":
        stages = (first, _stage("assess", Advance(TaskState.BLOCKED)), last)
    elif case == "718.1-undeclared-restart":
        stages = (first, _stage("assess", Advance(TaskState.ENRICHING, replan=True)), last)
    local = engine(w, service, stages)
    run = (await local.start(ctx, await intake(w, ctx), "admit")).run
    steps = {"628.1-blocked-partial": 2, "718.1-undeclared-restart": 1}.get(case, 0)
    for _ in range(steps):
        await drive(local, service, run)
    actor, target, error = local, run, StorageConflict
    held = case not in ("442.1-closed-acquire", "628.1-blocked-partial")
    lease = await local.acquire(run, "worker") if held else None
    if case in ("442.1-closed-acquire", "485.1-closed-advance"):
        # A closed operation whose work entry is still due: the store index alone would allow it.
        current = await local.query(ctx, run)
        closed = revise(current, revision=current.revision + 1, status="cancelled")
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.repository(Operation)).append(closed, current.revision)
        address = Ref("operation", closed.id, closed.revision, ctx.tenant)
        await _tamper(w, ctx, run, operation=asdict(address))
        message = "run has ended" if lease is None else "Closed run or incompatible pipeline"
    elif case == "480.1-other-run-lease":
        target = (await local.start(ctx, await intake(w, ctx), "other")).run
        message = "Wrong run lease"
    elif case == "485.2-other-pipeline":
        actor = engine(w, service, stages, retries=2)
        message = "Closed run or incompatible pipeline"
    elif case in ("551.1-changed-before-preparation", "589.1-changed-after-admission"):
        derive = local.access.requester

        async def requester(*args):
            # A concurrent writer publishes a new run revision after the requester is derived.
            derived = await derive(*args)
            await _tamper(w, ctx, run)
            return derived

        monkeypatch.setattr(local.access, "requester", requester)
        message = "before preparation" if case.startswith("551") else "after admission"
    elif case == "718.1-undeclared-restart":
        error, message = InvalidValue, "configured earlier stage"
    before = await local.query(ctx, run)
    marks = len(await rows(w, StageCheckpoint))
    if case == "442.1-closed-acquire":
        with pytest.raises(error, match=message):
            await local.acquire(run, "late")
        return
    if case == "628.1-blocked-partial":
        # The deadline timer would hold a blocked run; without it the last stage runs.
        await _tamper(w, ctx, run, timer=None, waiting=None)
        lease = await local.acquire(run, "blocked")
        op = await local.resume(ctx, run, lease)
        assert op.status == "failed" and op.problem_code == "invalid-value"
        (task,) = [t for t in await rows(w, Task) if t.revision == op.task.revision]
        assert task.state == TaskState.FAILED and task.outcome is None
        return
    if case == "control":
        op = await local.resume(ctx, run, lease)
        assert prepared == [0] and op.status == "running" and op.task.revision == 2
        for _ in range(2):
            op = await drive(local, service, run)
        assert op.status == "completed"
        return
    with pytest.raises(error, match=message):
        await actor.advance(ctx, target, lease)
    assert not prepared
    assert len(await rows(w, StageCheckpoint)) == marks
    assert await local.query(ctx, run) == before


@pytest.mark.ac("WP13-A2", "WP13-A3")
@pytest.mark.case("local-stage-result-refusals")
@pytest.mark.parametrize(
    "case",
    [
        "833.1-early-end",
        "833.2-question-with-wait",
        "833.3-unrequested-specification",
        "833.4-mode-without-state",
        "833.5-reason-without-block",
        "833.6-early-outcome",
        "833.7-unreleased-completion",
        "833.8-terminal-state",
        "833.9-zero-wait",
        "control",
    ],
)
async def test_local_stage_result_refusals(world, monkeypatch, case):
    w = world
    service, ctx = await setup(w)

    def question(step):
        values = _values(w, "hst", step.task.tenant, step.context.principal)
        return HumanStep(
            **values,
            task=Ref("task", step.task.id, step.task.revision, step.task.tenant),
            run=_anchor(step.run.id, step.task.tenant),
            stage="scope",
            kind="clarification",
            target=Ref("task", step.task.id, step.task.revision, step.task.tenant),
            asked_digest=digest("How many components were inspected?"),
            eligibility=Ref("policy_decision", w.service.ids.new("pol"), 1, step.task.tenant),
            expires_at=w.database.clock.now() + timedelta(seconds=60),
            on_expiry="block",
            state="open",
        )

    specification = Ref("specification", w.service.ids.new("spc"), 2, ctx.tenant)
    early = {
        "833.1-early-end": Advance(TaskState.PARTIAL),
        "833.2-question-with-wait": lambda step: Advance(
            TaskState.SCOPED, wait_seconds=10, human=question(step)
        ),
        "833.3-unrequested-specification": Advance(TaskState.SCOPED, specification=specification),
        # Only the presence of a mode decision is checked before the state.
        "833.4-mode-without-state": Advance(mode=object()),
        "833.5-reason-without-block": Advance(TaskState.SCOPED, reason="unassessed"),
        "833.6-early-outcome": Advance(TaskState.SCOPED, outcome="ungated"),
        "833.8-terminal-state": Advance(TaskState.FAILED),
        "833.9-zero-wait": Advance(TaskState.SCOPED, wait_seconds=0),
    }.get(case, Advance(TaskState.SCOPED))
    final = (
        Advance(TaskState.PARTIAL, outcome="released")
        if case == "833.7-unreleased-completion"
        else Advance(TaskState.PARTIAL, outcome="ungated")
    )
    stages = (
        _stage("scope", early),
        _stage("assess", Advance(TaskState.ENRICHING)),
        _stage("finish", final),
    )
    local = engine(w, service, stages)
    refused = []
    validate = local._validate

    def observed(row, result):
        try:
            validate(row, result)
        except InvalidValue as exc:
            refused.append(exc)
            raise

    monkeypatch.setattr(local, "_validate", observed)
    run = (await local.start(ctx, await intake(w, ctx), "result")).run
    for _ in range(3 if case in ("833.7-unreleased-completion", "control") else 1):
        op = await drive(local, service, run)
    if case == "control":
        assert not refused and op.status == "completed"
        return
    (exc,) = refused
    with pytest.raises(InvalidValue, match=r"^Invalid workflow stage result\.$"):
        raise exc
    assert op.status == "failed" and op.problem_code == "invalid-value"
    (task,) = [t for t in await rows(w, Task) if t.revision == op.task.revision]
    assert task.state == TaskState.FAILED and task.specification.revision == 1
    assert not await rows(w, HumanStep)


def _prepared(name, result):
    """A prepared stage whose published step runs the given callable."""

    async def apply(step):
        return await result(step)

    async def prepare(invocation):
        return apply

    return Stage(name, "1", apply, prepare=prepare)


@pytest.mark.ac("WP13-A3", "WP13-A4")
@pytest.mark.case("local-disposition-refusals")
@pytest.mark.parametrize(
    "case",
    [
        "264.1-other-pipeline",
        "266.1-no-previous-stage",
        "271.1-reconciling-without-dispatch",
        "286-missing-checkpoint",
        "293.2-other-run",
        "293.3-other-stage",
        "293.4-other-iteration",
        "298.2-older-task",
        "307.1-refused-request",
        "321.1-blank-reason",
        "689.3-undeclared-restart",
        "694.1-pending-execution",
        "696.1-changed-execution",
        "718.2-reconciling-restart",
        "control",
        "control-cancel",
    ],
)
async def test_local_disposition_refusals(world, case):
    w = world
    service, ctx = await setup(w)
    tenant = ctx.tenant
    reconciling = case.startswith(("271.1", "307.1", "689.3", "694.1", "718.2"))
    made = {}

    def ref_of(kind, record):
        return Ref(kind, record.id, record.revision, record.tenant)

    async def propose(step):
        author = step.context.principal
        intent = ActionIntent(
            **_values(w, "act", tenant, author),
            task=Ref("task", step.task.id, 1, tenant),
            plan=Ref("plan", w.service.ids.new("pln"), 1, tenant),
            capability=Ref("capability", w.service.ids.new("cap"), 1, tenant),
            target=Ref("other_registered", w.service.ids.new("obj"), 1, tenant),
            parameters=JsonObject({"reading": 4}),
            expected_effect=digest({"accepted": 4}),
            idempotency_key="one measurement",
        )
        request = RequestExecution(
            **_values(w, "cmd", tenant, author),
            idempotency_key=intent.idempotency_key,
            intent=intent,
        )
        await (await step.unit.repository(RequestExecution)).append(request, 0)
        made["request"] = (ref_of("other_registered", request), request.digest)
        return Advance(TaskState.SCOPED, outputs=(made["request"],) * 3)

    async def dispatch(step):
        state = TaskState.RECONCILING if reconciling else TaskState.VALIDATING
        if case == "307.1-refused-request":
            # The broker refused the request, so the dispatch records the request itself.
            return Advance(state, outputs=(made["request"],))
        request = await (await step.unit.repository(RequestExecution)).get(made["request"][0])
        intent = request.intent
        execution = Execution(
            **_values(w, "exe", tenant, step.context.principal),
            intent=ref_of("other_registered", intent),
            plan=intent.plan,
            decision=Ref("policy_decision", w.service.ids.new("pol"), 1, tenant),
            approvals=(),
            state=ExecutionState.UNKNOWN_EFFECT
            if case.startswith(("689.3", "694.1"))
            else ExecutionState.VERIFIED,
            idempotency_key=request.idempotency_key,
            fence=1,
        )
        await (await step.unit.repository(Execution)).append(execution, 0)
        address = ref_of("execution", execution)
        await (await action_data(step.unit)).append(
            "execution-journal", execution.id, ActionLink(1, address, JsonObject({}))
        )
        made["settled"] = (address, execution.digest)
        return Advance(state, outputs=(made["settled"],))

    async def settle(step):
        if case == "689.3-undeclared-restart":
            return Advance(TaskState.VALIDATING, replan=True)
        if case == "696.1-changed-execution":
            return Advance(outputs=(made["request"],))
        if case == "694.1-pending-execution":
            return Advance()
        return Advance(outputs=(made["settled"],))

    stages = (
        _prepared("propose", propose),
        _stage("assess", Advance(TaskState.ENRICHING)),
        _stage("plan", Advance(TaskState.PLANNING)),
        _stage("execute", Advance(TaskState.EXECUTING)),
        _prepared("dispatch", dispatch),
        Stage("settle", "1", settle, settles="dispatch", proposal="propose"),
        _stage("finish", Advance(TaskState.PARTIAL, outcome="ungated")),
    )
    if case == "718.2-reconciling-restart":
        review = _stage("review", Advance(TaskState.VALIDATING, replan=True), after_answer=1)
        stages = (*stages[:6], review, stages[6])
    local = engine(w, service, stages)
    run = (await local.start(ctx, await intake(w, ctx), "settle")).run
    for _ in range(5):
        op = await drive(local, service, run)
    assert op.task.revision == 6 and op.status == "running"
    if case == "control":
        for _ in range(2):
            op = await drive(local, service, run)
        assert op.status == "completed"
        return
    if case == "control-cancel":
        op = await local.cancel(ctx, run, "End this run.")
        assert op.status == "cancelled"
        return
    actor, error, message, reason = local, StorageConflict, None, "End this run."
    dispatched = [m for m in await rows(w, StageCheckpoint) if m.stage == "dispatch"]
    (mark,) = dispatched

    async def bind(checkpoint=None, **changes):
        """Bind this run's dispatch at a reopened round to a stored or absent checkpoint."""
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.security()).put(
                "workflow-reopened", run.id, JsonObject({"revision": 7})
            )
            if changes:
                checkpoint = revise(mark, id=w.service.ids.new("wcp"), iteration=7, **changes)
                await (await unit.repository(StageCheckpoint)).append(checkpoint, 0)
            address = (
                ref_of("other_registered", checkpoint)
                if checkpoint
                else _anchor(w.service.ids.new("wcp"), tenant)
            )
            await (await unit.idempotency("workflow.stage")).bind(
                IdempotencyEntry(
                    key=digest([run.id, "dispatch", 7]),
                    fingerprint=checkpoint.digest if checkpoint else digest(["absent"]),
                    result=address,
                )
            )

    if case == "264.1-other-pipeline":
        actor, message = engine(w, service, stages, retries=2), r"^Incompatible pipeline\.$"
    elif case == "266.1-no-previous-stage":
        await _tamper(w, ctx, run, cursor=0)
        message = r"^Missing previous stage\.$"
    elif case == "271.1-reconciling-without-dispatch":
        # The finishing stage declares no dispatch, yet the task still awaits reconciliation.
        await _tamper(w, ctx, run, cursor=6)
        message = r"^Missing dispatch\.$"
    elif case == "286-missing-checkpoint":
        await bind()
        message = r"^Missing previous stage\.$"
    elif case.startswith(("293.", "298.")):
        outputs = mark.model_dump(mode="json")["outputs"]
        (proposed,) = [m for m in await rows(w, StageCheckpoint) if m.stage == "propose"]
        changes = {
            "293.2-other-run": {"run": asdict(_anchor(w.service.ids.new("wfr"), tenant))},
            "293.3-other-stage": {"stage": "propose"},
            "298.2-older-task": {
                "outputs": [proposed.model_dump(mode="json")["outputs"][0], outputs[1]]
            },
        }
        if case == "293.4-other-iteration":
            await bind(mark)
        else:
            await bind(**changes[case])
        message = r"^Inconsistent previous stage\.$"
    elif case == "307.1-refused-request":
        message = r"^Missing execution record\.$"
    elif case == "321.1-blank-reason":
        error, message, reason = InvalidValue, r"^Cancellation requires a reason\.$", " \t"
    elif case == "689.3-undeclared-restart":
        error, message = InvalidValue, r"^A replan requires a configured earlier stage\.$"
    elif case == "694.1-pending-execution":
        message = r"^The execution requires reconciliation\.$"
    elif case == "696.1-changed-execution":
        message = r"^The settled execution changed\.$"
    elif case == "718.2-reconciling-restart":
        # Defence in depth for 718.2: 689.1 refuses a non-settling restart stage first.
        await _tamper(w, ctx, run, cursor=6)
        error, message = InvalidValue, r"^A replan requires a configured earlier stage\.$"
    before = await local.query(ctx, run)
    tasks = await rows(w, Task)
    marks = len(await rows(w, StageCheckpoint))
    if case.startswith(("689.3", "694.1", "696.1", "718.2")):
        lease = await local.acquire(run, "worker")
        with pytest.raises(error, match=message):
            await local.advance(ctx, run, lease)
    else:
        with pytest.raises(error, match=message) as refused:
            await actor.cancel(ctx, run, reason)
        if case == "286-missing-checkpoint":
            assert isinstance(refused.value.__cause__, MissingRecord)
    assert await local.query(ctx, run) == before
    assert await rows(w, Task) == tasks
    assert len(await rows(w, StageCheckpoint)) == marks


# 174.53 mutation matrix: engine group.


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("superseded-holder")
async def test_superseded_generation_cannot_enter_or_write_a_stage(world):
    w = world
    service, ctx = await setup(w)
    calls = []
    local = engine(w, service, pipeline(calls, wait=None))
    run = (await local.start(ctx, await intake(w, ctx), "superseded")).run
    old = await local.acquire(run, "worker")
    # The holder hands back its generation. The same holder name then takes the next one at
    # the same instant, so the fence is the only difference between the two leases.
    async with transaction(w.database.store, service) as unit:
        await (await unit.leases()).release(old)
    new = await local.acquire(run, "worker")
    assert (new.fence, new.holder, new.expires_at) == (old.fence + 1, old.holder, old.expires_at)
    before = await local.query(ctx, run)
    with pytest.raises(StorageConflict, match=r"^The lease is expired or its fence is stale\.$"):
        await local.advance(ctx, run, old)
    assert calls == [] and not await rows(w, StageCheckpoint)
    assert await local.query(ctx, run) == before
    (task,) = await rows(w, Task)
    assert task.revision == 1
    # Positive control: the current generation enters the stage once and commits it.
    op = await local.resume(ctx, run, new)
    assert op.status == "running" and op.task.revision == 2
    (step,) = await rows(w, StageCheckpoint)
    assert step.fence == new.fence and [name for name, _ in calls] == ["scope"]


@pytest.mark.ac("WP13-A2", "WP13-A4")
@pytest.mark.case("illegal-task-edge")
@pytest.mark.parametrize("case", ["received-to-enriching", "control"])
async def test_stage_cannot_take_an_undeclared_task_edge(world, case):
    w = world
    service, ctx = await setup(w)
    target = TaskState.ENRICHING if case == "received-to-enriching" else TaskState.SCOPED
    first = _stage("scope", Advance(target))
    local = engine(w, service, (first, *pipeline([], wait=None)[1:]))
    run = (await local.start(ctx, await intake(w, ctx), "edge")).run
    op = await drive(local, service, run)
    (task,) = await rows(w, Task)
    async with transaction(w.database.store, ctx, write=False) as unit:
        history = await (await unit.repository(Task)).history(task.id)
    (step,) = await rows(w, StageCheckpoint)
    if case == "control":
        assert op.status == "running" and op.problem_code is None
        assert [r.state for r in history] == ["received", "scoped"]
        assert step.outcome == "advanced" and len(step.events) == 1
        return
    # The undeclared edge is refused inside the stage classifier: the task ends instead.
    assert op.status == "failed" and op.problem_code == "illegal-transition"
    assert [(r.state, r.transition_reason) for r in history] == [
        ("received", None),
        ("failed", "stage_failure"),
    ]
    assert step.outcome == "failed" and len(step.events) == 1
