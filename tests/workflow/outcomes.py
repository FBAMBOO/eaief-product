"""Reconcile the original execution in the S4 instrument, including lost replies."""

from datetime import timedelta

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.model import Execution, RequestCompensation, RequestExecution, StageCheckpoint
from eaief.services.execution.journal import Point, execution_ref
from tests.acceptance.test_s4_actions import KEY, Crash
from tests.integration.test_execution_recovery import reconcile, restart
from tests.oracles.actions import assess
from tests.storage.examples import changed
from tests.workflow.action_checks import approve, resume, revoke
from tests.workflow.examples import rows


async def correct(w, s, execution):
    (request,) = await rows(w, RequestExecution)
    intent = request.intent
    assert intent.action_digest is None
    compensation = changed(intent, id=s.case.ex.ids.new("act"), idempotency_key="restore")
    if s.script["compensation"] == "uncertain":
        s.instrument.script["restore", "compensate"] = "lost_reply"
    command = s.case.command(
        RequestCompensation,
        execution=execution_ref(execution),
        compensation=compensation,
        reason="Restore the earlier value",
    )
    await s.broker.compensation(w.request(), command)


async def outcome(w, ctx, tasks, op, command, s, sent):
    expected = KEY[s.key]
    fault = s.script["fault"]
    phase = "readback" if fault in ("unavailable", "stale") else "submit"

    async def script(hand):
        if hand.phase == phase:
            s.instrument.script[hand.idempotency_key, phase] = fault

    s.instrument.before = script

    if s.script["approval"]:
        await tasks.run(ctx, command)
        assert (await tasks.read(ctx, op.task)).task.state == "awaiting_approval"
        vote = await approve(w, s)
        command = resume(w, op)

    if s.script["compensation"]:
        submit = s.broker.submit

        async def correction(*args):
            # The same broker also submits the compensating child.
            s.broker.submit = submit
            execution = await submit(*args)
            assert execution.state == "verified"
            await correct(w, s, execution)
            return execution

        s.broker.submit = correction

    if s.key == "crash":

        def interrupt(point):
            if point == Point.SUBMIT_OBSERVED:
                raise Crash

        s.broker.after_commit = interrupt
        with pytest.raises(Crash):
            await tasks.run(ctx, command)
        s.broker.after_commit = None
        assert (await tasks.read(ctx, op.task)).task.state == "executing"
    elif fault == "delayed":
        # The instrument advances time by 31 seconds, crossing both the
        # broker and stage limits. The dispatch checkpoint must roll back.
        with pytest.raises(
            StorageConflict, match="Reconcile outstanding execution before ending a task"
        ):
            await tasks.run(ctx, command)
        assert (await tasks.read(ctx, op.task)).task.state == "executing"
        assert not any(m.stage == "RUN-16" for m in await rows(w, StageCheckpoint))
    elif s.key in ("late revoke", "two of three"):
        await tasks.run(ctx, command)
        if s.key == "late revoke":
            await revoke(w, s, vote)
    else:
        with pytest.raises(StorageConflict, match="requires reconciliation"):
            await tasks.run(ctx, command)

    (original,) = [row for row in await rows(w, Execution) if row.compensates is None]
    if s.key == "crash" or fault in (
        "no_answer",
        "reset_before",
        "reset_after",
        "server_error",
        "lost_reply",
        "delayed",
    ):
        if s.key != "crash":
            assert original.state == "unknown_effect"
            if fault != "delayed":
                assert (await tasks.read(ctx, op.task)).task.state == "reconciling"
        assert len(sent) == 1
        w.database.clock.advance(timedelta(seconds=61))
        original = await restart(s).reconcile(w.request(), reconcile(s, original))
        if expected["disposition"] == "verified":
            await tasks.resume(ctx, resume(w, op))
        else:
            with pytest.raises(StorageConflict, match="requires reconciliation"):
                await tasks.resume(ctx, resume(w, op))

    assert original.state == expected["state"]
    assert (
        await s.broker.disposition(w.request(), execution_ref(original)) == expected["disposition"]
    )
    view = await tasks.read(ctx, op.task)
    if expected["disposition"] == "verified":
        assert view.task.state == "completed" and view.task.outcome == "released"
        assert len(sent) == 2
    else:
        expected_state = "validating" if expected["state"] == "verified" else "reconciling"
        assert view.task.state == expected_state
        assert not view.task.outcome and not view.task.delivery and len(sent) == 1
    assert s.instrument.calls(original.id).count(("submit",)) == 1
    await assess(w.database.store, w.ctx, s.instrument.path, expected, original.id)
