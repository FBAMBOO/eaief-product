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

    async def bounded(item, text, key):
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
            assert (await propose(item, text, key)).state == "blocked"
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
                await propose(item, text, key)
        assert not await rows(w, RequestExecution)
        result = await propose(item, text, key)
        with pytest.raises(StorageConflict, match="different plan"):
            await propose(item, text + " ", key)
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
