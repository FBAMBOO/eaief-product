"""Compensate a real mismatch and independently inspect what the workflow published."""

import json
import signal
from dataclasses import asdict, replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from eaief.adapters.storage.schema import audit_entries, outbox
from eaief.kernel.errors import InvalidValue, StorageConflict
from eaief.kernel.refs import Ref
from eaief.model import (
    ApprovalRequest,
    Execution,
    Plan,
    Receipt,
    RequestExecution,
    StageCheckpoint,
    Task,
    TaskState,
    Validation,
)
from eaief.ports import transaction
from eaief.ports.workflow import Advance
from eaief.services.execution.journal import execution_ref
from eaief.services.task_actions import check_binding
from tests.integration.test_workflow_processes import workers
from tests.oracles.workflow_history import (
    _check_audits,
    _check_edges,
    action_stages,
    completed_history,
    suspended_history,
)
from tests.workflow.action_checks import approve, resume
from tests.workflow.examples import rows
from tests.workflow.outcomes import correct


async def snapshot(w, ctx, view):
    async with transaction(w.database.store, ctx, write=False) as unit:
        q = (
            select(outbox.c.wire)
            .where(outbox.c.tenant == ctx.tenant, outbox.c.subject == view.task.id)
            .order_by(outbox.c.sequence)
        )
        return (
            await (await unit.repository(Task)).history(view.task.id),
            (await unit.scope.db.execute(q)).scalars().all(),
            sorted(
                (
                    m
                    for m in await (await unit.repository(StageCheckpoint)).list()
                    if m.run == view.operation.run
                ),
                key=lambda m: m.sequence,
            ),
        )


async def kill(w, ctx, tasks, op, view, root, lease):
    specs = [
        {
            key: getattr(stage, key)
            for key in (
                "name",
                "version",
                "signal",
                "iteration",
                "after_answer",
                "resume_question",
                "settles",
                "proposal",
            )
        }
        for stage in tasks.workflow.stages
    ]
    dispatch = {"settlement": asdict(execution_ref(root)), "digest": root.digest, "specs": specs}
    before = await snapshot(w, ctx, view)
    result = await workers(
        w, tasks.access.coordinators[0], op.run, "intermediate", lease, dispatch=dispatch
    )
    assert result == [(-signal.SIGKILL, "intermediate")]
    assert before == await snapshot(w, ctx, view)
    assert await tasks.read(ctx, op.task) == view
    assert lease.expires_at > w.database.clock.now()
    assert lease.holder != "contender"
    with pytest.raises(StorageConflict, match="The resource is leased"):
        await tasks.workflow.acquire(op.run, "contender")
    assert before == await snapshot(w, ctx, view)
    assert await tasks.read(ctx, op.task) == view
    w.database.clock.advance(timedelta(seconds=61))
    fresh = await tasks.workflow.acquire(op.run, "fresh")
    assert fresh.fence > lease.fence
    return fresh


async def check_commit(w, ctx, op, before, current, settled, states):
    history, _, marks = await snapshot(w, ctx, before)
    revisions = history[before.task.revision :]
    assert [r.state for r in revisions] == states
    assert all(r.transition_reason is None for r in revisions if r.state != "failed")
    assert all(r.delivery is None and r.outcome is None for r in revisions)
    assert current.task == history[-1] and current.pending_execution is None
    (mark,) = [m for m in marks if m.stage == "RUN-17"]
    assert mark.run == op.run
    assert mark.inputs == ((before.operation.task, before.task.digest),)
    assert mark.outputs == ((current.operation.task, current.task.digest), settled)
    assert len(mark.events) == len(states)
    async with transaction(w.database.store, ctx, write=False) as unit:
        await _check_edges(unit, ctx.tenant, history, marks)
        await _check_audits(unit, ctx.tenant, marks)
        audit = select(audit_entries.c.wire).where(audit_entries.c.tenant == ctx.tenant)
        commits = []
        for wire in (await unit.scope.db.execute(audit)).scalars():
            row = json.loads(wire)
            if row.get("action") == "workflow.stage.committed":
                records = [Ref(**r) for r in row["details"]["records"]]
                if any(ref.id == mark.id for ref in records):
                    commits.append(records)
        (commit,) = commits
        assert commit.index(settled[0]) < commit.index(current.operation.task)
    if states[-1] == "enriching":
        assert mark.next_stage == "RUN-05"
    elif states[-1] == "failed":
        assert current.task.transition_reason == "deadline"
    else:
        assert current.task.state == "blocked" and current.operation.status == "running"


