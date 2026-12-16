"""Task outcomes after a compensated action and a fresh plan."""

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


@pytest.mark.case("new-action-after-compensation")
async def test_reversal_requires_a_new_ballot(world, tmp_path):
    from tests.workflow.reversal import reversal

    await embedded_analysis(world, "action-approved", tmp_path, exercise=reversal("approval"))


@pytest.mark.case("no-replan-after-compensation-at-bound")
async def test_compensation_after_last_replan(world, tmp_path):
    from datetime import timedelta

    from eaief.kernel.errors import StorageConflict
    from eaief.model import Execution, Plan, RequestExecution
    from eaief.services.execution.journal import execution_ref
    from tests.workflow.action_checks import approve, resume
    from tests.workflow.examples import rows
    from tests.workflow.outcomes import correct
    from tests.workflow.reversal import check_commit, held_restart

    async def at_bound(w, ctx, tasks, op, command, s, sent):
        # The unanswered first ballot spends the one available replan.
        assert tasks.actions.config.replans == 1
        await tasks.run(ctx, command)
        w.database.clock.advance(timedelta(seconds=121))
        await tasks.resume(ctx, resume(w, op))
        second = await tasks.read(ctx, op.task)
        assert second.task.state == "awaiting_approval"
        (plan,) = await rows(w, Plan)
        assert plan.revision == 2 and plan.previous.revision == 1
        requests = await rows(w, RequestExecution)
        assert len(requests) == 2 and not await rows(w, Execution)
        await approve(w, s)

        async def mismatch(hand):
            if hand.phase == "submit":
                s.instrument.script[hand.idempotency_key, "submit"] = "different"

        s.instrument.before = mismatch
        with pytest.raises(StorageConflict, match="requires reconciliation"):
            await tasks.resume(ctx, resume(w, op))
        s.instrument.before = None
        (original,) = await rows(w, Execution)
        assert original.plan.revision == 2 and original.state == "effect_mismatch"
        held = await tasks.read(ctx, op.task)
        assert held.pending_execution == execution_ref(original)
        await held_restart(w, ctx, tasks, op, held)
        correction = await correct(w, s, original)
        assert correction.state == "verified"
        root = await s.broker.read(ctx, execution_ref(original))
        assert root.state == "compensated"
        w.database.clock.advance(timedelta(seconds=61))
        await tasks.resume(ctx, resume(w, op))
        blocked = await tasks.read(ctx, op.task)
        await check_commit(
            w, ctx, op, held, blocked, (execution_ref(root), root.digest), ["blocked"]
        )
        assert list(await rows(w, Plan)) == [plan]
        assert await rows(w, RequestExecution) == requests
        assert len(sent) == 2 and s.instrument.calls(root.id).count(("submit",)) == 1

    await embedded_analysis(world, "action-expiry", tmp_path, exercise=at_bound)


@pytest.mark.case("compensation-bound")
@pytest.mark.parametrize("case", ["zero", "deadline"])
async def test_settled_mismatch_at_limit(world, tmp_path, case):
    from tests.workflow.embedded import embedded_analysis
    from tests.workflow.reversal import reversal

    await embedded_analysis(world, "action-different", tmp_path, exercise=reversal(case))


@pytest.mark.case("missing-dispatch-outputs")
async def test_missing_dispatch_outputs_remain_a_conflict(world, tmp_path, caplog):
    from unittest.mock import patch

    from eaief.adapters.workflow.records import Changes
    from eaief.kernel.canonical import digest
    from eaief.kernel.errors import StorageConflict
    from eaief.model import Execution, StageCheckpoint, Task
    from eaief.ports import transaction
    from tests.requirements.examples import revise
    from tests.workflow.examples import rows

    async def exercise(w, ctx, tasks, op, command, action, sent):
        save = Changes.save

        async def omit_outputs(change, row):
            if isinstance(row, StageCheckpoint) and row.stage == "RUN-16":
                assert len(row.outputs) == 2
                row = revise(row, outputs=())
            return await save(change, row)

        async def mismatch(hand):
            if hand.phase == "submit":
                action.instrument.script[hand.idempotency_key, "submit"] = "different"

        # Only the producer is faulty. Persist the checkpoint and its matching index.
        action.instrument.before = mismatch
        with (
            patch.object(Changes, "save", omit_outputs),
            pytest.raises(StorageConflict, match="Inconsistent dispatch"),
        ):
            await tasks.run(ctx, command)
        action.instrument.before = None
        assert not any(record.getMessage().startswith("Stage failed.") for record in caplog.records)

        marks = await rows(w, StageCheckpoint)
        (step,) = [m for m in marks if m.run == op.run and m.stage == "RUN-16"]
        assert step.outputs == ()
        async with transaction(w.database.store, ctx, write=False) as unit:
            entry = await (await unit.idempotency("workflow.stage")).lookup(
                digest([op.run.id, step.stage, step.iteration])
            )
            assert entry.result.id == step.id and entry.fingerprint == step.digest
        (task,) = [t for t in await rows(w, Task) if t.id == op.task.id]
        assert task.state == "reconciling" and task.delivery is None and task.outcome is None
        from eaief.model import WorkflowRun

        async def histories():
            async with transaction(w.database.store, ctx, write=False) as unit:
                return (
                    await (await unit.repository(Task)).history(task.id),
                    await (await unit.repository(WorkflowRun)).history(op.run.id),
                )

        history = await histories()
        assert history[1][-1].attempt == step.attempt
        before = await tasks.workflow.query(ctx, op.run)
        assert before.status == "running"
        with pytest.raises(StorageConflict, match="Inconsistent dispatch"):
            await tasks.read(ctx, op.task)
        with pytest.raises(StorageConflict, match="Inconsistent previous"):
            await tasks.workflow.cancel(ctx, op.run, "Stop the inspection")
        assert await tasks.workflow.query(ctx, op.run) == before
        assert await histories() == history
        assert [t for t in await rows(w, Task) if t.id == op.task.id] == [task]
        assert await rows(w, StageCheckpoint) == marks
        (original,) = await rows(w, Execution)
        assert original.state == "effect_mismatch"
        assert action.instrument.calls(original.id).count(("submit",)) == 1

    await embedded_analysis(world, "action-different", tmp_path, exercise=exercise)
