"""Synthetic governed actions. The planner is never permitted to decide its own risk."""

from dataclasses import replace
from datetime import timedelta

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.context import ControlMode
from eaief.kernel.errors import InvalidValue
from eaief.model import (
    ApprovalRequest,
    DecideApproval,
    Execution,
    HumanStep,
    JsonObject,
    Plan,
    ResumeTask,
    StageCheckpoint,
    WorkflowTimer,
)
from eaief.ports import transaction
from eaief.services.policy.risk import RISK
from eaief.services.requirements.store import reference
from eaief.services.task_actions import ActionSettings, Proposal
from tests.acceptance.test_s4_actions import CASES, KEY
from tests.oracles.actions import assess, external
from tests.oracles.workflow_history import action_stages, completed_history
from tests.requirements.examples import meta
from tests.simulators.actions.scenario import scenario
from tests.workflow.examples import rows

REFUSALS = ("no votes", "one of three", "self approval", "expired ballot", "veto")


async def prepare(t, w, tmp_path, case):
    name = "approved" if case in {"action-risk", "action-expiry"} else case.removeprefix("action-")
    item = next(row for row in CASES if row["id"] == name)
    s = await scenario(
        w,
        tmp_path / "instrument",
        action=item,
        approval=item["approval"],
        idempotent=item["idempotent"],
        effect="irreversible_write" if item["irreversible"] else "reversible_write",
        prepare_only=True,
    )
    planner = w.target("adapter", "adp")
    original = t.ctx.destinations[t.adapter]
    t.ctx.destinations[planner] = replace(
        original, output_schema=JsonObject(Proposal.model_json_schema())
    )
    await w.install(
        *s.rules, destinations={original.resource.id: "restricted", s.destination.id: "internal"}
    )
    s.options = ActionSettings(
        s.broker,
        planner,
        s.case.profile,
        "internal",
        "single",
        dict.fromkeys(RISK, ControlMode.EAIEF_CONTROLLED),
        "block",
        "replan",
        1,
    )
    s.proposal = Proposal(
        step=s.case.plan.steps[0],
        target=s.intent.target,
        parameters=s.intent.parameters,
        expected_effect=s.intent.expected_effect,
    ).model_dump_json()
    if case == "action-risk":

        async def agent(ctx, task, package):
            assert ctx.control_mode == ControlMode.HYBRID
            return Proposal.model_validate_json(s.proposal)

        s.options = replace(s.options, agent=agent)
    if name in REFUSALS:
        s.options = replace(s.options, approval_expiry="block")
    s.script = item
    s.key = item["id"]
    return s


