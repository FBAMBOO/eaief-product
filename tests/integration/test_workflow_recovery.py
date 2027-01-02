"""Durable task and authority evidence for local workflow recovery."""

from datetime import timedelta

import pytest

from eaief.model import PolicyAuditRecord, StageCheckpoint, Task, WorkflowTimer
from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import drive, engine, intake, pipeline, rows, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A3")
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
    from tests.oracles.workflow_history import KIT, completed_history

    # The run resumed after downtime is rebuilt from the store alone.
    saved, rebuilt, _, _ = await completed_history(w.database.store, ctx, run, KIT)
    assert saved == await restarted.query(ctx, run) and rebuilt == current


@pytest.mark.ac("WP13-A3")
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


@pytest.mark.ac("WP13-A4")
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


@pytest.mark.ac("WP13-A3", "WP13-A4")
@pytest.mark.case("cancel-held-run")
async def test_cancellation_withdraws_worker_and_replays_only_the_same_reason(world):
    from eaief.kernel.errors import StorageConflict
    from eaief.ports import transaction
    from eaief.ports.storage import require_lease

    w = world
    service, ctx = await setup(w)
    local = engine(w, service, pipeline([]))
    run = (await local.start(ctx, await intake(w, ctx), "cancel")).run
    other = engine(w, service, pipeline([], wait=None)[:2])
    with pytest.raises(StorageConflict, match="Incompatible pipeline"):
        await other.acquire(run, "foreign")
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


@pytest.mark.ac("WP13-A3", "WP13-A7")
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
    service, other = await setup(w)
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

    from tests.requirements.examples import revise

    foreign = revise(cmd, created_by=other.principal)
    with pytest.raises(StorageConflict, match="not bound to this task"):
        await loop.run(other, foreign, round_limit=case.limit, deadline=end, lease=old)
    assert not entered and not await rows(w, EnrichmentRun)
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


@pytest.mark.ac("WP13-A1", "WP13-A4", "WP13-A7", "WP13-A8", "WP13-A9")
@pytest.mark.case("embedded-inspection")
@pytest.mark.parametrize(
    "case",
    ["supported", "unsupported", "unassessed", "cancelled", "close", "rebuild", "still-invalid"],
)
async def test_embedded_analysis_uses_the_gate_and_one_budgeted_call(world, case, tmp_path):
    await embedded_analysis(world, case, tmp_path)


@pytest.mark.ac("WP13-A8")
@pytest.mark.case("S4")
@pytest.mark.parametrize(
    "script",
    ["lost_reply", "reset_after", "server_error", "delayed", "non-idempotent refund", "crash"],
)
async def test_s4_readback_disposition(world, tmp_path, script):
    from tests.workflow.embedded import embedded_analysis
    from tests.workflow.outcomes import outcome

    await embedded_analysis(world, "action-" + script, tmp_path, exercise=outcome)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("recovery-continuation")
