"""Injected-clock boundaries and recovery of interrupted store-only work."""

from dataclasses import replace
from datetime import timedelta

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.model import StageCheckpoint, Task, TaskState, WorkflowTimer
from eaief.ports import transaction
from eaief.ports.workflow import Advance
from tests.workflow.examples import drive, engine, intake, pipeline, rows, setup, temporary_failure

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("expiry-at-publication")
async def test_renewal_requires_the_exact_unexpired_fence_and_rollback_on_loss(world):
    w = world
    service, ctx = await setup(w)
    calls = []
    stages = pipeline(calls, wait=None)
    clock = w.database.clock

    def expire(point, record):
        if point == "publishing":
            clock.advance(timedelta(seconds=61))

    local = engine(w, service, stages, barrier=expire)
    run = (await local.start(ctx, await intake(w, ctx), "renew")).run
    lease = await local.acquire(run, "first")
    clock.advance(timedelta(seconds=14))
    assert await local.renew(lease) == lease
    clock.advance(timedelta(seconds=1))
    fresh = await local.renew(lease)
    assert fresh.fence == lease.fence and fresh.expires_at == lease.expires_at + timedelta(
        seconds=15
    )
    with pytest.raises(StorageConflict):
        await local.resume(ctx, run, lease)
    assert calls == []
    with pytest.raises(StorageConflict):
        await local.resume(ctx, run, fresh)
    assert len(calls) == 1 and not await rows(w, StageCheckpoint)
    assert (await local.query(ctx, run)).task.revision == 1
    with pytest.raises(StorageConflict):
        await local.renew(fresh)
    recovered = engine(w, service, stages)
    assert (await recovered.tick("second")).processed == (run,)
    (step,) = await rows(w, StageCheckpoint)
    assert step.fence > fresh.fence
    assert len(calls) == 2 and calls[0][1].request_id == calls[1][1].request_id


@pytest.mark.ac("WP13-A3")
@pytest.mark.case("bounded-retry")
@pytest.mark.parametrize("recover", [True, False])
async def test_retry_only_on_explicit_problem_and_within_configured_bound(
    world, recover, monkeypatch
):
    w = world
    service, ctx = await setup(w)
    calls = []

    async def work(step):
        if not recover or step.run.attempt == 1:
            raise temporary_failure(monkeypatch, "Unavailable")

    local = engine(w, service, pipeline(calls, wait=None, work=work), retries=1)
    run = (await local.start(ctx, await intake(w, ctx), "retry")).run
    for _ in range(3):
        op = await drive(local, ctx, run)
    assert op.status == "running" and op.problem_code == "temporary-workshop-problem"
    (task,) = await rows(w, Task)
    assert task.state == "retry_wait"
    with pytest.raises(StorageConflict):
        await local.acquire(run, "early")
    w.database.clock.advance(timedelta(seconds=5))
    result = await drive(local, ctx, run)
    assert result.status == ("completed" if recover else "failed")
    (timer,) = await rows(w, WorkflowTimer)
    assert timer.state == "fired" and timer.created_by == service.principal
    assert calls[-1][1].request_id == calls[-2][1].request_id
    assert sorted(r.attempt for r in await rows(w, StageCheckpoint) if r.stage == "finish") == [
        1,
        2,
    ]
    (end,) = await rows(w, Task)
    assert end.transition_reason == (None if recover else "retry_exhausted")


@pytest.mark.ac("WP13-A3", "WP13-A4")
@pytest.mark.case("deadline-or-fault")
@pytest.mark.parametrize("fault", ["task", "stage", "programming"])
async def test_deadlines_and_programming_errors_end_without_a_retry(world, fault, caplog):
    w = world
    service, ctx = await setup(w)
    calls = []

    async def work(step):
        if fault == "programming":
            raise RuntimeError("Private detail")
        w.database.clock.advance(timedelta(seconds=30))

    local = engine(
        w,
        service,
        pipeline(calls, wait=10 if fault == "task" else None, work=work),
        task_seconds=3 if fault == "task" else 90,
    )
    run = (await local.start(ctx, await intake(w, ctx), "bound")).run
    await drive(local, ctx, run)
    if fault == "task":
        w.database.clock.advance(timedelta(seconds=3))
    else:
        await drive(local, ctx, run)
    op = await drive(local, ctx, run)
    assert op.status == "failed"
    assert op.problem_code == ("internal-error" if fault == "programming" else "operation-timeout")
    assert "Private detail" not in op.model_dump_json()
    diagnostics = [row for row in caplog.records if row.name == "eaief.adapters.workflow.local"]
    if fault == "programming":
        (record,) = diagnostics
        assert (
            record.getMessage()
            == f"Stage failed. run={run.id} cursor=2 attempt=1 error=RuntimeError"
        )
        assert record.exc_info is None and record.stack_info is None
        assert "Private detail" not in str(vars(record))
    else:
        assert not diagnostics
    assert len(calls) == (1 if fault == "task" else 3)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        history = await (await unit.repository(Task)).history(op.task.id)
    assert history[-1].state == "failed" and all(t.state != "retry_wait" for t in history)
    if fault == "task":
        assert history[-2].state == "blocked" and history[-2].transition_reason == "deadline"


