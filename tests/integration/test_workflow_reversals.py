"""Task outcomes after a compensated action and a fresh plan."""

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A5", "WP13-A8")
@pytest.mark.case("new-action-after-compensation")
async def test_reversal_requires_a_new_ballot(world, tmp_path):
    from tests.workflow.reversal import reversal

    await embedded_analysis(world, "action-approved", tmp_path, exercise=reversal("approval"))


@pytest.mark.ac("WP13-A8")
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
        from tests.oracles.workflow_history import action_stages, suspended_history

        # One expired ballot spends the replan; the second round settles and blocks.
        route = action_stages(True)
        replan = route[route.index("RUN-05") : route.index("RUN-17") + 1]
        await suspended_history(
            w.database.store,
            ctx,
            blocked,
            route[: route.index("RUN-16")] + replan,
            [("approval", "expired"), ("approval", "answered")],
        )
        assert list(await rows(w, Plan)) == [plan]
        assert await rows(w, RequestExecution) == requests
        assert len(sent) == 2 and s.instrument.calls(root.id).count(("submit",)) == 1

    await embedded_analysis(world, "action-expiry", tmp_path, exercise=at_bound)


@pytest.mark.ac("WP13-A4", "WP13-A8")
@pytest.mark.case("compensation-bound")
@pytest.mark.parametrize("case", ["zero", "deadline"])
async def test_settled_mismatch_at_limit(world, tmp_path, case):
    from tests.workflow.embedded import embedded_analysis
    from tests.workflow.reversal import reversal

    await embedded_analysis(world, "action-different", tmp_path, exercise=reversal(case))


@pytest.mark.ac("WP13-A8")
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