async def test_full_page_of_failed_claims_reaches_later_work_on_second_sweep(world):
    from sqlalchemy import select

    from eaief.adapters.storage.schema import leases, workflow_indexes
    from eaief.model import PolicyDecision, WorkflowRun
    from eaief.ports import transaction
    from eaief.ports.workflow_storage import workflow_data

    w = world
    service, ctx = await setup(w)
    calls = []
    old = engine(w, service, pipeline(calls), tick_seconds=11)
    live = engine(w, service, pipeline(calls), tick_limit=2, tenant_limit=2)
    held = [(await old.start(ctx, await intake(w, ctx), str(i))).run for i in range(2)]
    w.database.clock.advance(timedelta(seconds=1))
    last = (await live.start(ctx, await intake(w, ctx), "ready")).run

    async def snapshot():
        work = workflow_indexes["workflow_work"]
        async with transaction(w.database.store, ctx, write=False) as unit:
            page = await (await workflow_data(unit)).due(w.database.clock.now(), 3)
            db = unit.scope.db
            keys = (
                await db.execute(
                    select(work).filter_by(tenant=ctx.tenant).order_by(work.c.due, work.c.run)
                )
            ).all()
            claims = (await db.execute(select(leases).filter_by(tenant=ctx.tenant))).all()
        print("discovery", keys, claims)
        return page, keys, claims, await rows(w, WorkflowTimer), await rows(w, WorkflowRun)

    before = await snapshot()
    page = before[0]
    assert set(page[:2]) == set(held) and page[2:] == (last,)
    decisions, chain = len(await rows(w, PolicyDecision)), await w.chain()
    first = await live.tick("replacement")
    print("first", first)
    assert not first.processed and not calls
    assert first.failed == tuple((run, "storage-conflict") for run in page[:2])
    assert await snapshot() == before
    assert (len(await rows(w, PolicyDecision)), await w.chain()) == (decisions + 3, chain + 3)
    second = await live.tick("replacement")
    print("second", second)
    assert second.processed == (last,) and not second.failed and len(calls) == 1
    assert (await snapshot())[0] == page[:2]
    assert await live.tick("wrap") == first
    control = await old.tick("original")
    assert control.processed == page[:2] and not control.failed and len(calls) == 3


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("ordered-recovery-control")
async def test_all_good_pages_keep_due_order_as_claims_move_keys(world):
    from eaief.ports import transaction
    from eaief.ports.workflow_storage import workflow_data

    w = world
    service, ctx = await setup(w)
    calls = []
    live = engine(w, service, pipeline(calls), tick_limit=3, tenant_limit=2)
    for i in range(4):
        await live.start(ctx, await intake(w, ctx), str(i))
    async with transaction(w.database.store, ctx, write=False) as unit:
        ordered = await (await workflow_data(unit)).due(w.database.clock.now(), 4)
    assert len(set(ordered)) == 4
    for expected in (ordered[:2], ordered[2:], ()):
        tick = await live.tick("live")
        assert tick.processed == expected and not tick.failed
    assert len(calls) == 4


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("recovery-moving-boundary")
@pytest.mark.parametrize("vanished", [False, True])
async def test_recovery_keeps_the_discovered_bounds_across_changes(world, monkeypatch, vanished):
    from sqlalchemy import delete, text, update

    from eaief.adapters.storage.schema import workflow_indexes
    from eaief.adapters.storage.workflow import SQLWorkflowData, ticks
    from eaief.kernel.errors import StorageConflict
    from eaief.ports import transaction

    w = world
    service, ctx = await setup(w)
    old = engine(w, service, pipeline([]))
    live = engine(w, service, pipeline([]), tick_limit=2)
    clock = w.database.clock
    original = ticks(clock.now())
    runs = [(await old.start(ctx, await intake(w, ctx), str(i))).run for i in range(4)]
    a, b, c, upper = sorted(runs, key=lambda run: run.id)

    async def expect(*attempted):
        tick = await live.tick("live")
        assert tick.failed == tuple((r, "storage-conflict") for r in attempted)
        assert not tick.processed

    await expect(a, b)
    clock.advance(timedelta(seconds=1))
    early, late = [
        (await old.start(ctx, await intake(w, ctx), name)).run for name in ("early", "late")
    ]
    work = workflow_indexes["workflow_work"]
    # Change the projection only. The saved last and upper keys no longer exist.
    async with transaction(w.database.store, ctx) as unit:
        for run, due in ((early, original - 1), (b, original + 1)):
            await unit.scope.db.execute(
                update(work).filter_by(tenant=ctx.tenant, run=run.id).values(due=due)
            )
    # Only the fixture owner can simulate a physically missing row on PostgreSQL.
    async with w.database.admin.begin() as conn:
        if w.database.name == "postgres":
            await conn.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": ctx.tenant})
        for run in [upper, c] if vanished else [upper]:
            removed = await conn.execute(delete(work).filter_by(tenant=ctx.tenant, run=run.id))
            assert removed.rowcount == 1

    async def unavailable(*args, **kwargs):
        raise StorageConflict("Discovery unavailable.")

    with monkeypatch.context() as patch:
        patch.setattr(SQLWorkflowData, "due_page", unavailable)
        failed = await live.tick("live")
        assert not failed.processed and len(failed.failed) == 1
        assert failed.failed[0][0].id == ctx.tenant
    if not vanished:
        await expect(c)  # Short page ends this traversal. No refill or tail extension.
    await expect(early, a)  # Empty suffix wraps on the same visit.
    if vanished:
        await expect(b, late)
    else:
        await expect(c, b)
        await expect(late)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("recovery-short-page")