async def forged(tasks, ctx, op, lease, evidence, *, pending=False):
    """A bad service response cannot write an edge or change the lease."""
    from unittest.mock import patch

    async def supply(*args):
        return Advance(TaskState.VALIDATING, outputs=evidence, replan=True)

    view = await tasks.read(ctx, op.task)
    with (
        patch.object(tasks.actions, "disposition", supply),
        pytest.raises(StorageConflict, match="compensation does not match"),
    ):
        await tasks.workflow.advance(ctx, op.run, lease)
    assert await tasks.read(ctx, op.task) == view
    assert (view.pending_execution is not None) == pending


async def reject_continuation(w, ctx, tasks, op, lease, view, settled):
    """A reversal must block even when a faulty service tries to continue."""
    from unittest.mock import patch

    saved = await snapshot(w, ctx, view)
    for result in (Advance(outputs=(settled,)), Advance(TaskState.BLOCKED)):
        with (
            patch.object(tasks.actions, "disposition", return_value=result),
            pytest.raises(StorageConflict, match="A reversed action cannot be delivered"),
        ):
            await tasks.workflow.advance(ctx, op.run, lease)
        assert await snapshot(w, ctx, view) == saved
        assert await tasks.read(ctx, op.task) == view


async def reject_wrong_settlement(w, ctx, tasks, op, lease, view, root, child):
    """Isolate the writer from the broker's guarantees about the storage projection."""
    from unittest.mock import patch

    from eaief.ports.workflow_storage import DispatchStatus
    from tests.requirements.examples import revise

    saved = await snapshot(w, ctx, view)
    verified = revise(root, state="verified")
    # A verified parent also fails the state test. Keep a compensated parent
    # alongside it so the child id is the only reason for refusal in that case.
    for parent, target in ((verified, verified), (verified, child), (root, child)):
        evidence = (execution_ref(target), target.digest)
        status = DispatchStatus(parent, None, evidence)
        with patch("eaief.adapters.workflow.local.dispatch_status", return_value=status):
            await forged(tasks, ctx, op, lease, (evidence,))
        assert await snapshot(w, ctx, view) == saved
        assert await tasks.read(ctx, op.task) == view

    async with transaction(w.database.store, ctx, write=False) as unit:
        from eaief.adapters.workflow.records import read

        position = await read(unit, op.run)
        repository = type(await unit.repository(Receipt))
        original = repository.get

        async def different(repo, ref):
            row = await original(repo, ref)
            if isinstance(row, Receipt) and row.execution.id == child.id:
                assert row.comparison == "match"
                return revise(row, comparison="different")
            return row

        with (
            patch.object(repository, "get", different),
            pytest.raises(StorageConflict, match="Inconsistent compensation receipt"),
        ):
            await tasks.workflow._pending_disposition(unit, position)
        actual = await tasks.workflow._pending_disposition(unit, position)
        assert actual.settled == (execution_ref(root), root.digest)


async def second_round(w, ctx, tasks, op, s, sent, root, child):
    first = (await rows(w, RequestExecution))[0]
    before = await rows(w, Receipt)
    previous = await rows(w, ApprovalRequest)
    assert len(previous) == 2
    await tasks.resume(ctx, resume(w, op))
    current = await tasks.read(ctx, op.task)
    assert current.task.state == "awaiting_approval" and current.pending_execution is None
    assert len(sent) == 2 and not current.task.delivery
    (second,) = [cmd for cmd in await rows(w, RequestExecution) if cmd.id != first.id]
    assert second.intent.id != first.intent.id
    assert second.idempotency_key == second.intent.idempotency_key != first.idempotency_key
    (plan,) = await rows(w, Plan)
    assert plan.revision == 2 and plan.previous == first.intent.plan
    assert second.intent.plan == replace(first.intent.plan, revision=2)
    assert {v.target for v in await rows(w, Validation) if v.target.kind == "plan"} == {
        first.intent.plan,
        second.intent.plan,
    }
    assessed = await s.broker.assess(w.request(), second)
    for old in previous:
        with pytest.raises(StorageConflict, match="another action"):
            check_binding(assessed, old)
    (fresh,) = [q for q in await rows(w, ApprovalRequest) if q.binding.plan.revision == 2]
    check_binding(assessed, fresh)
    assert not await tasks.actions.wake(ctx, op.run, current.waiting)
    await approve(w, s)
    await tasks.resume(ctx, resume(w, op))
    final = await tasks.read(ctx, op.task)
    assert final.task.state == "completed" and final.task.outcome == "released"
    assert final.pending_execution is None and len(sent) == 3
    executions = await rows(w, Execution)
    assert root in executions and child in executions
    (last,) = [e for e in executions if e.id not in (root.id, child.id)]
    assert last.state == "verified" and last.plan == second.intent.plan
    assert last.approvals and not set(last.approvals).intersection(root.approvals)
    assert s.instrument.calls(last.id).count(("submit",)) == 1
    receipts = await rows(w, Receipt)
    assert all(receipt in receipts for receipt in before)
    path = action_stages(True)
    await completed_history(
        w.database.store,
        ctx,
        op.run,
        path[: path.index("RUN-17") + 1] + path[path.index("RUN-05") :],
    )


