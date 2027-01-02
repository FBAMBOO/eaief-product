"""Cancel on either side of a change to the embedded action pipeline."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from eaief import Engine
from eaief import model as m
from eaief.adapters.storage.coordination import FencedLeases
from eaief.adapters.storage.schema import leases, outbox
from eaief.adapters.storage.workflow import work
from eaief.kernel.canonical import digest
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

    if state == "stopped":
        return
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

    if state in ("blocked", "refused"):
        await revoke(w, action, vote)
    with pytest.MonkeyPatch.context() as patch:
        if state == "reconciling":
            patch.setattr(action.instrument, "before", lose_reply)
        await advance()
    if state in ("settled", "blocked"):
        await advance()


async def position(w, op, *, review_wait=False):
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
        assert ((await (await delivery_data(unit)).head(op.task)) is not None) == review_wait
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

        if state == "stopped":
            await before_submission(w, ctx, original, tasks, op, action, cancel)
            assert len(sent) == 1
            return

        first = cancel("first")
        if state == "cancel_requested":
            accepted = await original.cancel(ctx, first)
        run, task, operation = await position(w, op)
        assert run.pipeline_digest == original.workflow.pipeline
        if state not in ("blocked", "awaiting_approval"):
            await check_layout(w, original, op, run, task)
        assert (
            task.state == ("validating" if state in ("settled", "refused", "reversed") else state)
            and operation.status == "running"
        )
        if state == "validating":
            await missing_checkpoint(w, ctx, original, tasks, op)
        view = await tasks.read(ctx, op.task)
        assert (view.task, view.operation) == (task, operation)
        executions = await rows(w, m.Execution)
        receipts = await rows(w, m.Receipt)
        checkpoints = await rows(w, m.StageCheckpoint)
        ledger = external(action.instrument.path)
        calls, effects = ledger
        control = state in ("blocked", "awaiting_approval")
        if control or state == "refused":
            assert not executions and not receipts and not calls and not effects
        else:
            (execution,) = executions
            assert execution.state == ("unknown_effect" if state == "reconciling" else "verified")
            assert len(receipts) == int(state != "reconciling")
            assert [call[1] for call in calls if call[0] == "submit"] == [execution.id]
            assert [effect[0] for effect in effects] == [execution.id]
            if state == "reconciling":
                assert view.pending_execution.id == execution.id

        if state == "refused":
            (request,) = await rows(w, m.RequestExecution)
            (dispatch,) = [step for step in checkpoints if step.stage == "RUN-16"]
            assert dispatch.outputs[-1][0].id == request.id
            from eaief.adapters.storage.actions import SQLActionData
            from eaief.ports.action_storage import ActionLink

            get = SQLActionData.get

            async def conflicting(self, relation, owner, sequence):
                if relation == "intent-execution" and owner == request.intent.id:
                    return ActionLink(1, w.target("execution", "exe"), m.JsonObject({}))
                return await get(self, relation, owner, sequence)

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(SQLActionData, "get", conflicting)
                await direct_refusal(
                    w,
                    w.request(ctx),
                    tasks.workflow,
                    op,
                    "Reconcile outstanding execution before ending a task.",
                )
            await closed_once(w, ctx, tasks, op, cancel("fresh"), request)
        elif control:
            answer = await tasks.cancel(ctx, first)
            head, stopped, closed = await position(w, op)
            assert head.revision == run.revision + 1 and head.pipeline_digest == run.pipeline_digest
            assert head.timer is head.waiting is None
            assert closed == answer and stopped.state == closed.status == "cancelled"
            timers = await rows(w, m.WorkflowTimer)
            assert next(t for t in timers if t.id == run.timer.id).state == "cancelled"
        elif state == "reversed":
            from tests.workflow.outcomes import correct

            async def queued(child):
                # The child appeared after the view of a verified parent. Recheck inside
                # the direct writer, then confirm the child is exposed without actions.
                await direct_refusal(
                    w,
                    w.request(ctx),
                    tasks.workflow,
                    op,
                    "Reconcile outstanding execution before ending a task.",
                )
                assert (await tasks.read(ctx, op.task)).pending_execution.id == child.id
                assert external(action.instrument.path) == ledger
                assert await rows(w, m.Receipt) == receipts
                await recovery(w, tasks.workflow, op)

            assert view.pending_execution is None
            await correct(w, action, execution, queued=queued)
            executions = await rows(w, m.Execution)
            (reversal,) = [e for e in executions if e.compensates]
            assert reversal.state == "verified"
            receipts = await rows(w, m.Receipt)
            assert len(receipts) == 2
            ledger = external(action.instrument.path)
            assert [c[1] for c in ledger[0] if c[0] in ("submit", "compensate")] == [
                execution.id,
                reversal.id,
            ]
            assert {e[0] for e in ledger[1]} == {execution.id, reversal.id}
            await incomplete_journal(w, ctx, tasks, op, reversal)
            await missing_receipt(w, ctx, tasks, op, reversal)
            await closed_once(w, ctx, tasks, op, cancel("reversed"), reversal)
        elif state == "settled":
            assert original.stages[run.cursor] == "RUN-18"
            await incomplete_journal(w, ctx, tasks, op, execution)
            await missing_receipt(w, ctx, tasks, op, execution)
            await closed_once(w, ctx, tasks, op, cancel("fresh"), execution)
        else:
            if state == "cancel_requested":
                assert operation == accepted and await tasks.cancel(ctx, first) == accepted
            if actions and state == "reconciling":
                await newer_plan(w, ctx, original, tasks, op, action, execution, cancel("opening"))
            if state == "reconciling":
                await held_cancel(w, ctx, tasks, op, cancel("fresh"))
                assert (
                    await rows(w, m.Execution) == executions
                    and await rows(w, m.Receipt) == receipts
                )
                assert external(action.instrument.path) == ledger
                await recovery(w, tasks.workflow, op)
                from tests.integration.test_execution_recovery import reconcile, restart

                execution = await restart(action).reconcile(
                    w.request(), reconcile(action, execution)
                )
                assert execution.state == "verified"
                executions = await rows(w, m.Execution)
                receipts = await rows(w, m.Receipt)
                ledger = external(action.instrument.path)
                assert len(receipts) == 1 and ledger[1] == effects
                assert [call[1] for call in ledger[0] if call[0] == "submit"] == [execution.id]
            await missing_receipt(w, ctx, tasks, op, execution)
            if actions and state == "validating":
                await newer_plan(w, ctx, original, tasks, op, action, execution, cancel("opening"))
            await closed_once(w, ctx, tasks, op, cancel("proved"), execution)
            if state == "cancel_requested":
                assert await tasks.cancel(ctx, first) == accepted
        expected = await position(w, op)
        for elapsed in (1, 30):
            w.database.clock.advance(timedelta(days=elapsed))
            tick = await tasks.recover()
            assert tick.processed == ()
            assert tick.failed == ()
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


async def newer_plan(w, ctx, original, tasks, op, action, execution, command):
    from eaief.services.execution.journal import execution_ref
    from tests.workflow.submission import supersede

    await supersede(w, action)
    (plan,) = await rows(w, m.Plan)
    assert plan.previous == execution.plan
    opening = await original.read(ctx, op.task)
    if execution.state == "unknown_effect":
        assert opening.pending_execution == execution_ref(execution)
        await held_cancel(w, ctx, original, op, command)
    else:
        assert opening.pending_execution is None

        def interrupt(point, target):
            assert point == "intermediate" and target.id == op.task.id
            raise Crash

        # Stop the opening writer after it accepts this same evidence.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(original.workflow, "barrier", interrupt)
            with pytest.raises(Crash):
                await original.cancel(ctx, command)
    assert await tasks.read(ctx, op.task) == opening


async def snapshot(w, ctx, op, request_id, review_wait=False):
    """Include the work index and outbox, even where no revision changes."""
    current = await position(w, op, review_wait=review_wait)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        db = unit.scope.db
        key = digest([ctx.principal, request_id])
        return dict(
            position=current,
            lease=(
                await db.execute(select(leases).filter_by(tenant=ctx.tenant, identifier=op.run.id))
            ).one_or_none(),
            due=(
                await db.execute(select(work.c.due).filter_by(tenant=ctx.tenant, run=op.run.id))
            ).scalar_one(),
            timers=await (await unit.repository(m.WorkflowTimer)).list(),
            humans=await (await unit.repository(m.HumanStep)).list(),
            binding=await (await unit.idempotency("workflow.cancel")).lookup(key),
            events=(
                await db.execute(
                    select(outbox.c.event_id, outbox.c.digest)
                    .filter_by(tenant=ctx.tenant, subject=op.task.id)
                    .order_by(outbox.c.sequence)
                )
            ).all(),
        )


async def direct_refusal(w, ctx, workflow, op, message, review_wait=False):
    async def stored():
        return await snapshot(w, ctx, op, ctx.request_id, review_wait)

    before = await stored()
    assert before["binding"] is None
    with pytest.raises(StorageConflict) as refused:
        await workflow.cancel(ctx, op.run, "End the inspection")
    assert str(refused.value) == message
    assert await stored() == before


async def recovery(w, workflow, op, review_wait=False):
    before = await position(w, op, review_wait=review_wait)
    for days in (1, 30):
        w.database.clock.advance(timedelta(days=days))
        tick = await workflow.tick("replacement")
        assert not tick.processed and tick.failed == ((op.run, "storage-conflict"),)
        assert await position(w, op, review_wait=review_wait) == before
    assert await w.chain() > 0


async def unrecognised(w, ctx, tasks, op):
    """Reading an unknown layout can expose the stored view but cannot authorise a write."""
    run, task, operation = await position(w, op)
    assert run.pipeline_digest != tasks.workflow.pipeline
    key = digest(["cancel", "unknown"])
    before = await snapshot(w, ctx, op, key)
    view = await tasks.read(ctx, op.task)
    assert (view.task, view.operation, view.waiting) == (task, operation, run.waiting)
    assert view.pending_execution is None
    assert await snapshot(w, ctx, op, key) == before
    command = m.CancelTask(
        **meta(w, "cmd"), task=op.task, idempotency_key="unknown", reason="End the inspection"
    )
    with pytest.raises(StorageConflict, match=r"^Incompatible pipeline\.$"):
        await tasks.cancel(ctx, command)
    assert await snapshot(w, ctx, op, key) == before
    await direct_refusal(w, w.request(ctx), tasks.workflow, op, "Incompatible pipeline.")


def custom(actions):
    async def exercise(w, ctx, replacement, *args):
        from tests.integration.test_workflow_processes import validation
        from tests.workflow.examples import drive, engine, intake

        (service,) = replacement.config.access.coordinators
        old = engine(w, service, validation(), tick_seconds=11)
        op = await old.start(ctx, await intake(w, ctx), "plain")
        for _ in range(4):
            await drive(old, service, op.run)
        assert (await position(w, op))[1].state == "validating"
        assert not await rows(w, m.Execution)
        new = replacement if actions else Engine(replace(replacement.config, actions=None))
        await unrecognised(w, ctx, new.tasks, op)
        await recovery(w, new.tasks.workflow, op)

    return exercise


async def missing_checkpoint(w, ctx, original, tasks, op):
    from eaief.adapters.storage.workflow import SQLWorkflowData

    steps = SQLWorkflowData.steps

    async def incomplete(self, run, stage):
        found = await steps(self, run, stage)
        if run == op.run and stage == "RUN-08":
            assert found
            return found[1:]
        return found

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(SQLWorkflowData, "steps", incomplete)
        assert (await original.read(ctx, op.task)).task.state == "validating"
        await unrecognised(w, ctx, tasks, op)


def review(waiting):
    async def exercise(w, ctx, engine, t, action, create, prompt, envelope, sent):
        from tests.integration.test_budget_ledger import definition
        from tests.policy.examples import permit

        await w.install(
            permit("*"),
            permit("delivery.disposition", id="review", obligations=["escalate"]),
            destinations={t.ctx.destinations[t.adapter].resource.id: "restricted"},
        )
        old = engine.tasks
        op = await old.create(ctx, create, prompt, envelope, t.s)
        t.task = op.task
        for level in ("task", "stage", "tenant"):
            await old.config.calls.ledger.configure(w.request(), definition(w, op.task, level, 1))
        if waiting:
            await old.run(ctx, m.RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="run"))
            (timer,) = await rows(w, m.WorkflowTimer)
            (human,) = await rows(w, m.HumanStep)
            assert timer.state == "pending" and human.state == "open" and human.kind == "review"
        else:
            for name in old.stages[2:]:
                lease = await old.workflow.acquire(op.run, "inspection")
                await old.workflow.advance(ctx, op.run, lease)
                if name == "RUN-18":
                    break
            await old.workflow.acquire(op.run, "holder")
        new = Engine(replace(old.config, options={**old.config.options, "tick_seconds": 11})).tasks
        assert new.workflow.pipeline != old.workflow.pipeline
        run, task, _ = await position(w, op, review_wait=waiting)
        await check_layout(w, old, op, run, task)
        assert (await position(w, op, review_wait=waiting))[1].state == "validating"
        assert not await rows(w, m.Execution) and not await rows(w, m.Receipt)
        command = m.CancelTask(
            **meta(w, "cmd"), task=op.task, idempotency_key="fresh", reason="Stop analysis"
        )
        # A ballot with an unresolvable plan makes absence unprovable. Restore
        # the real store view before the supported cancellation.
        from eaief.adapters.storage.records import RevisionRepository

        original_list = RevisionRepository.list
        ballot = m.ApprovalRequest(
            **meta(w, "arq"),
            binding=m.ApprovalBinding(
                intent_digest=digest("other"),
                plan=w.target("plan", "pln"),
                policy_decision=w.target("policy_decision", "pol"),
            ),
            requester=ctx.principal,
            approvers=("Lee",),
            quorum=1,
            expires_at=run.deadline,
        )

        async def with_ballot(repo):
            if repo.model is m.ApprovalRequest:
                return (ballot,)
            return await original_list(repo)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(RevisionRepository, "list", with_ballot)
            before = await snapshot(w, ctx, op, digest(["cancel", "fresh"]), waiting)
            with pytest.raises(StorageConflict, match="Reconcile outstanding execution"):
                await new.cancel(ctx, command)
            assert await snapshot(w, ctx, op, digest(["cancel", "fresh"]), waiting) == before
            await direct_refusal(
                w,
                w.request(ctx),
                new.workflow,
                op,
                "Reconcile outstanding execution before ending a task.",
                waiting,
            )
            await recovery(w, new.workflow, op, waiting)
        if not waiting:
            # Replace the generation that expired during the recovery checks.
            await old.workflow.acquire(op.run, "live-at-cancel")
        marks = await rows(w, m.StageCheckpoint)
        await closed_once(
            w,
            ctx,
            new,
            op,
            command,
            next(mark for mark in marks if mark.stage == "RUN-18"),
            waiting,
        )
        assert await rows(w, m.StageCheckpoint) == marks
        if waiting:
            assert (await rows(w, m.WorkflowTimer))[0].state == "cancelled"
            assert (await rows(w, m.HumanStep))[0].state == "cancelled"
        assert not await rows(w, m.Execution) and not await rows(w, m.Receipt)
        assert await w.chain() > 0
        with pytest.raises(MissingRecord):
            await new.delivered(ctx, op.task)
        assert len(sent) == 1

    return exercise


async def check_layout(w, original, op, run, task):
    from eaief.services.task_layout import ACTIONS, ANALYSIS, recognise

    layout = ACTIONS if original.actions else ANALYSIS
    stages = original.workflow.stages
    assert tuple(s.name for s in stages) == layout.stages
    assert all(
        s.version == "1" and s.iteration == 0 and s.prepare is not None and s.signal is None
        for s in stages
    )
    assert [s.name for s in stages if s.resume_question] == (["RUN-15"] if original.actions else [])
    assert [(s.name, s.after_answer) for s in stages if s.after_answer is not None] == [
        (name, 4)
        for name in layout.stages
        if name
        in {
            "RUN-08",
            "RUN-11",
            "RUN-12",
            "RUN-13",
            "RUN-14",
            "RUN-15",
            "RUN-17",
            "RUN-18",
            "RUN-19",
        }
    ]
    assert [(s.proposal, s.settles, s.name) for s in stages if s.settles] == (
        [layout.roles] if layout.roles else []
    )
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert (await recognise(unit, run, task)).layout == layout


async def closed_once(w, ctx, tasks, op, command, evidence, review_wait=False):
    """Check the actual transaction, including every task revision, event and audit binding."""
    from eaief.adapters.storage.schema import audit_entries

    run, task, operation = await position(w, op, review_wait=review_wait)
    if task.state == "executing":
        # A fault between the two edges must roll back the key, lease, revisions
        # and both event streams. The same key can then complete the change.
        def interrupt(point, target):
            if point == "intermediate":
                assert target.id == task.id
                raise Crash

        key = digest(["cancel", command.idempotency_key])
        before = await snapshot(w, ctx, op, key)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(tasks.workflow, "barrier", interrupt)
            with pytest.raises(Crash):
                await tasks.cancel(ctx, command)
        assert await snapshot(w, ctx, op, key) == before
    reply = await tasks.cancel(ctx, command)
    head, stopped, closed = await position(w, op, review_wait=review_wait)
    assert reply == closed and closed.status == stopped.state == "cancelled"
    assert closed.revision == operation.revision + 1 and head.revision == run.revision + 1
    assert head.pipeline_digest == run.pipeline_digest and head.timer is head.waiting is None
    assert await tasks.cancel(ctx, command) == reply
    assert (await tasks.read(ctx, op.task)).pending_execution is None
    expected = {
        "executing": ["cancel_requested", "cancelled"],
        "validating": ["blocked", "cancelled"],
    }.get(task.state, ["cancelled"])
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        history = await (await unit.repository(m.Task)).history(task.id)
        assert [t.state for t in history[task.revision :]] == expected
        assert all(t.transition_reason == "cancellation" for t in history[task.revision :])
        db = unit.scope.db
        events = [
            m.Event.model_validate_json(wire)
            for wire in await db.scalars(
                select(outbox.c.wire)
                .filter_by(tenant=ctx.tenant, subject=task.id)
                .order_by(outbox.c.sequence)
            )
        ]
        assert [
            (event.data.previous, event.data.current) for event in events[-len(expected) :]
        ] == list(zip([task.state, *expected[:-1]], expected, strict=True))
        assert (
            await db.execute(select(work.c.due).filter_by(tenant=ctx.tenant, run=op.run.id))
        ).scalar_one() is None
        # Expired generations retain their holder. Only a live lease grants a write.
        assert await FencedLeases(unit.scope).current(op.run) is None
        audits = [
            m.PolicyAuditRecord.model_validate_json(wire)
            for wire in await db.scalars(select(audit_entries.c.wire).filter_by(tenant=ctx.tenant))
            if json.loads(wire).get("action") == "workflow.cancel.committed"
        ]
        (record,) = [
            a.details.unpack()
            for a in audits
            if a.action == "workflow.cancel.committed" and a.details.unpack().get("settlement")
        ]
        assert any(
            item["reference"]["id"] == evidence.id
            and item["reference"]["revision"] == evidence.revision
            and item["digest"] == evidence.digest
            for item in record["settlement"]
        )
        assert all(
            any(ref["id"] == event.id for ref in record["records"])
            for event in events[-len(expected) :]
        )


async def held_cancel(w, ctx, tasks, op, command):
    message = "Reconcile outstanding execution before ending a task."
    key = digest(["cancel", command.idempotency_key])
    before = await snapshot(w, ctx, op, key)
    assert before["binding"] is None
    with pytest.raises(StorageConflict) as error:
        await tasks.cancel(ctx, command)
    assert str(error.value) == message
    assert await snapshot(w, ctx, op, key) == before
    await direct_refusal(w, w.request(ctx), tasks.workflow, op, message)


async def incomplete_journal(w, ctx, tasks, op, execution):
    """Keep the head and its matching receipt visible throughout these three faults."""
    from eaief.adapters.storage.actions import SQLActionData
    from eaief.adapters.storage.records import RevisionRepository
    from eaief.services.execution.journal import execution_ref

    get = SQLActionData.get
    history = RevisionRepository.history
    other = w.target("execution", "exe")
    assert execution.revision > 5

    async def gap(self, relation, owner, sequence):
        link = await get(self, relation, owner, sequence)
        if relation == "execution-journal" and owner == execution.id and sequence == 3:
            assert link
            return None
        return link

    async def foreign(self, relation, owner, sequence):
        link = await get(self, relation, owner, sequence)
        if relation == "execution-journal" and owner == execution.id and sequence == 4:
            return replace(link, target=replace(link.target, id=other.id))
        return link

    async def missing_revision(self, identifier):
        saved = await history(self, identifier)
        if self.model is m.Execution and identifier == execution.id:
            return tuple(row for row in saved if row.revision != 2)
        return saved

    for fault in (gap, foreign, missing_revision):
        with pytest.MonkeyPatch.context() as patch:
            if fault is missing_revision:
                patch.setattr(RevisionRepository, "history", fault)
            else:
                patch.setattr(SQLActionData, "get", fault)
            await direct_refusal(
                w,
                w.request(ctx),
                tasks.workflow,
                op,
                "Reconcile outstanding execution before ending a task.",
            )
            view = await tasks.read(ctx, op.task)
            assert view.pending_execution == execution_ref(execution), fault.__name__
    assert (await tasks.read(ctx, op.task)).pending_execution is None


async def missing_receipt(w, ctx, tasks, op, execution):
    from eaief.adapters.storage.actions import SQLActionData

    latest = SQLActionData.latest

    async def without(self, relation, owner):
        if relation == "execution-receipt" and owner == execution.id:
            return None
        return await latest(self, relation, owner)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(SQLActionData, "latest", without)
        assert (await tasks.read(ctx, op.task)).pending_execution.id == execution.id
        await direct_refusal(
            w,
            w.request(ctx),
            tasks.workflow,
            op,
            "Reconcile outstanding execution before ending a task.",
        )


async def before_submission(w, ctx, original, tasks, op, action, cancel):
    from eaief.services.execution.journal import execution_ref

    assert not await rows(w, m.Execution)
    await held_cancel(w, ctx, tasks, op, cancel("empty"))
    for _ in range(2):
        tick = await tasks.workflow.tick("replacement")
        assert tick.failed == ((op.run, "storage-conflict"),) and not tick.processed
    # The old engine can still run. Stop after the queue is durable but before
    # the submission worker has acquired its target.
    late = []
    submit = action.broker.submit

    async def interrupt(*args):
        late.append(args)
        raise Crash

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(action.broker, "submit", interrupt)
        lease = await original.workflow.acquire(op.run, "worker")
        with pytest.raises(Crash):
            await original.workflow.advance(ctx, op.run, lease)
    (queued,) = await rows(w, m.Execution)
    assert queued.state == "queued" and late[0][1] == execution_ref(queued)
    assert (await tasks.read(ctx, op.task)).pending_execution == execution_ref(queued)
    marks = await rows(w, m.StageCheckpoint)
    assert not any(mark.stage == "RUN-16" for mark in marks)
    await held_cancel(w, ctx, tasks, op, cancel("queued"))
    await recovery(w, tasks.workflow, op)
    stopped = await action.broker.cancel(w.request(), execution_ref(queued))
    assert stopped.state == "cancelled_before_submit"
    await closed_once(w, ctx, tasks, op, cancel("stopped"), stopped)
    # Force the late worker to enter with its old queued read. The second read
    # under the broker's target claim must refuse the external submission.
    read = action.broker.read

    async def stale(caller, target):
        assert target == execution_ref(queued)
        return queued

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(action.broker, "read", stale)
        assert await submit(*late[0]) == stopped
    assert await read(w.request(), execution_ref(queued)) == stopped
    with pytest.raises(StorageConflict):
        await original.workflow.advance(ctx, op.run, lease)
    assert await rows(w, m.Execution) == (stopped,)
    assert await rows(w, m.StageCheckpoint) == marks
    assert not await rows(w, m.Receipt)
    assert external(action.instrument.path) == ([], [])
    with pytest.raises(MissingRecord):
        await tasks.delivered(ctx, op.task)
    assert await w.chain() > 0
