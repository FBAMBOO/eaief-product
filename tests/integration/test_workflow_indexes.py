"""Measure native index plans and preserve the 0011 wires on a populated upgrade."""

import json
from pathlib import Path

import pytest
from sqlalchemy import insert, text

from eaief import model
from eaief.adapters.storage.operations import migrate
from eaief.adapters.storage.records import KINDS, wire
from eaief.adapters.storage.schema import knowledge_indexes, workflow_indexes
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from tests.storage.examples import context

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("workflow-upgrade")
async def test_populated_upgrade_preserves_legacy_records_and_supports_new_writes(database):
    ctx = context()
    rows = json.loads(
        (Path(__file__).parents[1] / "storage/workflow_wires.json").read_text(encoding="utf-8")
    )
    async with database.admin.begin() as conn:
        for name in (*knowledge_indexes, *workflow_indexes):
            await conn.exec_driver_sql(f"DROP TABLE {name}")
        await conn.exec_driver_sql("UPDATE alembic_version SET version_num='0011'")
    async with transaction(database.store, ctx) as unit:
        for name, raw in rows.items():
            cls = getattr(model, name)
            await (await unit.repository(cls)).append(cls.model_validate_json(raw), 0)
    for _ in range(2):
        assert "0013" in await migrate(database.admin, "upgrade")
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


@pytest.mark.ac("WP13-A3")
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


@pytest.mark.ac("WP13-A9")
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


@pytest.mark.ac("WP13-A4", "WP13-A9")
@pytest.mark.case("task-operation-binding")
@pytest.mark.parametrize(
    "change", ["same-principal-task", "other-principal-task", "no-run", "foreign-task", "control"]
)
async def test_task_view_requires_the_operation_of_its_run(world, tmp_path, change):
    """208.5: the operation a task view carries names this task and the run its index gave."""
    from dataclasses import asdict, replace

    from eaief.adapters.workflow.records import ref
    from eaief.kernel.errors import StorageConflict
    from eaief.model import (
        CancelTask,
        CreateTask,
        Operation,
        OriginalPrompt,
        RequestEnvelope,
        ResumeTask,
        RunTask,
        Task,
        WorkflowRun,
    )
    from eaief.ports.workflow_storage import workflow_data
    from eaief.services.requirements.store import reference
    from tests.requirements.examples import meta, revise
    from tests.workflow.embedded import embedded_analysis
    from tests.workflow.examples import rows

    class Directed(Exception):
        """The command reached the engine with this run; stop before any stage runs."""

    async def snapshot(w):
        found = {}
        for cls in (WorkflowRun, Operation, Task):
            for row in await rows(w, cls):
                found[f"{cls.__name__}:{row.id}"] = row.revision
        return found

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        async def another(actor, key):
            owner = {"created_by": actor.principal}
            text = OriginalPrompt(**(meta(w, "prm") | owner), text=prompt.text)
            request = RequestEnvelope(
                **(meta(w, "req") | owner),
                prompt=reference(text),
                principal=actor.principal,
                purpose=actor.purpose,
                control_mode=actor.control_mode,
                trace_id=actor.trace_id,
            )
            command = CreateTask(
                **(meta(w, "cmd") | owner),
                prompt=reference(text),
                request=reference(request),
                idempotency_key=key,
            )
            spec = revise(t.s, id=w.service.ids.new("spc"), created_by=actor.principal)
            return await engine.tasks.create(actor, command, text, request, spec)

        op = await engine.tasks.create(ctx, create, prompt, envelope, t.s)
        (anchor,) = [row for row in await rows(w, WorkflowRun) if row.task.id == op.task.id]
        other = None
        if change == "same-principal-task":
            other = await another(ctx, "second")
        elif change == "other-principal-task":
            stranger = w.target(prefix="pri")
            await w.identity.create_principal(w.request(), stranger, "Second requester")
            other = await another(replace(w.request(), principal=stranger.id), "stranger")
        async with transaction(w.database.store, ctx) as unit:
            current = await (await unit.repository(WorkflowRun)).get(ref(anchor))
            named = None
            if other is not None:
                named = Ref("operation", other.id, other.revision, ctx.tenant)
            elif change in {"no-run", "foreign-task"}:
                fields = (
                    {"run": None}
                    if change == "no-run"
                    else {"task": asdict(replace(op.task, id=w.service.ids.new("tsk")))}
                )
                moved = revise(op, id=w.service.ids.new("opr"), revision=1, **fields)
                await (await unit.repository(Operation)).append(moved, 0)
                named = ref(moved)
            if named is not None:
                later = revise(current, revision=current.revision + 1, operation=asdict(named))
                await (await unit.repository(WorkflowRun)).append(later, current.revision)
                await (await workflow_data(unit)).track(later, None)
        acted: list[tuple[str, str]] = []
        workflow = engine.tasks.workflow
        real_cancel, real_reopen = workflow.cancel, workflow.reopen

        async def acquire(run, holder):
            acted.append(("acquire", run.id))
            raise Directed(run.id)

        async def cancel(context, run, reason):
            acted.append(("cancel", run.id))
            return await real_cancel(context, run, reason)

        async def reopen(context, run, command):
            acted.append(("reopen", run.id))
            return await real_reopen(context, run, command)

        workflow.acquire, workflow.cancel, workflow.reopen = acquire, cancel, reopen
        commands = {
            "read": lambda: engine.tasks.read(ctx, op.task),
            "run": lambda: engine.tasks.run(
                ctx, RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="run")
            ),
            "resume": lambda: engine.tasks.resume(
                ctx,
                ResumeTask(
                    **meta(w, "cmd"), task=op.task, idempotency_key="resume", reason="Continue"
                ),
            ),
            "cancel": lambda: engine.tasks.cancel(
                ctx,
                CancelTask(
                    **meta(w, "cmd"), task=op.task, idempotency_key="withdraw", reason="Scope"
                ),
            ),
        }
        raw = {}
        for name, call in commands.items():
            acted.clear()
            before = await snapshot(w)
            try:
                value = await call()
                outcome = {"returned": getattr(value, "operation", value).id}
            except (StorageConflict, Directed) as error:
                outcome = {"raised": f"{type(error).__name__}: {error}"}
            after = await snapshot(w)
            outcome["acted_on"] = list(acted)
            outcome["changed"] = sorted(k for k in after if after[k] != before.get(k))
            raw[name] = outcome
        # The raw record: what each call returned or raised, the run it reached and what changed.
        ids = {"task": op.task.id, "operation": op.id, "run": op.run.id}
        if other is not None:
            ids |= {"other_operation": other.id, "other_run": other.run.id}
        print("RAW-208.5", change, json.dumps({"ids": ids, "calls": raw}, sort_keys=True))
        if change == "control":
            assert raw["read"] == {"returned": op.id, "acted_on": [], "changed": []}
            for name in ("run", "resume"):
                assert raw[name]["raised"] == f"Directed: {op.run.id}"
                assert raw[name]["acted_on"][-1] == ("acquire", op.run.id)
            assert raw["cancel"]["acted_on"] == [("cancel", op.run.id)]
            stopped = await engine.tasks.read(ctx, op.task)
            assert stopped.operation.status == "cancelled" and not sent
            return
        # The delivered result: one typed refusal, nothing reached and nothing changed.
        for name, outcome in raw.items():
            assert outcome == {
                "raised": "StorageConflict: The task operation belongs to another run.",
                "acted_on": [],
                "changed": [],
            }, name
        if other is not None:
            assert (await snapshot(w))[f"Operation:{other.id}"] == other.revision
        assert not sent

    await embedded_analysis(world, "cancelled", tmp_path, interruption=check)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("ordered-recovery-plan")
