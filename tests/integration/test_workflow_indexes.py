"""Measure native index plans and preserve the 0011 wires on a populated upgrade."""

import json
from pathlib import Path

import pytest
from sqlalchemy import insert, text

from eaief import model
from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.records import KINDS, wire
from eaief.adapters.storage.schema import workflow_indexes
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from tests.storage.examples import context

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


@pytest.mark.case("workflow-upgrade")
async def test_populated_upgrade_preserves_legacy_records_and_supports_new_writes(database):
    ctx = context()
    rows = json.loads(
        (Path(__file__).parents[1] / "storage/workflow_wires.json").read_text(encoding="utf-8")
    )
    async with database.admin.begin() as conn:
        for name in workflow_indexes:
            await conn.exec_driver_sql(f"DROP TABLE {name}")
        await conn.exec_driver_sql("UPDATE alembic_version SET version_num='0011'")
    async with transaction(database.store, ctx) as unit:
        for name, raw in rows.items():
            cls = getattr(model, name)
            await (await unit.repository(cls)).append(cls.model_validate_json(raw), 0)
    for _ in range(2):
        assert "0012" in await migrate(database.admin, "upgrade")
    async with transaction(database.store, ctx) as unit:
        for name, raw in rows.items():
            cls = getattr(model, name)
            target = Ref(KINDS[cls.prefix], json.loads(raw)["id"], 1, ctx.tenant)
            assert wire(await (await unit.repository(cls)).get(target)) == raw.encode()
        await unit.scope.db.execute(
            insert(workflow_indexes["workflow_work"]),
            dict(tenant=ctx.tenant, run="sample", task="count", revision=1, due=7),
        )
        await unit.scope.db.execute(
            insert(workflow_indexes["workflow_steps"]),
            dict(
                tenant=ctx.tenant,
                run="sample",
                sequence=1,
                stage="scope",
                iteration=0,
                attempt=1,
                checkpoint="first",
            ),
        )


@pytest.mark.case("workflow-recovery-plans")
async def test_due_and_checkpoint_lookups_have_native_indexes(database):
    ctx = context()
    async with transaction(database.store, ctx) as unit:
        await unit.scope.db.execute(
            insert(workflow_indexes["workflow_work"]),
            [
                dict(tenant=ctx.tenant, run=f"run-{i}", task=f"task-{i}", revision=1, due=i)
                for i in range(1024)
            ],
        )
        await unit.scope.db.execute(
            insert(workflow_indexes["workflow_steps"]),
            [
                dict(
                    tenant=ctx.tenant,
                    run=f"run-{i}",
                    sequence=1,
                    stage="scope",
                    iteration=0,
                    attempt=1,
                    checkpoint=f"checkpoint-{i}",
                )
                for i in range(1024)
            ],
        )
    async with database.admin.begin() as conn:
        for name in workflow_indexes:
            await conn.exec_driver_sql(f"ANALYZE {name}")
    async with transaction(database.store, ctx, write=False) as unit:
        for name, condition in (
            ("workflow_work", "due<=37 ORDER BY due,run LIMIT 1"),
            ("workflow_work", "run='run-18'"),
            ("workflow_work", "task='task-18'"),
            ("workflow_steps", "run='run-18' AND sequence=1"),
            ("workflow_steps", "run='run-18' AND stage='scope' AND iteration=0 AND attempt=1"),
            ("workflow_steps", "checkpoint='checkpoint-18'"),
        ):
            sql = f"SELECT run FROM {name} WHERE tenant=:tenant AND {condition}"
            values = {"tenant": ctx.tenant}
            assert (await unit.scope.db.execute(text(sql), values)).scalar_one() == (
                "run-0" if condition.startswith("due") else "run-18"
            )
            if database.name == "sqlite":
                raw = await unit.scope.db.execute(text("EXPLAIN QUERY PLAN " + sql), values)
                plan = " ".join(row[3] for row in raw)
                assert "SEARCH" in plan and "INDEX" in plan and "SCAN" not in plan, plan
            else:
                raw = await unit.scope.db.scalar(text("EXPLAIN (FORMAT JSON) " + sql), values)
                plan = raw if isinstance(raw, str) else json.dumps(raw)
                assert "Index Name" in plan and "Seq Scan" not in plan, plan
            print(database.name, name, condition, plan)


@pytest.mark.case("task-index-reader")
async def test_task_index_requires_its_run(world, tmp_path):
    """200.6: the task index and the stored mode history must belong to the task being read."""
    from dataclasses import asdict, replace

    from eaief.adapters.workflow.records import ref
    from eaief.kernel.canonical import digest
    from eaief.kernel.errors import MissingRecord, StorageConflict
    from eaief.model import IdempotencyEntry, ModeDecision, Task, WorkflowRun
    from eaief.ports import transaction
    from eaief.ports.workflow_storage import workflow_data
    from tests.requirements.examples import revise
    from tests.workflow.embedded import embedded_analysis
    from tests.workflow.examples import rows

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        op = await engine.tasks.create(ctx, create, prompt, envelope, t.s)
        view = await engine.tasks.read(ctx, op.task)
        assert view.operation == op and view.task.id == op.task.id and view.modes
        unavailable = (
            replace(op.task, kind="other_registered"),
            replace(op.task, tenant=w.service.ids.new("tnt")),
        )
        for target in unavailable:
            with pytest.raises(MissingRecord, match="Task unavailable"):
                await engine.tasks.read(ctx, target)
        other = replace(op.task, id=w.service.ids.new("tsk"))
        later = replace(op.run, revision=2)
        async with transaction(w.database.store, ctx) as unit:
            index = await unit.idempotency("workflow.task")
            entry = await index.lookup(op.task.id)
            assert entry is not None and entry.result == op.run
            revised = replace(op.task, id=w.service.ids.new("tsk"))
            for key, result in ((other.id, op.run), (revised.id, later)):
                fingerprint = digest([key])
                await index.bind(IdempotencyEntry(key=key, fingerprint=fingerprint, result=result))
        # The run of another task, reached through this task's index entry.
        with pytest.raises(MissingRecord, match="Task unavailable"):
            await engine.tasks.read(ctx, other)
        # An entry naming a later revision instead of the immutable run anchor.
        with pytest.raises(MissingRecord, match="Workflow unavailable"):
            await engine.tasks.read(ctx, revised)
        # A history entry that names another task, then one that repeats itself.
        (run,) = await rows(w, WorkflowRun)
        (task,) = await rows(w, Task)
        (mode,) = await rows(w, ModeDecision)
        for change in ("other-task", "cycle"):
            fresh = w.service.ids.new("deg")
            itself = {"kind": "other_registered", "id": fresh, "revision": 1, "tenant": mode.tenant}
            fields = {"task": asdict(other)} if change == "other-task" else {"previous": itself}
            decision = revise(mode, id=fresh, **fields)
            async with transaction(w.database.store, ctx) as unit:
                await (await unit.repository(ModeDecision)).append(decision, 0)
                task = revise(task, revision=task.revision + 1, mode_decision=asdict(ref(decision)))
                await (await unit.repository(Task)).append(task, task.revision - 1)
                run = revise(run, revision=run.revision + 1, task=asdict(ref(task)))
                await (await unit.repository(WorkflowRun)).append(run, run.revision - 1)
                await (await workflow_data(unit)).track(run, None)
            with pytest.raises(StorageConflict, match="Invalid control history"):
                await engine.tasks.read(ctx, op.task)

    await embedded_analysis(world, "cancelled", tmp_path, interruption=check)