@pytest.mark.ac("WP13-A4", "WP13-A6")
@pytest.mark.case("unassessed-block")
async def test_unassessed_is_a_blocked_edge_only(world):
    w = world
    service, ctx = await setup(w)
    first, second, last = pipeline([], wait=None)

    async def unassessed(step):
        return Advance(TaskState.BLOCKED, reason="unassessed")

    local = engine(w, service, (first, second, replace(last, name="gate", apply=unassessed), last))
    run = (await local.start(ctx, await intake(w, ctx), "unassessed")).run
    for _ in range(3):
        op = await drive(local, ctx, run)
    assert op.status == "running"
    (task,) = await rows(w, Task)
    assert (task.state, task.transition_reason, task.outcome) == ("blocked", "unassessed", None)
    assert op.task.revision == task.revision
    from eaief.model import WorkflowTimer

    (timer,) = await rows(w, WorkflowTimer)
    assert timer.kind == "deadline" and timer.state == "pending"
    w.database.clock.set(timer.due)
    assert (await local.tick("deadline")).processed == (run,)
    (closed,) = await rows(w, WorkflowTimer)
    assert closed.state == "cancelled"
    assert (await local.query(ctx, run)).status == "failed"


@pytest.mark.ac("WP13-A7")
@pytest.mark.case("recover-model-budget")
@pytest.mark.parametrize("crash", ["before", "incomplete", "terminal"])
async def test_expiry_never_reuses_a_booked_send(world, monkeypatch, crash):
    from eaief.kernel.canonical import canonical_json
    from eaief.kernel.errors import BudgetRefused, ObservationUnconfirmed
    from eaief.model import ModelObservation, Reservation
    from eaief.ports import transaction
    from eaief.services.budget import BudgetLedger
    from tests.contract.test_model_observation_recovery import (
        EXCHANGE,
        TEXT,
        Writes,
        provider,
        request,
    )
    from tests.integration.test_budget_ledger import STAGE, definition, expiry, figures, quantity
    from tests.policy.examples import permit
    from tests.providers.invocations import invocations
    from tests.security.test_provider_transport import Keys, peer

    w = world
    dest = w.target(prefix="dst")
    await w.install(permit("*"), destinations={dest.id: "public"})
    ledger = BudgetLedger(w.service)
    task = w.target("task", "tsk")
    budget = definition(w, task, "tenant", 2)
    await ledger.configure(w.request(), budget)
    write = Writes(monkeypatch)
    delivered = []
    ctx = w.request()
    async with peer() as (url, received, replies, connections):
        live = provider(w, dest, url, Keys())

        async def interrupt():
            if crash != "before":
                if crash == "incomplete":
                    write.fault = (2, "rollback")
                replies.append((200, canonical_json(EXCHANGE["response"])))
                result = await live.complete(ctx, request())
                delivered.append(result.text)
            raise RuntimeError("Interrupted before settlement")

        with pytest.raises(ObservationUnconfirmed if crash == "incomplete" else RuntimeError):
            await ledger.call(
                ctx,
                task,
                STAGE,
                (quantity(2),),
                expiry(w),
                interrupt,
                lambda *_: pytest.fail("unexpected settlement"),
                consumes=frozenset({"calls"}),
            )
        assert len(received) == len(connections) == int(crash != "before")
        assert delivered == ([TEXT] if crash == "terminal" else [])
    async with transaction(w.database.store, w.ctx, False) as unit:
        (hold,) = await (await unit.repository(Reservation)).list()
        observed = await (await unit.repository(ModelObservation)).list()
    assert [row.call.state for row in observed] == {
        "before": [],
        "incomplete": ["incomplete"],
        "terminal": ["completed"],
    }[crash]
    assert len(await invocations(w)) == int(crash != "before")
    assert await figures(ledger, w, budget) == (2, 0, False)
    w.database.clock.advance(timedelta(seconds=5))
    if crash == "incomplete":
        # Another admission may arrive before the recovery tick.
        with pytest.raises(BudgetRefused):
            await ledger.reserve(w.request(), task, STAGE, (quantity(1),), expiry(w))
    if crash == "incomplete":
        receipt = await ledger.expire(w.request(), task, hold.id)
    else:
        sweep = w.request()
        (receipt,) = await ledger.sweep(sweep, w.tenant, 1)
        assert await ledger.sweep(sweep, w.tenant, 1) == (receipt,)
    assert not await ledger.sweep(w.request(), w.tenant, 1)
    assert (receipt.state, receipt.basis) == {
        "before": ("expired", None),
        "terminal": ("settled", "actual"),
        "incomplete": ("settled", "unknown"),
    }[crash]
    assert await figures(ledger, w, budget) == (
        0,
        {"before": 0, "terminal": 1, "incomplete": 2}[crash],
        False,
    )
    assert len(await invocations(w)) == int(crash != "before")
    assert await ledger.expire(w.request(), task, hold.id) == receipt


@pytest.mark.ac("WP13-A8")
@pytest.mark.case("S4")
@pytest.mark.parametrize(
    "script",
    [
        "no_answer",
        "reset_before",
        "unavailable",
        "stale",
        "partial",
        "different",
        "completed correction",
        "uncertain correction",
        "irreversible",
    ],
)
async def test_s4_unresolved_disposition(world, tmp_path, script, monkeypatch):
    from tests.workflow.embedded import embedded_analysis
    from tests.workflow.examples import OPTIONS
    from tests.workflow.outcomes import outcome

    if script in ("completed correction", "uncertain correction"):
        # Both scripts submit and compensate in RUN-16. Allow 1.5 times the loaded
        # PostgreSQL 14 maximum for completed correction (26.51 s), within the
        # 60 s lease less 15 s renewal.
        monkeypatch.setitem(OPTIONS, "stage_seconds", 40)
    await embedded_analysis(world, "action-" + script, tmp_path, exercise=outcome)
