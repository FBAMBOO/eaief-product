"""Exercise separate workers against one durable run on both database engines."""

import asyncio
import json
import signal
import sys
from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief.model import StageCheckpoint, Task, TaskState
from eaief.ports import transaction
from eaief.ports.workflow import Advance, Stage
from tests.oracles.workflow_history import KIT, completed_history
from tests.workflow.examples import drive, engine, intake, pipeline, rows, setup, temporary_failure

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


async def workers(w, service, run, point, lease=None, count=1, *, dispatch=None, script=None):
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


@pytest.mark.case("atomic-two-edge-cancellation")
async def test_kill_between_validation_and_cancellation_rolls_back_both_edges(world):
    w = world
    service, ctx = await setup(w)
    local = engine(w, service, validation())
    run = (await local.start(ctx, await intake(w, ctx), "review")).run
    for _ in range(4):
        await drive(local, service, run)
    before = await local.query(ctx, run)
    assert await workers(w, service, run, "intermediate") == [(-signal.SIGKILL, "intermediate")]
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
    assert await workers(world, service, interrupted, "recover") == [
        (0, f"completed {list(KIT[stop + 1 :])}")
    ]
    recovered, _, _, actual = await completed_history(stored, ctx, interrupted, KIT)
    assert recovered == await local.query(ctx, interrupted)
    assert actual == expected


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
