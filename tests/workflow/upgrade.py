"""Cancel on either side of a change to the embedded action pipeline."""

from dataclasses import replace
from datetime import timedelta

import pytest

from eaief import Engine
from eaief import model as m
from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.workflow_storage import workflow_data
from tests.acceptance.test_s4_actions import Crash
from tests.oracles.actions import external
from tests.requirements.examples import meta
from tests.workflow.action_checks import approve, revoke
from tests.workflow.examples import rows


async def reach(w, ctx, tasks, op, command, action, state):
    """Stop at an actual stage boundary or after the broker commit before RUN-16 publishes."""

    async def advance():
        lease = await tasks.workflow.acquire(op.run, "inspection")
        await tasks.workflow.advance(ctx, op.run, lease)

    await tasks.run(ctx, command)
    ballot = await tasks.read(ctx, op.task)
    assert ballot.task.state == "awaiting_approval"
    if state == "awaiting_approval":
        return
    vote = await approve(w, action)
    assert await tasks.actions.wake(ctx, op.run, ballot.waiting)
    await advance()
    assert (await tasks.read(ctx, op.task)).task.state == "executing"

    if state in ("executing", "cancel_requested"):
        request = action.broker.request

        async def interrupt(*args, **kwargs):
            assert (await request(*args, **kwargs)).state == "verified"
            raise Crash

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(action.broker, "request", interrupt)
            with pytest.raises(Crash):
                await advance()
        return

    async def lose_reply(hand):
        if hand.phase == "submit":
            action.instrument.script[hand.idempotency_key, "submit"] = "lost_reply"

    if state == "blocked":
        await revoke(w, action, vote)
    with pytest.MonkeyPatch.context() as patch:
        if state == "reconciling":
            patch.setattr(action.instrument, "before", lose_reply)
        await advance()
    if state == "blocked":
        await advance()


async def position(w, op):
    """Read the stored heads independently of the replacement's task view."""
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await workflow_data(unit)
        run = await (await unit.repository(m.WorkflowRun)).get(await data.head(op.run))
        task = await (await unit.repository(m.Task)).get(run.task)
        operation = await (await unit.repository(m.Operation)).get(run.operation)
        assert run.task == operation.task and op.run == task.run == operation.run
        assert task.id == op.task.id and operation.id == op.id
        assert (await (await unit.repository(m.Task)).history(task.id))[-1] == task
        assert (await (await unit.repository(m.Operation)).history(operation.id))[-1] == operation
        assert task.delivery is task.outcome is operation.result is None
        assert await (await delivery_data(unit)).head(op.task) is None
        return run, task, operation


def after_upgrade(state, actions):
    async def exercise(w, ctx, original, op, command, action, sent):
        await reach(w, ctx, original, op, command, action, state)
        config = original.config
        if actions:
            options = {**config.options, "tick_seconds": config.options["tick_seconds"] + 1}
            config = replace(config, options=options)
        else:
            config = replace(config, actions=None)
        tasks = Engine(config).tasks
        assert tasks.workflow.pipeline != original.workflow.pipeline

        def cancel(key):
            return m.CancelTask(
                **meta(w, "cmd"), task=op.task, idempotency_key=key, reason="End the inspection"
            )

        first = cancel("first")
        if state == "cancel_requested":
            accepted = await original.cancel(ctx, first)
        run, task, operation = await position(w, op)
        assert run.pipeline_digest == original.workflow.pipeline
        assert task.state == state and operation.status == "running"
        view = await tasks.read(ctx, op.task)
        assert (view.task, view.operation) == (task, operation)
        executions = await rows(w, m.Execution)
        receipts = await rows(w, m.Receipt)
        checkpoints = await rows(w, m.StageCheckpoint)
        ledger = external(action.instrument.path)
        calls, effects = ledger
        control = state in ("blocked", "awaiting_approval")
        if control:
            assert not executions and not receipts and not calls and not effects
        else:
            (execution,) = executions
            assert execution.state == ("unknown_effect" if state == "reconciling" else "verified")
            assert len(receipts) == int(state != "reconciling")
            assert [call[1] for call in calls if call[0] == "submit"] == [execution.id]
            assert [effect[0] for effect in effects] == [execution.id]
            if state == "reconciling" and actions:
                assert view.pending_execution.id == execution.id

        if control:
            answer = await tasks.cancel(ctx, first)
            head, stopped, closed = await position(w, op)
            assert head.revision == run.revision + 1 and head.pipeline_digest == run.pipeline_digest
            assert head.timer is head.waiting is None
            assert closed == answer and stopped.state == closed.status == "cancelled"
            timers = await rows(w, m.WorkflowTimer)
            assert next(t for t in timers if t.id == run.timer.id).state == "cancelled"
        else:
            if state == "executing":
                accepted = await tasks.cancel(ctx, first)
            if state in ("executing", "cancel_requested"):
                run, task, operation = await position(w, op)
                assert task.state == "cancel_requested" and operation == accepted
                assert operation.status == "running" and operation.problem_code == "cancelled"
                assert await tasks.cancel(ctx, first) == accepted
                message = "Reconcile outstanding execution before ending a task."
            else:
                message = "Incompatible pipeline."
            before = (run, task, operation)
            try:
                answer = await tasks.cancel(ctx, cancel("fresh"))
            except StorageConflict as error:
                assert str(error) == message
            else:
                _, ended, result = await position(w, op)
                pytest.fail(
                    f"Unexpected cancel {answer.status}, stored {ended.state}/{result.status}"
                )
            assert await position(w, op) == before
            with pytest.raises(StorageConflict) as refused:
                await tasks.workflow.cancel(w.request(ctx), op.run, first.reason)
            assert str(refused.value) == message
            assert await position(w, op) == before

        expected = await position(w, op)
        for elapsed in (0, 30):
            w.database.clock.advance(timedelta(days=elapsed))
            tick = await tasks.recover()
            assert tick.processed == ()
            assert tick.failed == (() if control else ((op.run, "storage-conflict"),))
            assert await position(w, op) == expected
        assert await rows(w, m.Execution) == executions
        assert await rows(w, m.Receipt) == receipts
        assert await rows(w, m.StageCheckpoint) == checkpoints
        assert external(action.instrument.path) == ledger
        assert len(sent) == 1
        with pytest.raises(MissingRecord):
            await tasks.delivered(ctx, op.task)
        assert await w.chain() > 0

    return exercise