async def test_ordered_due_pages_seek_within_a_tenant(database):
    from datetime import UTC, datetime

    from sqlalchemy import event

    from eaief.kernel.errors import InvalidValue
    from eaief.kernel.ids import IdGenerator
    from eaief.ports.workflow_storage import workflow_data

    ids = IdGenerator(database.clock)
    ctx = context()
    work = workflow_indexes["workflow_work"]
    keys = [ids.new("wfr") for _ in range(1024)]
    for owner in (ctx, context("other")):
        async with transaction(database.store, owner) as unit:
            await unit.scope.db.execute(
                insert(work),
                [
                    dict(tenant=owner.tenant, run=key, task=f"task-{i}", revision=7, due=i // 8)
                    for i, key in enumerate(keys)
                ],
            )
    async with database.admin.begin() as conn:
        await conn.exec_driver_sql("ANALYZE workflow_work")
    async with transaction(database.store, ctx, write=False) as unit:
        db = unit.scope.db
        data = await workflow_data(unit)
        now = datetime(1970, 1, 1, microsecond=120, tzinfo=UTC)
        with pytest.raises(InvalidValue):
            await data.due_page(now, 0, after=None, upper=None)

        # Explain the statements exercised by the adapter, including the reverse seek.
        queries = []

        def capture(conn, statement, *args):
            queries.append(str(statement.compile(conn, compile_kwargs={"literal_binds": True})))

        event.listen(db.sync_connection, "before_execute", capture)
        try:
            front = await data.due_page(now, 2, after=None, upper=None)
            assert front.upper == (120, keys[967])
            tail = await data.due_page(now, 4, after=(120, keys[965]), upper=front.upper)
        finally:
            event.remove(db.sync_connection, "before_execute", capture)
        assert tuple(r for _, r in front.entries) == await data.due(now, 2)
        assert tail.entries == tuple(
            ((120, key), Ref("other_registered", key, 1, ctx.tenant)) for key in keys[966:968]
        )
        assert len(queries) == 3
        for statement in queries:
            if database.name == "sqlite":
                plan = " ".join(
                    row[3] for row in await db.exec_driver_sql("EXPLAIN QUERY PLAN " + statement)
                )
                assert "SEARCH" in plan and "SCAN" not in plan and "TEMP B-TREE" not in plan
            else:
                raw = (await db.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement)).scalar_one()
                plan = json.dumps(raw)
                assert "Seq Scan" not in plan and "Sort" not in plan
                if statement == queries[-1]:
                    assert "ROW(due, run) >" in plan
            print(database.name, statement, plan)
            assert "ix_workflow_due" in plan
