"""Foreign read measurements on a real validating analysis run."""

from contextlib import asynccontextmanager
from dataclasses import replace

import pytest
from sqlalchemy import event

from eaief import Engine
from eaief import model as m
from eaief.adapters.storage import SQLUnit
from eaief.kernel.canonical import digest
from eaief.kernel.refs import Ref
from eaief.model.state_machines import ApprovalState, ExecutionState
from eaief.ports import transaction
from tests.requirements.examples import meta
from tests.workflow.embedded import embedded_analysis


def other_action(w):
    """Create a distinct task's plan, execution, readback, ballot and vote."""
    plan = m.Plan(**meta(w, "pln"), task=w.target("task", "tsk"), steps=())
    target = Ref("plan", plan.id, 1, plan.tenant)
    decision = w.target("policy_decision", "pol")
    execution = m.Execution(
        **meta(w, "exe"),
        plan=target,
        intent=w.target(prefix="act"),
        decision=decision,
        approvals=(),
        state=ExecutionState.VERIFIED,
        idempotency_key=plan.id,
        fence=1,
    )
    receipt = m.Receipt(
        **meta(w, "rcp"),
        execution=Ref("execution", execution.id, 1, execution.tenant),
        observed_at=execution.created_at,
        effect_digest=digest("observed"),
        evidence=(),
    )
    binding = m.ApprovalBinding(
        intent_digest=digest("intent"), plan=target, policy_decision=decision
    )
    ballot = m.ApprovalRequest(
        **meta(w, "arq"),
        binding=binding,
        requester=w.ctx.principal,
        approvers=("Lee",),
        quorum=1,
        expires_at=execution.created_at,
    )
    vote = m.Approval(
        **meta(w, "apr"),
        binding=binding,
        approver="Lee",
        state=ApprovalState.APPROVED,
        request=Ref("approval_request", ballot.id, 1, ballot.tenant),
    )
    return plan, execution, receipt, ballot, vote


async def validating(world, tmp_path, observe):
    """Stop just after validation so a replacement needs cancellation evidence."""
    from tests.integration.test_budget_ledger import definition

    async def check(w, ctx, engine, t, action, create, prompt, envelope, sent):
        old = engine.tasks
        op = await old.create(ctx, create, prompt, envelope, t.s)
        t.task = op.task
        for level in ("task", "stage", "tenant"):
            await old.config.calls.ledger.configure(w.request(), definition(w, op.task, level, 1))
        for name in old.stages[2:]:
            lease = await old.workflow.acquire(op.run, "inspection")
            await old.workflow.advance(ctx, op.run, lease)
            if name == "RUN-18":
                break
        assert (await old.read(ctx, op.task)).task.state == "validating"
        new = Engine(replace(old.config, options={**old.config.options, "tick_seconds": 11})).tasks
        assert new.workflow.pipeline != old.workflow.pipeline
        command = m.CancelTask(
            **meta(w, "cmd"), task=op.task, idempotency_key="stop", reason="Stop analysis"
        )
        await observe(w, ctx, old, new, op, command)

    await embedded_analysis(world, "supported", tmp_path, interruption=check)


async def seed(w, count):
    async with transaction(w.database.store, w.ctx) as unit:
        for _ in range(count):
            for record in other_action(w):
                await (await unit.repository(type(record))).append(record, 0)


async def statements(w, operation):
    count = 0

    def observe(*args):
        nonlocal count
        count += 1

    engine = w.database.store.engine.sync_engine
    event.listen(engine, "before_cursor_execute", observe)
    try:
        result = await operation
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    return count, result


async def compare_cost(w, ctx, old, new, op, command):
    from types import SimpleNamespace

    repository = SQLUnit.repository

    async def original_port(unit, model):
        repo = await repository(unit, model)
        if model in (m.Plan, m.Execution):
            return SimpleNamespace(get=repo.get, list=repo.list, history=repo.history)
        return repo

    write = new.workflow._write

    @asynccontextmanager
    async def temporary(*args):
        async with write(*args) as change:
            change.unit.commit = change.unit.rollback
            yield change

    async def measure():
        read, view = await statements(w, new.read(ctx, op.task))
        # Exercise the writer but leave this exact run available for the next sample.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(new.workflow, "_write", temporary)
            cancel, reply = await statements(w, new.cancel(ctx, command))
        assert reply.status == "cancelled"
        return (read, cancel), (view, reply)

    previous = 0
    counts, plain = {}, {}
    for n in (1, 25, 100, 101):
        await seed(w, n - previous)
        previous = n
        counts[n], result = await measure()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(SQLUnit, "repository", original_port)
            plain[n], control = await measure()
        assert result == control
    # Each of five lookups crosses one chunk boundary. Cancel reads twice.
    assert counts[1] == counts[25] == counts[100], counts
    assert counts[101] == (counts[100][0] + 5, counts[100][1] + 10)
    for n, (read, cancel) in plain.items():
        assert (read, cancel) == (plain[1][0] + 5 * (n - 1), plain[1][1] + 10 * (n - 1))
