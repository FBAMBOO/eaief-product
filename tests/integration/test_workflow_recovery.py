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