@pytest.mark.ac("WP13-A8")
@pytest.mark.case("stale-dispatch-evidence")
@pytest.mark.parametrize("stale", [False, True], ids=["current", "previous"])
async def test_replanned_dispatch_belongs_to_the_current_action(world, tmp_path, stale):
    """An old, genuinely settled action cannot release a fresh action's hold."""
    from datetime import timedelta
    from unittest.mock import patch

    from eaief.adapters.workflow.records import Changes
    from eaief.kernel.canonical import digest
    from eaief.kernel.errors import StorageConflict
    from eaief.model import Execution, RequestExecution, StageCheckpoint, Task
    from eaief.ports import transaction
    from eaief.services.execution.journal import execution_ref
    from tests.requirements.examples import revise
    from tests.workflow.action_checks import approve, resume
    from tests.workflow.examples import rows
    from tests.workflow.outcomes import correct

    async def exercise(w, ctx, tasks, op, command, s, sent):
        async def mismatch(hand):
            if hand.phase == "submit":
                s.instrument.script[hand.idempotency_key, "submit"] = "different"

        await tasks.run(ctx, command)
        await approve(w, s)
        s.instrument.before = mismatch
        with pytest.raises(StorageConflict, match="requires reconciliation"):
            await tasks.resume(ctx, resume(w, op))
        s.instrument.before = None
        (first,) = await rows(w, Execution)
        assert first.state == "effect_mismatch"
        (old,) = [m for m in await rows(w, StageCheckpoint) if m.stage == "RUN-16"]
        assert old.outputs[1] == (execution_ref(first), first.digest)
        w.database.clock.advance(timedelta(seconds=61))
        correction = await correct(w, s, first)
        assert correction.state == "verified"
        root = await s.broker.read(ctx, execution_ref(first))
        assert root.state == "compensated"
        w.database.clock.advance(timedelta(seconds=61))
        lease = await tasks.workflow.acquire(op.run, "correction")
        await tasks.workflow.advance(ctx, op.run, lease)
        await tasks.resume(ctx, resume(w, op))
        assert (await tasks.read(ctx, op.task)).task.state == "awaiting_approval"
        await approve(w, s)
        save = Changes.save
        issued = []

        async def save_dispatch(change, row):
            if isinstance(row, StageCheckpoint) and row.stage == "RUN-16":
                assert row.iteration > old.iteration and row.run == old.run
                issued.append(row)
                if stale:
                    anchor = row.model_dump(mode="json")["outputs"][0]
                    stale_pair = old.model_dump(mode="json")["outputs"][1]
                    row = revise(row, outputs=[anchor, stale_pair])
            return await save(change, row)

        from eaief.adapters.workflow.records import read
        from eaief.model import WorkflowRun
        from eaief.ports.workflow_storage import proposed_action

        async def snapshot():
            async with transaction(w.database.store, ctx, write=False) as unit:
                return (
                    await (await unit.repository(Task)).history(op.task.id),
                    await (await unit.repository(WorkflowRun)).history(op.run.id),
                    await read(unit, op.run),
                    sorted(
                        (
                            m
                            for m in await (await unit.repository(StageCheckpoint)).list()
                            if m.run == op.run
                        ),
                        key=lambda m: m.sequence,
                    ),
                )

        before = []
        advance = tasks.workflow.advance

        async def observe(*args):
            result = await advance(*args)
            if issued:
                before.append(await snapshot())
            return result

        s.instrument.before = mismatch
        conflict = None
        with (
            patch.object(Changes, "save", save_dispatch),
            patch.object(tasks.workflow, "advance", observe),
            patch.object(s.broker, "disposition", wraps=s.broker.disposition) as broker,
        ):
            try:
                await tasks.resume(ctx, resume(w, op))
            except StorageConflict as error:
                conflict = str(error)
        s.instrument.before = None
        (saved,) = before
        assert saved == await snapshot()
        assert saved[2].run.attempt == issued[0].attempt
        (current,) = [e for e in await rows(w, Execution) if not e.compensates and e.id != first.id]
        assert current.state == "effect_mismatch" and current.plan.revision == 2
        assert first.plan.revision == 1 and first.plan.id == current.plan.id
        assert current.idempotency_key != first.idempotency_key
        assert len(await rows(w, RequestExecution)) == 2
        (actual,) = issued
        assert actual.outputs[1] == (execution_ref(current), current.digest)
        marks = [m for m in await rows(w, StageCheckpoint) if m.run == op.run]
        (stored,) = [m for m in marks if m.id == actual.id]
        assert stored.outputs[0] == actual.outputs[0]
        assert stored.outputs[1] == (old if stale else actual).outputs[1]
        async with transaction(w.database.store, ctx, write=False) as unit:
            entry = await (await unit.idempotency("workflow.stage")).lookup(
                digest([op.run.id, stored.stage, stored.iteration])
            )
            assert entry.result.id == stored.id and entry.fingerprint == stored.digest
            history = await (await unit.repository(Task)).history(op.task.id)
        (dispatched,) = [t for t in history if t.revision == stored.outputs[0][0].revision]
        assert dispatched.state == "reconciling" and dispatched.digest == stored.outputs[0][1]
        next_steps = [(m.stage, m.outcome) for m in marks if m.sequence > stored.sequence]
        after = history[-1]
        observed = (conflict, after.state, after.revision - dispatched.revision, next_steps)
        assert after.delivery is None and after.outcome is None
        assert s.instrument.calls(current.id).count(("submit",)) == 1
        assert (after == dispatched, bool(next_steps), conflict is None) == (True, False, False), (
            observed
        )
        if stale:
            message = "Dispatch does not match the proposed action"
            assert message in conflict
            broker.assert_not_awaited()
            with pytest.raises(StorageConflict, match=message):
                await tasks.read(ctx, op.task)
            assert await snapshot() == saved
            with pytest.raises(StorageConflict, match=message):
                await tasks.workflow.cancel(ctx, op.run, "Stop this task")
            assert await snapshot() == saved
            w.database.clock.advance(timedelta(days=1))
            lease = await tasks.workflow.acquire(op.run, "expired")
            with pytest.raises(StorageConflict, match=message):
                await tasks.workflow.advance(ctx, op.run, lease)
            assert await snapshot() == saved
            assert s.instrument.calls(current.id).count(("submit",)) == 1
        else:
            broker.assert_awaited_once_with(broker.await_args.args[0], execution_ref(current))
            (proposal,) = [
                m for m in marks if m.stage == "RUN-14" and m.iteration == stored.iteration
            ]
            with (
                patch(
                    "eaief.services.task_runtime.proposed_action", wraps=proposed_action
                ) as service,
                patch(
                    "eaief.adapters.workflow.local.proposed_action", wraps=proposed_action
                ) as driver,
            ):
                view = await tasks.read(ctx, op.task)
                assert view.pending_execution == execution_ref(current)
                async with transaction(w.database.store, ctx, write=False) as unit:
                    status = await tasks.workflow._pending_disposition(
                        unit, await read(unit, op.run)
                    )
                assert status.pending == view.pending_execution
                assert service.await_count == driver.await_count == 1
                assert service.await_args.args[1].id == driver.await_args.args[1].id == proposal.id

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)
