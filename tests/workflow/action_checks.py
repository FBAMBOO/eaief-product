"""Exercise the real task coordinator on either side of queue publication."""

from dataclasses import replace
from datetime import timedelta

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import MissingRecord, OperationTimeout, PolicyDenied, StorageConflict
from eaief.model import (
    ApprovalRequest,
    DecideApproval,
    Execution,
    HumanStep,
    JsonObject,
    ModelObservation,
    Plan,
    RequestExecution,
    ResumeTask,
    RevokeApproval,
    StageCheckpoint,
    Validation,
)
from tests.oracles.actions import external
from tests.oracles.workflow import stopped_action
from tests.requirements.examples import meta
from tests.workflow.examples import rows


def resume(w, op):
    return ResumeTask(
        **meta(w, "cmd"), task=op.task, reason="Check the ballot.", idempotency_key="resume"
    )


async def approve(w, s):
    (step,) = [step for step in await rows(w, HumanStep) if step.state == "open"]
    (request,) = [
        request for request in await rows(w, ApprovalRequest) if request.id == step.target.id
    ]
    votes = []
    for name in s.script["votes"]:
        person = s.people[("Lee", "Robin", "Sam").index(name)]
        cmd = s.case.command(
            DecideApproval,
            request=step.target,
            binding_digest=digest(request.binding.model_dump(mode="json")),
            decision="approved",
            reason="Inspect the requested reading.",
        )
        votes.append(await s.broker.approvals.decide(w.request(person), cmd))
    return votes[0]


async def revoke(w, s, vote):
    await s.broker.approvals.revoke(
        w.request(), s.case.command(RevokeApproval, approval=vote, reason="Withdraw authority")
    )


def publication(boundary):
    async def exercise(w, ctx, tasks, op, command, s, sent):
        if boundary == "malformed":
            marker = "Private draft text"
            s.proposal = '{"step":"' + marker + '"}'
            planner = s.options.planner
            dest = tasks.context.destinations[planner]
            tasks.context.destinations[planner] = replace(
                dest, output_schema=JsonObject({"type": "object"})
            )
            seen = []
            propose = tasks.actions.propose

            async def record(item, text, key, *package):
                seen.append(text)
                return await propose(item, text, key, *package)

            tasks.actions.propose = record
            # Ingestion validates source records and profiles before RUN-14.
            initial = await rows(w, Validation)
            assert all(row.target.kind != "plan" for row in initial)
            finished = await tasks.run(ctx, command)
            assert len(seen) == 1 and marker in seen[0]
            view = await tasks.read(ctx, op.task)
            assert view.task.state == "failed" and finished.status == "failed"
            assert view.task.transition_reason == "stage_failure"
            assert finished.problem_code == "invalid-value"
            assert marker not in repr((view, finished))
            (observation,) = await rows(w, ModelObservation)
            assert observation.output == seen[0] == s.proposal
            assert not await rows(w, Plan)
            assert await rows(w, Validation) == initial
            assert not await rows(w, RequestExecution)
            assert not await rows(w, Execution) and not await rows(w, HumanStep)
            assert external(s.instrument.path) == ([], [])
            return
        await tasks.run(ctx, command)
        vote = await approve(w, s)
        if boundary == "queue-expiry":
            (ballot,) = await rows(w, ApprovalRequest)
            clock = w.database.clock
            clock.advance(ballot.expires_at - clock.now() - timedelta(seconds=1))
        queue = s.broker.queue
        calls = []

        async def intercept(caller, request, *, check):
            assert check is not None
            if boundary == "before":
                await revoke(w, s, vote)
                calls.append("before")
            row = await queue(caller, request, check=check)
            assert row.state == "queued"
            calls.append("queued")
            if boundary == "queue-expiry":
                assert clock.now() < ballot.expires_at
                clock.advance(timedelta(seconds=1))
                assert clock.now() == ballot.expires_at
            if boundary in ("withdraw", "uncertain") and len(calls) == 1:
                await revoke(w, s, vote)
            if boundary == "successor":
                from tests.workflow.submission import supersede

                await supersede(w, s)
            return row

        s.broker.queue = intercept
        if boundary == "uncertain":
            attempted = []

            async def unavailable(caller, target):
                attempted.append(target.id)
                raise OperationTimeout("Withdrawal unavailable.")

            retry = resume(w, op)
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(s.broker, "cancel", unavailable)
                with pytest.raises(StorageConflict, match="Queue withdrawal requires recovery"):
                    await tasks.resume(ctx, retry)
            (pending,) = await rows(w, Execution)
            assert attempted == [pending.id] and pending.state == "queued"
            assert (await tasks.read(ctx, op.task)).task.state == "executing"
            assert not any(m.stage == "RUN-16" for m in await rows(w, StageCheckpoint))
            assert external(s.instrument.path) == ([], [])
            w.database.clock.advance(timedelta(seconds=61))
            await tasks.resume(ctx, retry)
            (withdrawn,) = await rows(w, Execution)
            assert withdrawn.id == pending.id
        elif boundary in ("missing", "denial", "timeout"):
            from eaief.services import task_actions

            original = task_actions.request_head

            async def stop(*args):
                if calls == ["queued"]:
                    calls.append(boundary)
                    raise {
                        "missing": MissingRecord,
                        "denial": PolicyDenied,
                        "timeout": OperationTimeout,
                    }[boundary]("Cannot confirm the ballot.")
                return await original(*args)

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(task_actions, "request_head", stop)
                await tasks.resume(ctx, resume(w, op))
        else:
            await tasks.resume(ctx, resume(w, op))
        view = await tasks.read(ctx, op.task)
        assert view.task.state == "blocked" and view.task.outcome is None
        assert external(s.instrument.path) == ([], [])
        executions = await rows(w, Execution)
        if boundary == "before":
            assert calls == ["before"] and not executions
        else:
            assert calls == (
                ["queued", "queued"]
                if boundary == "uncertain"
                else ["queued"]
                if boundary in ("withdraw", "successor", "queue-expiry")
                else ["queued", boundary]
            )
            assert len(executions) == 1
            assert executions[0].state == "cancelled_before_submit"
        assert len(sent) == 1
        await stopped_action(
            w.database.store,
            w.ctx,
            view,
            "refused" if boundary == "before" else "cancelled_before_submit",
        )
        marks = await rows(w, StageCheckpoint)
        assert {m.stage for m in marks} >= {"RUN-16", "RUN-17"}

    return exercise
