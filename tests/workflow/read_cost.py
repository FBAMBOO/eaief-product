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
        if n in (1, 25):
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(SQLUnit, "repository", original_port)
                plain[n], control = await measure()
            assert result == control
    # Each of five lookups crosses one chunk boundary. Cancel reads twice.
    assert counts[1] == plain[1]
    assert counts[1] == counts[25] == counts[100], counts
    assert counts[101] == (counts[100][0] + 5, counts[100][1] + 10)
    for n, (read, cancel) in plain.items():
        assert (read, cancel) == (plain[1][0] + 5 * (n - 1), plain[1][1] + 10 * (n - 1))


async def altered_histories(w, ctx, old, new, op, command):
    """Compare the raw reader and its delivered decision at each short circuit."""
    from dataclasses import asdict

    from sqlalchemy import insert

    from eaief.adapters.storage.records import RevisionRepository, revision_values
    from eaief.adapters.storage.schema import revisions
    from eaief.kernel.canonical import canonical_json
    from eaief.kernel.errors import MissingRecord, StorageIntegrity
    from eaief.ports.workflow import Settlement
    from eaief.services import task_settlement
    from eaief.services.task_layout import recognise
    from tests.oracles import settlement
    from tests.requirements.examples import revise
    from tests.workflow.upgrade import position

    run, task, _ = await position(w, op)
    async with transaction(w.database.store, ctx, write=False) as unit:
        history = await recognise(unit, run, task)
    assert history and history.layout.roles is None
    validation = history.steps["RUN-18"]
    proof = Settlement(
        proof=(
            (
                Ref("other_registered", validation.id, validation.revision, ctx.tenant),
                validation.digest,
            ),
        )
    )

    async def check(records, expected, *, overflow=None):
        unit = await w.database.store.begin(ctx)
        try:
            for row in records:
                if row is overflow:
                    data = row.model_dump(mode="json", by_alias=True)
                    data["created_at"] = "0001-01-01T00:00:00+23:00"
                    values = revision_values(row, canonical_json(data))
                    await unit.scope.db.execute(insert(revisions).values(values))
                else:
                    await (await unit.repository(type(row))).append(row, row.revision - 1)
            for method, args in (("_analysis", (history, task)), ("disposition", (run, task))):
                outcomes = []
                for reader in (settlement, task_settlement):
                    try:
                        outcomes.append(await getattr(reader, method)(unit, *args))
                    except (MissingRecord, StorageIntegrity, OverflowError) as exc:
                        outcomes.append((type(exc), exc.args))
                assert outcomes[0] == outcomes[1]
                if expected is MissingRecord and method == "disposition":
                    assert outcomes[0] == Settlement()
                elif expected in (MissingRecord, StorageIntegrity, OverflowError):
                    assert outcomes[0][0] is expected
                else:
                    assert outcomes[0] == expected
            if overflow is not None:
                repo = await unit.repository(type(overflow))
                kind = "plan" if isinstance(overflow, m.Plan) else "execution"
                key = Ref(kind, overflow.id, overflow.revision, ctx.tenant)
                assert await repo.get_many((key,)) == {}
        finally:
            await unit.rollback()

    plan, execution, receipt, ballot, vote = other_action(w)
    own = revise(plan, task=asdict(op.task))
    pending = Settlement(pending=receipt.execution)
    await check((plan, execution, receipt, ballot, vote), proof)
    await check((own, execution), pending)
    await check((own, ballot), Settlement())
    await check((own, vote), Settlement())
    # Only the receipt names the older execution that belongs to this task.
    unrelated, other, *_ = other_action(w)
    latest = revise(execution, revision=2, plan=asdict(other.plan))
    await check((own, unrelated, execution, latest), proof)
    await check((own, unrelated, execution, latest, receipt), Settlement())
    await check((receipt,), MissingRecord)
    superseding = revise(own, revision=2, previous=asdict(execution.plan), task=asdict(plan.task))
    await check((own, superseding, execution), pending)

    first, last = sorted((execution, other), key=lambda row: row.id)
    missing = replace(execution.plan, revision=2)
    before = revise(first, plan=asdict(missing))
    after = revise(last, plan=asdict(missing))
    target = revise(last, plan=asdict(execution.plan))
    initial = revise(first, plan=asdict(execution.plan))
    await check((own, before, target), MissingRecord)
    await check((own, initial, after), Settlement(Ref("execution", initial.id, 1, ctx.tenant)))

    # PostgreSQL cannot bind this revision. The first execution already matches.
    beyond = revise(last, plan=asdict(replace(execution.plan, revision=2**31)))
    found = Settlement(Ref("execution", initial.id, 1, ctx.tenant))
    await check((own, initial, beyond), found)

    # UTC conversion of this damaged row underflows. Only an ordered read can
    # decide whether that error is observable, even when the key was prefetched.
    broken = revise(last, plan=asdict(other.plan))
    earlier = revise(first, plan=asdict(other.plan))
    await check((own, unrelated, initial, broken), found, overflow=unrelated)
    await check((own, unrelated, earlier, target), OverflowError, overflow=unrelated)

    # Both execution heads point elsewhere. Only the receipts reach revision 1.
    other_head = revise(other, revision=2)
    rows = (own, unrelated, execution, latest, other, other_head)
    _, _, another_receipt, *_ = other_action(w)
    left, right = sorted((receipt, another_receipt), key=lambda row: row.id)
    bad = replace(receipt.execution, id=other.id)
    good = receipt.execution
    for one, two, expected in ((good, bad, Settlement()), (bad, good, OverflowError)):
        receipts = (revise(left, execution=asdict(one)), revise(right, execution=asdict(two)))
        await check((*rows, *receipts), expected, overflow=other)

    # A faulty adapter can omit a hit or return a different row under the requested key.
    for wrong in (None, superseding, revise(plan, tenant="studio"), unrelated):

        async def prefetch(repo, refs, wrong=wrong):
            return {} if wrong is None else dict.fromkeys(refs, wrong)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(RevisionRepository, "get_many", prefetch)
            await check((own, execution), pending)

    # A later unreadable plan must not pre-empt an earlier pending execution.
    read = RevisionRepository._read

    async def refuse(repo, row, **kwargs):
        if row["identifier"] == unrelated.id:
            raise StorageIntegrity("Unreadable plan.")
        return await read(repo, row, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(RevisionRepository, "_read", refuse)
        await check(
            (own, unrelated, initial, broken),
            Settlement(Ref("execution", initial.id, 1, ctx.tenant)),
        )
        await check((unrelated, broken), StorageIntegrity)