async def test_short_page_wraps_before_a_run_moves_into_the_old_suffix(world):
    from sqlalchemy import delete, text, update

    from eaief.adapters.storage.schema import workflow_indexes
    from eaief.adapters.storage.workflow import ticks
    from eaief.ports import transaction

    w = world
    service, ctx = await setup(w)
    old = engine(w, service, pipeline([]))
    live = engine(w, service, pipeline([]), tick_limit=2)
    clock = w.database.clock
    runs = [(await old.start(ctx, await intake(w, ctx), str(i))).run for i in range(3)]
    a, b, c = sorted(runs, key=lambda run: run.id)
    clock.advance(timedelta(seconds=2))
    upper = (await old.start(ctx, await intake(w, ctx), "upper")).run

    async def page():
        tick = await live.tick("live")
        assert not tick.processed
        assert all(code == "storage-conflict" for _, code in tick.failed)
        return [run for run, _ in tick.failed]

    assert await page() == [a, b]
    work = workflow_indexes["workflow_work"]
    async with w.database.admin.begin() as conn:
        if w.database.name == "postgres":
            await conn.execute(text("SELECT eaief_bind_tenant(:tenant)"), {"tenant": ctx.tenant})
        removed = await conn.execute(delete(work).filter_by(tenant=ctx.tenant, run=upper.id))
        assert removed.rowcount == 1
    assert await page() == [c]
    # Without an immediate wrap this new key would make the old suffix nonempty again.
    async with transaction(w.database.store, ctx) as unit:
        await unit.scope.db.execute(
            update(work).filter_by(tenant=ctx.tenant, run=a.id).values(due=ticks(clock.now()) - 1)
        )
    assert [await page(), await page()] == [[b, c], [a]]


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("overlapping-recovery")
async def test_serving_and_recovery_share_one_traversal(world, tmp_path, monkeypatch):
    from dataclasses import replace

    import anyio

    from eaief import Engine

    async def check(w, ctx, host, *args):
        (service,) = host.config.access.coordinators
        old = engine(w, service, pipeline([]))
        runs = [(await old.start(ctx, await intake(w, ctx), str(i))).run for i in range(5)]
        ordered = sorted(runs, key=lambda run: run.id)
        options = host.config.options | {"tick_limit": 2, "tenant_limit": 2, "tick_seconds": 120}
        tasks = Engine(replace(host.config, options=options)).tasks
        claimed, entered = anyio.Event(), anyio.Event()
        attempts, results = [], []
        tick, acquire = tasks.workflow.tick, tasks.workflow.acquire
        discover = tasks.workflow._discover
        discovered = anyio.Event()

        async def read_page(*args):
            page = await discover(*args)
            if claimed.is_set():
                discovered.set()
            return page

        async def record(holder, *, sweep):
            if claimed.is_set():
                entered.set()
            result = await tick(holder, sweep=sweep)
            results.append(result)
            return result

        async def pause(run, holder):
            attempts.append(run)
            if len(attempts) == 1:
                claimed.set()
                # The ledger sweep precedes discovery. Entry alone cannot prove exclusion.
                with anyio.fail_after(4):
                    await entered.wait()
                    if not tasks.workflow._tick_lock.statistics().tasks_waiting:
                        await discovered.wait()
            return await acquire(run, holder)

        monkeypatch.setattr(tasks.workflow, "_discover", read_page)
        monkeypatch.setattr(tasks.workflow, "tick", record)
        monkeypatch.setattr(tasks.workflow, "acquire", pause)
        with anyio.fail_after(60):
            async with anyio.create_task_group() as group:
                group.start_soon(tasks.serve)
                await claimed.wait()
                for _ in range(5):
                    await tasks.recover()
                await tasks.close()
        assert attempts == ordered * 2
        assert [tick.failed for tick in results] == [
            tuple((run, "storage-conflict") for run in page)
            for page in (ordered[:2], ordered[2:4], ordered[4:]) * 2
        ]
        assert all(not tick.processed for tick in results)

    await embedded_analysis(world, "supported", tmp_path, interruption=check)