def reversal(case):
    async def exercise(w, ctx, tasks, op, command, s, sent):
        async def script(hand):
            if hand.phase == "submit":
                s.instrument.script[hand.idempotency_key, "submit"] = "different"

        if case == "zero":
            tasks.actions.config = replace(s.options, replans=0, approval_expiry="block")
        if case == "approval":
            await tasks.run(ctx, command)
            await approve(w, s)
            command = resume(w, op)
        s.instrument.before = script
        with pytest.raises(StorageConflict, match="requires reconciliation"):
            await tasks.run(ctx, command)
        s.instrument.before = None
        (original,) = await rows(w, Execution)
        assert original.state == "effect_mismatch"
        held = await tasks.read(ctx, op.task)
        assert held.pending_execution == execution_ref(original)
        assert held.task.state == "reconciling" and not held.task.outcome and not held.task.delivery
        w.database.clock.advance(timedelta(seconds=61))
        local = tasks.workflow
        if case == "kill":
            lease = await local.acquire(op.run, "forged")
            await forged(
                tasks, ctx, op, lease, ((execution_ref(original), original.digest),), pending=True
            )
        if case == "zero":
            await scheduling(w, ctx, tasks, op, held)
        if case == "deadline":
            w.database.clock.advance(timedelta(days=1))
            with pytest.raises(StorageConflict, match="Reconcile outstanding"):
                await tasks.resume(ctx, resume(w, op))
            assert await tasks.read(ctx, op.task) == held

        async def queued(child):
            # The parent now says compensating. Even a durable child with
            # a queue record cannot settle it before a verified readback.
            assert (await s.broker.read(ctx, execution_ref(original))).state == "compensating"
            view = await tasks.read(ctx, op.task)
            assert view.pending_execution == execution_ref(child)
            await held_restart(w, ctx, tasks, op, view)

        correction = await correct(w, s, original, queued=queued)
        assert correction.state == "verified", (correction.state, correction.reason)
        root = await s.broker.read(ctx, execution_ref(original))
        assert root.state == "compensated"
        (child,) = [e for e in await rows(w, Execution) if e.compensates is not None]
        assert child.state == "verified"
        settled = (execution_ref(root), root.digest)
        before = await tasks.read(ctx, op.task)
        assert before.task == held.task and before.pending_execution is None
        w.database.clock.advance(timedelta(seconds=61))
        lease = await local.acquire(op.run, "after-correction")
        if case == "kill":
            await reject_wrong_settlement(w, ctx, tasks, op, lease, before, root, child)
            await reject_continuation(w, ctx, tasks, op, lease, before, settled)
            for outputs in [
                (),
                (settled, settled),
                ((execution_ref(root), child.digest),),
                ((execution_ref(child), child.digest),),
            ]:
                await forged(tasks, ctx, op, lease, outputs)
            # Even with a valid settlement, a replan cannot also park the stage.
            from unittest.mock import patch

            async def invalid(*args):
                return Advance(
                    TaskState.VALIDATING, outputs=(settled,), replan=True, wait_seconds=1
                )

            saved = await snapshot(w, ctx, before)
            with (
                patch.object(tasks.actions, "disposition", invalid),
                pytest.raises(InvalidValue, match="configured earlier stage"),
            ):
                await local.advance(ctx, op.run, lease)
            assert await snapshot(w, ctx, before) == saved
            assert await tasks.read(ctx, op.task) == before
            lease = await kill(w, ctx, tasks, op, before, root, lease)
        await local.advance(ctx, op.run, lease)
        current = await tasks.read(ctx, op.task)
        states = {"zero": ["blocked"], "deadline": ["failed"]}.get(
            case, ["validating", "enriching"]
        )
        await check_commit(w, ctx, op, before, current, settled, states)
        if case == "zero":
            # Rebuild the blocked run from the store: the route ends at the settlement.
            route = action_stages(False)
            await suspended_history(
                w.database.store, ctx, current, route[: route.index("RUN-17") + 1], ()
            )
        assert len(sent) == len(await rows(w, Plan)) == len(await rows(w, RequestExecution)) == 1
        if case == "approval":
            await second_round(w, ctx, tasks, op, s, sent, root, child)
        assert s.instrument.calls(original.id).count(("submit",)) == 1

    return exercise