async def check(w, ctx, engine, op, action, case, sent):
    async def state():
        return await engine.tasks.read(ctx, op.task)

    from tests.oracles.workflow_history import suspended_history

    view = await state()
    path = action_stages(True)
    voted = path[: path.index("RUN-16")]
    if case == "action-risk":
        assert ctx.control_mode == ControlMode.HYBRID
        assert view.task.state == "blocked" and not sent
        assert not await rows(w, Execution) and not await rows(w, HumanStep)
        latest, initial = view.modes
        assert latest.previous is not None and latest.previous.id == initial.id
        assert (
            latest.stage == "RUN-15"
            and latest.reason == "below_minimum"
            and latest.effective is None
        )
        assert latest.minimum == ControlMode.EAIEF_CONTROLLED
        await suspended_history(w.database.store, ctx, view, voted[:-1], [])
        return
    assert ctx.control_mode == ControlMode.EAIEF_CONTROLLED
    if case != "action-unconditional":
        assert view.task.state == "awaiting_approval", (
            view.task.state,
            view.operation.problem_code,
            len(sent),
        )
        assert not await rows(w, Execution)
        assert len(sent) == 1
        (step,) = await rows(w, HumanStep)
        assert (step.kind, step.state, step.on_expiry) == (
            "approval",
            "open",
            "block" if action.key in REFUSALS else "replan",
        )
        assert view.modes[0].stage == "RUN-15" and view.modes[0].previous is not None
        (request,) = await rows(w, ApprovalRequest)
        assert request.digest == step.asked_digest
        resume = ResumeTask(
            **meta(w, "cmd"), task=op.task, reason="Read the vote.", idempotency_key="continue"
        )
        expired = action.key == "expired ballot"
        if expired or case == "action-expiry":
            w.database.clock.advance(timedelta(seconds=121))
        if case != "action-expiry":
            for who in action.script["votes"]:
                decision = "rejected" if who == "reject" else "approved"
                person = {
                    "requester": w.ctx,
                    "Lee": action.people[0],
                    "Robin": action.people[1],
                    "Sam": action.people[2],
                    "reject": action.people[1],
                }[who]
                command = action.case.command(
                    DecideApproval,
                    request=step.target,
                    binding_digest=digest(request.binding.model_dump(mode="json")),
                    decision=decision,
                    reason="Checked the reading.",
                )
                if who == "requester" or expired:
                    with pytest.raises(InvalidValue, match="expired" if expired else "eligible"):
                        await action.broker.approvals.decide(w.request(person), command)
                else:
                    await action.broker.approvals.decide(w.request(person), command)
        if action.key in ("no votes", "one of three", "self approval"):
            assert await engine.tasks.resume(ctx, resume) == view.operation
            assert (await state()).task == view.task
            assert not await rows(w, Execution)
            assert external(action.instrument.path) == ([], [])
            w.database.clock.advance(timedelta(seconds=121))
        await engine.tasks.resume(ctx, resume)
        view = await state()
        if action.key in REFUSALS:
            veto = action.key == "veto"
            assert view.task.state == "blocked", (view.task.state, view.operation.problem_code)
            # The human wait closed. A blocked task still owns its deadline timer.
            (deadline,) = [t for t in await rows(w, WorkflowTimer) if t.state == "pending"]
            assert deadline.kind == "deadline" and deadline.run == op.run
            assert view.waiting == deadline.target and view.waiting.id != step.id
            (mark,) = [m for m in await rows(w, StageCheckpoint) if reference(m) == deadline.target]
            assert mark.stage == "RUN-15" and mark.run == op.run
            assert not await rows(w, Execution) and len(sent) == 1
            assert external(action.instrument.path) == ([], [])
            (closed,) = await rows(w, HumanStep)
            assert closed.id == step.id and closed.state == ("answered" if veto else "expired")
            (ballot,) = await rows(w, ApprovalRequest)
            assert ballot.id == step.target.id and ballot.state == (
                "rejected" if veto else "expired"
            )
            await suspended_history(
                w.database.store, ctx, view, voted, [("approval", closed.state)]
            )
            return
        if case == "action-expiry":
            assert not await rows(w, Execution)
            assert view.task.state == "awaiting_approval", (
                view.task.state,
                view.operation.problem_code,
                len(sent),
            )
            assert len(sent) == 2
            steps = await rows(w, HumanStep)
            assert {s.state for s in steps} == {"open", "expired"}
            assert len({s.target.id for s in steps}) == 2
            first, second = sorted(
                await rows(w, ApprovalRequest), key=lambda ballot: ballot.binding.plan.revision
            )
            assert first.id == request.id and second.id != first.id
            assert {s.target.id for s in steps} == {first.id, second.id}
            earlier, later = first.binding.plan, second.binding.plan
            assert earlier.revision == 1 and later == replace(earlier, revision=2)
            async with transaction(w.database.store, ctx, write=False) as unit:
                plans = await unit.repository(Plan)
                assert (await plans.get(earlier)).previous is None
                revised = await plans.get(later)
                assert revised.previous == earlier and revised.task.id == op.task.id
            assert first.binding.intent_digest != second.binding.intent_digest
            w.database.clock.advance(timedelta(seconds=121))
            await engine.tasks.resume(
                ctx,
                ResumeTask(
                    **meta(w, "cmd"),
                    task=op.task,
                    reason="Expired again.",
                    idempotency_key="second-expiry",
                ),
            )
            assert (await state()).task.state == "blocked"
            assert len(sent) == 2 and not await rows(w, Execution)
            assert [x.state for x in await rows(w, HumanStep)] == ["expired", "expired"]
            await suspended_history(
                w.database.store,
                ctx,
                await state(),
                voted + voted[4:],
                [("approval", "expired")] * 2,
            )
            return
    assert view.task.state == "completed", (view.task.state, view.operation.problem_code, len(sent))
    assert view.task.outcome == "released" and len(sent) == 2
    path = action_stages(approval=case == "action-approved")
    saved, task, modes, _ = await completed_history(w.database.store, ctx, op.run, path)
    assert (saved, task, modes) == (view.operation, view.task, view.modes)
    executions = await rows(w, Execution)
    assert len({x.id for x in executions}) == 1
    end = max(executions, key=lambda x: x.revision)
    assert end.state == "verified"

    counts = await assess(w.database.store, w.ctx, action.instrument.path, KEY[action.key], end.id)
    assert counts["effect_keys"] == 1 and counts["verified"] == 1
    assert action.instrument.effect_count(end.id) == 1
    assert len([row for row in action.instrument.calls(end.id) if row[0] == "submit"]) == 1