async def _sweep_through_second_engine(w):
    """A can sweep B, but B's stage must still see A's active sweep."""
    from dataclasses import replace

    import anyio

    from eaief.kernel.errors import ConfigurationError

    service, ctx = await setup(w)
    first, *rest = pipeline([], wait=None)
    visited = []

    async def sweep_second(invocation):
        visited.append(invocation.run.id)
        inner = await second_engine.tick("inner")
        assert len(inner.processed) == 1 and not inner.failed
        return first.apply

    async def sweep_first(invocation):
        with anyio.fail_after(2), pytest.raises(ConfigurationError, match="same engine"):
            await first_engine.tick("nested")
        visited.append(invocation.run.id)
        return first.apply

    def worker(prepare):
        return engine(w, service, (replace(first, prepare=prepare), *rest), tick_limit=1)

    first_engine = worker(sweep_second)
    second_engine = worker(sweep_first)
    runs = [(await first_engine.start(ctx, await intake(w, ctx), str(i))).run for i in range(2)]
    outer = await first_engine.tick("outer")
    assert len(outer.processed) == 1 and not outer.failed
    assert sorted(visited) == sorted(run.id for run in runs)
    for run in runs:
        op = await first_engine.query(ctx, run)
        assert op.task.revision == 2 and op.status == "running"


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("nested-recovery")
@pytest.mark.parametrize("caller", ["same-and-outside", "child-and-outliving", "cross-engine"])
async def test_recovery_refuses_only_the_running_sweeps_own_callers(
    world, tmp_path, monkeypatch, caller
):
    from dataclasses import replace

    import anyio

    from eaief import Engine
    from eaief.kernel.errors import ConfigurationError

    if caller == "cross-engine":
        await _sweep_through_second_engine(world)
        return
    child = caller == "child-and-outliving"

    async def check(w, ctx, host, *args):
        (service,) = host.config.access.coordinators
        old = engine(w, service, pipeline([]))
        runs = [(await old.start(ctx, await intake(w, ctx), str(i))).run for i in range(3)]
        ordered = sorted(runs, key=lambda run: run.id)
        options = host.config.options | {"tick_limit": 2, "tenant_limit": 2}
        tasks = Engine(replace(host.config, options=options)).tasks
        local = tasks.workflow
        acquire = local.acquire
        refused, resume, entered = anyio.Event(), anyio.Event(), anyio.Event()
        results = []

        async def nested():
            before = local._positions.copy()
            with anyio.fail_after(2), pytest.raises(ConfigurationError, match="same engine"):
                await tasks.recover()
            assert local._positions == before
            assert local._tick_lock.locked() and not local._tick_lock.statistics().tasks_waiting
            refused.set()

        async def follow():
            if child:
                await nested()
            await resume.wait()
            entered.set()
            results.append(await tasks.recover())

        async def claim(run, holder):
            if run == ordered[0]:
                if child:
                    group.start_soon(follow)
                    await refused.wait()
                else:
                    await nested()
                    resume.set()
                    await entered.wait()
                    assert local._tick_lock.statistics().tasks_waiting == 1
            return await acquire(run, holder)

        monkeypatch.setattr(local, "acquire", claim)
        with anyio.fail_after(45):
            async with anyio.create_task_group() as group:
                if not child:
                    group.start_soon(follow)  # Independent of the sweep about to start.
                outer = await tasks.recover()
                resume.set()  # A child can now recover with its inherited context.
        (following,) = results
        assert outer.failed == tuple((run, "storage-conflict") for run in ordered[:2])
        assert following.failed == ((ordered[2], "storage-conflict"),)
        assert not outer.processed and not following.processed

    await embedded_analysis(world, "supported", tmp_path, interruption=check)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("unhandled-nested-recovery")
