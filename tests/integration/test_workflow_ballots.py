"""Ballot outcomes at the task boundary."""

import pytest

from tests.workflow.embedded import embedded_analysis

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


@pytest.mark.case("approval-steps")
@pytest.mark.parametrize(
    "case",
    [
        "action-no votes",
        "action-one of three",
        "action-self approval",
        "action-expired ballot",
        "action-veto",
    ],
)
async def test_action_at_the_task_boundary(world, tmp_path, case):
    await embedded_analysis(world, case, tmp_path)


@pytest.mark.case("ballot-guards")
async def test_action_ballot_belongs_to_current_request(world, tmp_path):
    from tests.workflow.planning_checks import ballot

    await embedded_analysis(world, "action-approved", tmp_path, exercise=ballot)


@pytest.mark.case("S4")
@pytest.mark.parametrize(
    "change",
    [
        "expired authority",
        "successor",
        "policy",
        "deny",
        "egress",
        "budget",
        "descriptor",
        "revoke",
    ],
)
async def test_approval_no_longer_suffices_at_broker_entry(world, tmp_path, change):
    from tests.workflow.submission import submission

    await embedded_analysis(world, "action-" + change, tmp_path, exercise=submission)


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
