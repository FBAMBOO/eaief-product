"""Stale inputs at the boundary of a real RUN-14 and RUN-15."""

from dataclasses import replace

import pytest

from eaief.adapters.storage.coordination import RequestBindings
from eaief.adapters.storage.records import RevisionRepository
from eaief.adapters.storage.security import SQLSecurity
from eaief.adapters.workflow.records import Changes
from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, PolicyDenied, StorageConflict
from eaief.model import ApprovalRequest, Execution, JsonObject, RequestExecution, Validation
from eaief.services import task_actions, task_runtime
from tests.oracles.actions import external
from tests.storage.examples import changed as amended
from tests.workflow.action_checks import approve
from tests.workflow.examples import rows


async def planning(w, ctx, tasks, op, command, s, sent):
    steps = tasks.actions
    propose, prepare, drive = steps.propose, steps.prepare, tasks._drive
    other = s.people[0].principal
    completed = set()

    async def bounded(item, text, key, *package):
        get = SQLSecurity.get

        async def exhausted(repo, namespace, address):
            data = await get(repo, namespace, address)
            if namespace == "workflow-plan" and address == item.context.request_id:
                return JsonObject(
                    {
                        "revision": 3,
                        "digest": digest(text),
                        "plan": w.service.ids.new("pln"),
                        "validate": w.service.ids.new("cmd"),
                        "request": w.service.ids.new("cmd"),
                        "intent": w.service.ids.new("act"),
                    }
                )
            return data

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(SQLSecurity, "get", exhausted)
            assert (await propose(item, text, key, *package)).state == "blocked"
        read = RevisionRepository.get
        service = s.broker.admission.planning
        validate = service.validate
        validated = None

        async def capture(*args, **kwargs):
            nonlocal validated
            validated = await validate(*args, **kwargs)
            return validated

        async def invalid(repo, ref):
            row = await read(repo, ref)
            if ref == validated and isinstance(row, Validation):
                return amended(row, outcome="failed")
            return row

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(service, "validate", capture)
            patch.setattr(RevisionRepository, "get", invalid)
            with pytest.raises(InvalidValue, match="not validated"):
                await propose(item, text, key, *package)
        assert not await rows(w, RequestExecution)
        result = await propose(item, text, key, *package)
        with pytest.raises(StorageConflict, match="different plan"):
            await propose(item, text + " ", key, *package)
        completed.add("plan")
        return result

    async def owner(item, action, *args):
        foreign = amended(action, created_by=other)
        wrong = replace(item, run=amended(item.run, principal=other))
        for invocation, req in ((wrong, action), (item, foreign)):
            with pytest.raises(InvalidValue, match="belonging to the requester"):
                await prepare(invocation, req, *args)
        completed.add("owner")
        return await prepare(item, action, *args)

    result = task_runtime._result

    async def changed(unit, row, stage, iteration):
        mark = await result(unit, row, stage, iteration)
        if stage == "RUN-14":
            evidence = mark.model_dump(mode="json")["outputs"]
            evidence[-1][1] = digest("different action")
            return amended(mark, outputs=evidence)
        return mark

    async def check(stage, item):
        if stage == "RUN-15":
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(task_runtime, "_result", changed)
                with pytest.raises(StorageConflict, match="proposed action changed"):
                    await drive(stage, item)
            completed.add("digest")
        return await drive(stage, item)

    move = Changes.move

    async def compare(change, task, run, target, *args, mode=None, **kwargs):
        if mode is not None and target == "awaiting_approval":
            stale = amended(mode, effective=None)
            with pytest.raises(StorageConflict, match="control-mode comparison"):
                await move(change, task, run, target, *args, mode=stale, **kwargs)
            completed.add("mode")
        return await move(change, task, run, target, *args, mode=mode, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(steps, "propose", bounded)
        patch.setattr(steps, "prepare", owner)
        patch.setattr(tasks, "_drive", check)
        patch.setattr(Changes, "move", compare)
        await tasks.run(ctx, command)
    view = await tasks.read(ctx, op.task)
    assert view.task.state == "awaiting_approval", (completed, view.operation)
    assert completed == {"plan", "owner", "digest", "mode"}
    assert not await rows(w, Execution) and len(sent) == 1


async def ballot(w, ctx, tasks, op, command, s, sent):
    await tasks.run(ctx, command)
    waiting = (await tasks.read(ctx, op.task)).waiting
    (pending,) = await rows(w, ApprovalRequest)
    (action,) = await rows(w, RequestExecution)
    assessed = await s.broker.assess(w.request(), action)
    wrong = amended(pending, requester=s.people[0].principal)
    with pytest.raises(StorageConflict, match="another action"):
        task_actions.check_binding(assessed, wrong)
    task_actions.check_binding(assessed, pending)
    wake = tasks.actions.wake
    with pytest.raises(PolicyDenied):
        await wake(w.request(s.people[0]), op.run, waiting)
    assert not await wake(ctx, op.run, waiting)
    await approve(w, s)

    async def outdated(unit, target):
        assert target.id == pending.id
        return pending

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(task_actions, "request_head", outdated)
        with pytest.raises(StorageConflict, match="pending ballot changed"):
            await wake(ctx, op.run, waiting)
    assert await wake(ctx, op.run, waiting)
    assert await wake(ctx, op.run, waiting)
    lease = await tasks.workflow.acquire(op.run, "ballot-check")
    before = await tasks.read(ctx, op.task)
    lookup = RequestBindings.lookup
    for damage in ("pending", "reference", "fingerprint"):

        async def altered(repo, key, damage=damage):
            entry = await lookup(repo, key)
            if repo.operation != "workflow.approval" or key != waiting.id:
                return entry
            assert entry.result.revision > pending.revision
            return task_actions.IdempotencyEntry(
                key=key,
                fingerprint=entry.fingerprint if damage == "reference" else pending.digest,
                result=task_actions.request_ref(pending)
                if damage != "fingerprint"
                else entry.result,
            )

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(RequestBindings, "lookup", altered)
            with pytest.raises(StorageConflict, match="approval receipt"):
                await wake(ctx, op.run, waiting)
            with pytest.raises(StorageConflict, match="approval receipt"):
                await tasks.workflow.advance(ctx, op.run, lease)
        assert await tasks.read(ctx, op.task) == before
    await tasks.workflow.advance(ctx, op.run, lease)
    view = await tasks.read(ctx, op.task)
    assert view.task.state == "executing" and view.task.outcome is None
    assert view.task.delivery is None and external(s.instrument.path) == ([], [])
    assert not await rows(w, Execution)


async def planning_source(w):
    """The source object behind the first item of the planning call's package."""
    from eaief.model import Evidence, ModelInputRecord, ModelObservation
    from eaief.ports import transaction
    from eaief.ports.context_storage import context_data

    async with transaction(w.database.store, w.ctx, write=False) as unit:
        (observation,) = await (await unit.repository(ModelObservation)).list()
        record = await (await unit.repository(ModelInputRecord)).get(observation.input_record)
        assert record.context is not None
        package = await (await context_data(unit)).get(record.context)
        item = package.items[0]
        if item.object_ref is not None:
            return record.context, item.object_ref
        evidence = await (await unit.repository(Evidence)).get(item.evidence)
        return record.context, evidence.object_ref


async def delete_source(w, target):
    from eaief.model import DeleteSourceObject
    from eaief.services.knowledge.holds import Holds
    from tests.requirements.examples import meta

    command = DeleteSourceObject(
        **meta(w, "cmd"), idempotency_key="erase", target=target, reason="Withdraw the source."
    )
    await Holds(w.service).delete_source(w.request(), command)


def erased_plan(when, trail):
    """Delete the planning package's source at one fixed point around the RUN-14 writes (#63).

    ``read``: after the planning observation is read, before anything of the proposal is stored.
    ``write``: inside ``propose``, after its first transaction and before the plan write opens.
    ``request``: after the plan write commits, before the execution request is stored.
    ``None``: no deletion, the control.
    """
    from eaief.model import Plan

    async def exercise(w, ctx, tasks, op, command, s, sent):
        steps = tasks.actions
        service = s.broker.admission.planning
        propose, store, validate = steps.propose, service.propose, service.validate
        package = None

        async def erase(point):
            nonlocal package
            if when == point and package is None:
                package, target = await planning_source(w)
                await delete_source(w, target)
                trail.append(("erased", point))

        async def proposing(item, text, key, *basis):
            await erase("read")
            return await propose(item, text, key, *basis)

        async def storing(*args, **kwargs):
            await erase("write")
            return await store(*args, **kwargs)

        async def validating(*args, **kwargs):
            result = await validate(*args, **kwargs)
            await erase("request")
            return result

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(steps, "propose", proposing)
            patch.setattr(service, "propose", storing)
            patch.setattr(service, "validate", validating)
            await tasks.run(ctx, command)
        view = await tasks.read(ctx, op.task)
        trail.append(("RUN-14", view.task.state))
        trail.append(("stored", len(await rows(w, Plan)), len(await rows(w, RequestExecution))))
        return package

    return exercise


def erased_admission(when, trail):
    """Delete the planning package's source after RUN-14 stored the action (249.4, #63).

    ``admission``: after the RUN-14 writes, before RUN-15 first assesses the action.
    ``approval``: after the request write and the approval, before RUN-15 admits the approval.
    ``dispatch``: after RUN-15 admitted the approval, before RUN-16 queues the execution.
    ``queued``: after the RUN-16 queue write commits, before the broker submits.
    ``None``: no deletion, the control.
    Each stage runs alone; the trail keeps its delivered state and the stored executions. Every
    refusal is stored twice under its attempt, as a replay of the attempt stores it (258.5): the
    second returns the first and adds no verdict.
    """
    from eaief.model import Execution

    stored = erased_plan(None, [])

    async def exercise(w, ctx, tasks, op, command, s, sent):
        async def erase(point):
            if when == point:
                _, target = await planning_source(w)
                await delete_source(w, target)
                trail.append(("erased", point))

        prepare, refuse = tasks.actions.prepare, tasks.actions._refused

        async def refused(item, request, *repeat):
            first = await refuse(item, request, *repeat)
            assert await refuse(item, request, *repeat) == first
            return first

        async def preparing(*args, **kwargs):
            await erase("admission")
            return await prepare(*args, **kwargs)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(tasks.actions, "prepare", preparing)
            patch.setattr(tasks.actions, "_refused", refused)
            await stored(w, ctx, tasks, op, command, s, sent)
        if when == "admission":
            view = await tasks.read(ctx, op.task)
            trail.append(("RUN-15", view.task.state, len(await rows(w, Execution))))
            failed = [v.detail for v in await rows(w, Validation) if v.outcome == "failed"]
            trail.append(("verdicts", failed))
            return

        await approve(w, s)
        view = await tasks.read(ctx, op.task)
        assert await tasks.actions.wake(ctx, op.run, view.waiting)
        await erase("approval")
        broker = tasks.actions.broker
        queue = broker.queue

        async def queued(*args, **kwargs):
            row = await queue(*args, **kwargs)
            await erase("queued")
            return row

        for stage in ("RUN-15", "RUN-16", "RUN-17"):
            if stage == "RUN-16":
                await erase("dispatch")
            lease = await tasks.workflow.acquire(op.run, w.service.ids.new("req"))
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(broker, "queue", queued)
                patch.setattr(tasks.actions, "_refused", refused)
                await tasks.workflow.advance(ctx, op.run, lease)
            state = (await tasks.read(ctx, op.task)).task.state
            trail.append((stage, state, len(await rows(w, Execution))))
            if state == "blocked" or (when is None and stage == "RUN-16"):
                break
        failed = [v.detail for v in await rows(w, Validation) if v.outcome == "failed"]
        trail.append(("verdicts", failed))

    return exercise


async def erased_routes(w, ctx, tasks, op, s, package):
    """Delivered: every service read of a task's plan, intent and execution, after an erasure.

    The table of 261.4 (c) in code. Each entry returns references, digests or states; none returns
    the plan's text, the action's parameters or the planning answer.
    """
    from eaief.kernel.refs import Ref
    from eaief.model import ActionIntent, Plan
    from eaief.services.execution.journal import execution_ref

    (plan,), (intent,) = await rows(w, Plan), await rows(w, ActionIntent)
    (action,) = await rows(w, RequestExecution)
    (execution,) = await rows(w, Execution)
    (request,) = await rows(w, ApprovalRequest)
    ballot = Ref("approval_request", request.id, request.revision, request.tenant)
    broker, inspector = s.broker, tasks.context.inspector
    out = {
        "task": await tasks.read(ctx, op.task),
        "admission": await broker.admission.admit(ctx, action),
        "assessment": await broker.assess(ctx, action),
        "execution": await broker.read(ctx, execution_ref(execution)),
        "ballot": await broker.approvals.current_request(ctx, ballot),
        "calls": await inspector.calls(ctx, op.task, package),
        "package": await inspector.reopen(ctx, op.task, package),
    }
    secret = (plan.steps[0].model_dump_json(), repr(intent.parameters), s.proposal)
    return {name: any(text in repr(value) for text in secret) for name, value in out.items()}
