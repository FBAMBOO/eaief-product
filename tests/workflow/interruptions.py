"""Drive a committed prefix, then one fresh interpreter for each interruption."""

import json
import signal
from datetime import timedelta

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    Execution,
    ModelObservation,
    Plan,
    RequestExecution,
    RunTask,
    StageCheckpoint,
    WorkflowRun,
)
from eaief.ports import transaction
from tests.acceptance.test_s4_actions import KEY
from tests.integration.test_budget_ledger import definition
from tests.integration.test_workflow_processes import workers
from tests.oracles.actions import assess
from tests.oracles.workflow_history import action_stages, completed_history, unconditional_digest
from tests.requirements.examples import meta
from tests.workflow.examples import OPTIONS, rows
from tests.workflow.restart import installation


async def marks(w):
    return sorted(await rows(w, StageCheckpoint), key=lambda row: row.sequence)


async def check_intake(w, records, *, committed):
    """Read every revision for the original identifiers, including any orphaned writes."""
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        for record in records:
            history = await (await unit.repository(type(record))).history(record.id)
            assert history == ((record,) if committed else ())


async def abandoned_claim(w, local, history):
    """The commit released its fence. Model a successor that claims but does no work."""
    last = history[-1]
    run = last.run
    async with transaction(w.database.store, w.ctx) as unit:
        leases = await unit.leases()
        assert await leases.current(run) is None
        claim = await leases.acquire(run, "abandoned", OPTIONS["lease_seconds"])
    assert claim.fence > last.fence
    with pytest.raises(StorageConflict, match="The resource is leased"):
        if last.stage == "RUN-02":
            # Intake has not yet published a task for Local.acquire to read.
            async with transaction(w.database.store, w.ctx) as unit:
                await (await unit.leases()).acquire(run, "contender", OPTIONS["lease_seconds"])
        else:
            await local.acquire(run, "contender")
    assert await marks(w) == history
    return claim.fence


async def restart(w, local, service, data, point, expected):
    """Observe each entry before its service call, including the first one on restart."""
    abandoned = data.pop("abandoned", None)
    ((code, trace),) = await workers(w, service, None, point, script=data)
    *entered, end = trace.splitlines()
    assert (code, end) == ((-signal.SIGKILL, point) if point else (0, "completed")), trace
    binding = json.loads(entered.pop()) if point == "RUN-02" else None
    calls = [json.loads(line) for line in entered]
    assert [name for name, _ in calls] == list(expected), calls
    if abandoned is not None:
        assert calls[0][1] > abandoned
    if point:
        history = await marks(w)
        if point == "RUN-01":
            # Neither the first marker nor its lease can survive the uncommitted transaction.
            assert not history and not await rows(w, WorkflowRun)
        else:
            assert history[-1].stage == point
            assert history[-1].fence == calls[-1][1]
            assert [(m.stage, m.fence) for m in history[-len(calls) :]] == [
                (name, fence) for name, fence in calls
            ]
            assert tuple(m.stage for m in history) == action_stages(False)[: len(history)]
            if history[-1].next_stage:
                data["abandoned"] = await abandoned_claim(w, local, history)
        w.database.clock.advance(timedelta(seconds=OPTIONS["lease_seconds"] + 1))
    return binding


async def configure(w, engine, task):
    for level in ("task", "stage", "tenant"):
        await engine.budget.configure(w.request(), definition(w, task, level, 20))


async def check(w, ctx, engine, action, run, expected):
    saved, task, _, actual = await completed_history(
        w.database.store, ctx, run, action_stages(False)
    )
    assert actual == expected
    assert saved == await engine.tasks.workflow.query(ctx, run)
    assert task.outcome == "released"
    for cls, count in ((Plan, 1), (RequestExecution, 1), (ModelObservation, 2)):
        assert len(await rows(w, cls)) == count
    (end,) = await rows(w, Execution)
    assert end.state == "verified"
    calls = action.instrument.calls(end.id)
    assert calls.count(("submit",)) == 1
    assert action.instrument.effect_count(end.id) == 1
    counts = await assess(w.database.store, w.ctx, action.instrument.path, KEY[action.key], end.id)
    assert counts["effect_keys"] == counts["verified"] == 1
    await engine.close()


def chain(segment, *, internal=()):
    async def exercise(w, ctx, engine, scene, action, create, prompt, envelope, sent):
        path = action_stages(False)
        tasks = engine.tasks
        assert tuple(stage.name for stage in tasks.workflow.stages) == path
        service = tasks.access.coordinators[0]
        data = await installation(w, ctx, engine, scene, action)
        expected = unconditional_digest(prompt, scene.s)
        if segment and segment[0] == "RUN-01":
            data.update(
                create=create.model_dump_json(),
                prompt=prompt.model_dump_json(),
                envelope=envelope.model_dump_json(),
            )
            await restart(w, tasks.workflow, service, data, "RUN-01", path[:1])
            await check_intake(w, (prompt, envelope, create), committed=False)
            binding = await restart(w, tasks.workflow, service, data, "RUN-02", path[:2])
            data["binding"] = binding
            run = Ref(**binding["run"])
            task = Ref(**binding["task"])
            assert (await marks(w))[-1].run == run
        else:
            op = await tasks.create(ctx, create, prompt, envelope, scene.s)
            run, task = op.run, op.task
            await configure(w, engine, task)
        command = RunTask(**meta(w, "cmd"), task=task, idempotency_key="run")
        data["command"] = command.model_dump_json()
        if scene.template:
            from dataclasses import asdict

            from tests.requirements.examples import revise
            from tests.workflow.rounds import configure as configure_round

            data.update(
                plan=revise(scene.template, task=asdict(task)).model_dump_json(),
                calls=str(action.instrument.path.with_suffix(".retrieved")),
            )
            configure_round(engine, data, None)
        if not segment:
            result = await tasks.run(ctx, command)
            assert result.status == "completed" and len(sent) == 2
        else:
            local = tasks.workflow
            for name in path[2 : path.index(segment[0])]:
                lease = await local.acquire(run, "prefix")
                op, suspended = await local.advance(ctx, run, lease)
                assert not suspended and op.status == "running", name
            if internal:
                from tests.workflow.rounds import interrupt_round

                await interrupt_round(w, service, data, internal)
            for name in segment:
                if name in path[:2]:
                    continue
                await restart(w, tasks.workflow, service, data, name, (name,))
                if data.pop("binding", None):
                    await configure(w, engine, task)
            suffix = path[path.index(segment[-1]) + 1 :]
            await restart(w, tasks.workflow, service, data, None, suffix)
        if scene.template:
            from tests.workflow.rounds import account

            await account(w, data)
        await check_intake(w, (prompt, envelope, create), committed=True)
        await check(w, ctx, engine, action, run, expected)

    return exercise