async def test_uncaught_nested_sweep_fails_the_stage_without_retry(world):
    from dataclasses import replace

    w = world
    service, ctx = await setup(w)
    first, second, last = pipeline([], wait=None)

    async def prepare(invocation):
        if invocation.run.id == blocked.id:
            await local.tick("nested")
        return last.apply

    local = engine(w, service, (first, second, replace(last, prepare=prepare)))
    runs = [(await local.start(ctx, await intake(w, ctx), str(i))).run for i in range(2)]
    blocked, other = sorted(runs, key=lambda run: run.id)
    # A retryable error in the enriching state would schedule another attempt.
    for run in runs:
        await drive(local, service, run)
        await drive(local, service, run)
    tick = await local.tick("outer")
    assert tick.processed == (blocked, other) and not tick.failed
    op = await local.query(ctx, blocked)
    assert (op.status, op.problem_code) == ("failed", "invalid-configuration")
    assert (await local.query(ctx, other)).status == "completed"
    assert not await rows(w, WorkflowTimer)


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("recovery-interrupted-page")
async def test_interrupted_page_continues_after_the_last_attempt(world, monkeypatch):
    w = world
    service, ctx = await setup(w)
    old = engine(w, service, pipeline([]))
    live = engine(w, service, pipeline([]), tick_limit=2)
    runs = [(await old.start(ctx, await intake(w, ctx), str(i))).run for i in range(3)]
    first, second, third = sorted(runs, key=lambda run: run.id)

    async def interrupted(run, holder):
        assert run == first
        raise InterruptedError("Worker stopped")

    with monkeypatch.context() as patch:
        patch.setattr(live, "acquire", interrupted)
        with pytest.raises(InterruptedError):
            await live.tick("interrupted")
    tick = await live.tick("next")
    assert tick.failed == ((second, "storage-conflict"), (third, "storage-conflict"))


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("held-run-visibility")
async def test_serve_discards_held_run_result_after_audited_permit(
    world, tmp_path, caplog, monkeypatch
):
    """Observe a single serving sweep, including the tick that the service discards."""
    import logging
    from dataclasses import replace

    import anyio

    from eaief import Engine

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        original = engine.tasks
        tasks = Engine(replace(engine.config, actions=None)).tasks
        # Embedded analysis and governed action pipelines built at 4fd7b05.
        assert tasks.workflow.pipeline == (
            "sha256:8c0bca8aaf635a283a9bb79e31ac83ec9e6818df4ee24fd032351d14c2b547ea"
        )
        assert original.workflow.pipeline == (
            "sha256:439184935c4c99b7e40289d6953aaa1d67c338150f7d71077010187a3c6f4f71"
        )
        with caplog.at_level(logging.INFO, logger="eaief"):
            op = await original.create(ctx, create, prompt, envelope, t.s)
        assert any(op.run.id in r.getMessage() for r in caplog.records)
        checkpoints = await rows(w, StageCheckpoint)
        before = {r.id for r in await rows(w, PolicyAuditRecord)}
        tick, flush = tasks.workflow.tick, tasks.spans.flush
        ticks, returned = [], []
        flushed = anyio.Event()

        async def observe(*args, **kwargs):
            ticks.append(await tick(*args, **kwargs))
            return ticks[-1]

        async def exported():
            await flush()
            if ticks:
                flushed.set()

        async def serve():
            returned.append(await tasks.serve())

        monkeypatch.setattr(tasks.workflow, "tick", observe)
        monkeypatch.setattr(tasks.spans, "flush", exported)
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger="eaief"), anyio.fail_after(20):
            async with anyio.create_task_group() as group:
                group.start_soon(serve)
                await flushed.wait()
                await tasks.close()
        messages = [r.getMessage() for r in caplog.records if r.name.startswith("eaief")]
        audit = [r for r in await rows(w, PolicyAuditRecord) if r.id not in before]
        print("serve", ticks, returned, messages, [(r.action, r.outcome) for r in audit])
        (result,) = ticks
        assert result.failed == ((op.run, "storage-conflict"),) and not result.processed
        assert returned == [None]
        assert not any(op.run.id in m or "storage-conflict" in m for m in messages)
        assert [(r.action, r.outcome) for r in audit if r.resource == op.run] == [
            ("workflow.acquire", "permit")
        ]
        assert await rows(w, StageCheckpoint) == checkpoints
        # Direct recovery delivers the failure on the same hold.
        assert await Engine(tasks.config).tasks.recover() == result

    await embedded_analysis(world, "action-approved", tmp_path, interruption=check)