async def held_restart(w, ctx, tasks, op, view):
    local = tasks.workflow
    fresh = local.options.bind(local.access, local.stages)
    assert view.pending_execution is not None
    assert view.pending_execution in [execution_ref(e) for e in await rows(w, Execution)]
    before = await snapshot(w, ctx, view)
    plans = await rows(w, Plan)
    requests = await rows(w, RequestExecution)
    w.database.clock.advance(timedelta(seconds=61))
    lease = await fresh.acquire(op.run, "recover")
    with pytest.raises(StorageConflict, match="requires reconciliation"):
        await fresh.resume(ctx, op.run, lease)
    assert await tasks.read(ctx, op.task) == view
    assert before == await snapshot(w, ctx, view)
    assert plans == await rows(w, Plan) and requests == await rows(w, RequestExecution)
    (plan,) = plans
    assert len(requests) == plan.revision
    assert not view.task.outcome and not view.task.delivery


async def reversed_verified(w, ctx, tasks, op, view, original, s, sent):
    from unittest.mock import patch

    (child,) = [row for row in await rows(w, Execution) if row.compensates]
    assert original.state == child.state == "verified"
    assert child.compensates.id == original.id
    assert tasks.actions.config.replans >= 1
    settled = (execution_ref(child), child.digest)
    lease = await tasks.workflow.acquire(op.run, "after-correction")

    await reject_continuation(w, ctx, tasks, op, lease, view, settled)

    async def illegal(*args):
        return Advance(TaskState.VALIDATING, outputs=(settled,), replan=True)

    with (
        patch.object(tasks.actions, "disposition", illegal),
        pytest.raises(InvalidValue, match="configured earlier stage"),
    ):
        await tasks.workflow.advance(ctx, op.run, lease)
    assert await tasks.read(ctx, op.task) == view
    await tasks.workflow.advance(ctx, op.run, lease)
    current = await tasks.read(ctx, op.task)
    await check_commit(w, ctx, op, view, current, settled, ["blocked"])
    assert len(sent) == len(await rows(w, Plan)) == len(await rows(w, RequestExecution)) == 1
    assert s.instrument.calls(original.id).count(("submit",)) == 1


async def scheduling(w, ctx, tasks, op, held):
    from unittest.mock import patch

    from eaief.adapters.workflow.records import read
    from tests.workflow.examples import intake

    local = tasks.workflow
    async with transaction(w.database.store, ctx, write=False) as unit:
        pos = await read(unit, op.run)
        saved = await unit.idempotency("workflow.stage")
        original = saved.lookup

        async def corrupt(key):
            entry = await original(key)
            return type(entry)(key=entry.key, result=entry.result, fingerprint=held.task.digest)

        with patch.object(unit, "idempotency", return_value=saved):
            with (
                patch.object(saved, "lookup", return_value=None),
                pytest.raises(StorageConflict, match="Missing previous"),
            ):
                await local._pending_disposition(unit, pos)
            with (
                patch.object(saved, "lookup", corrupt),
                pytest.raises(StorageConflict, match="Inconsistent previous"),
            ):
                await local._pending_disposition(unit, pos)

    from eaief.model import CreateTask, OriginalPrompt, RequestEnvelope
    from eaief.services.requirements.store import reference
    from tests.requirements.examples import meta, spec

    # A low-level intake has no effective mode and must fail closed.
    other = await local.start(ctx, await intake(w, ctx), "sibling")
    prompt = OriginalPrompt(**meta(w, "prm"), text="Assess a new inspection request.")
    envelope = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        control_mode=ctx.control_mode,
        trace_id=ctx.trace_id,
    )
    create = CreateTask(
        **meta(w, "cmd"),
        prompt=reference(prompt),
        request=reference(envelope),
        idempotency_key="independent-inspection",
    )
    sibling = await tasks.create(ctx, create, prompt, envelope, spec(w, "Unregistered inspection"))
    assert sibling.status == "running"
    tick = await local.tick("recovery")
    assert [run for run, _ in tick.failed] == [op.run], tick
    assert other.run in tick.processed
    denied = await local.query(ctx, other.run)
    assert denied.task.revision > other.task.revision
    assert denied.status == "failed" and denied.problem_code == "policy-denied", denied.problem_code
    assert sibling.run in tick.processed
    independent = await tasks.read(ctx, sibling.task)
    assert independent.task.revision > sibling.task.revision
    assert independent.task.state == "scoped" and independent.operation.status == "running"
    assert independent.task.transition_reason is None and independent.operation.problem_code is None
    for _ in range(2):
        tick = await local.tick("recovery")
        assert op.run not in tick.processed and all(run != op.run for run, _ in tick.failed)
    assert await tasks.read(ctx, op.task) == held
