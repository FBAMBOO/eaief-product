"""An accepted clarification reply is used only with consistent evidence (ruling 199).

Moved whole from ``test_workflow_authority.py`` into the ``workflow-receipts`` part (ruling 204.4).
"""

from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.model import StageCheckpoint, Task, WorkflowRun
from tests.policy.examples import permit
from tests.workflow.examples import drive, engine, intake, pipeline, rows, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


@pytest.mark.case("bound-clarification")
@pytest.mark.parametrize(
    "damage",
    [
        "identity",
        "revision",
        "missing",
        "missing-deadline",
        "no-receipt",
        "unequal",
        "question",
        "task",
        "fingerprint",
    ],
)
async def test_accepted_clarification_requires_its_specification(world, monkeypatch, damage):
    """An accepted reply with inconsistent evidence is not an expired question."""
    from eaief.adapters.storage.coordination import RequestBindings
    from eaief.kernel.canonical import digest
    from eaief.model import (
        ClarifyTask,
        HumanStep,
        IdempotencyEntry,
        Predicate,
        TaskSpecification,
        TaskState,
    )
    from eaief.ports import transaction
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_clarification import Clarifications, close_clarification
    from tests.requirements.examples import gate, meta, profile, requirement, revise, workshop

    w = world
    _, requirements = await workshop(w)
    service, _ = await setup(w)
    await w.install(permit("*"))
    ctx = w.request()
    task = await intake(w, ctx)
    (spec,) = await rows(w, TaskSpecification)
    member = requirement(
        w,
        priority="conditional",
        condition=Predicate(field="inspector", operator="ne", operand="vacant"),
    )
    await requirements.profiles.install(w.request(), profile(w, spec, (member,)), (member,))
    report = await requirements.evaluate(w.request(), gate(w, reference(task)))
    assert report.decision == "awaiting_input"

    async def ask(step):
        return Advance(TaskState.WAITING_HUMAN, human=question)

    first, second, last = pipeline([], wait=None)
    stages = (
        first,
        second,
        Stage("RUN-11", "1", ask),
        Stage("clarify", "1", close_clarification),
        last,
    )
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "clarification")).run
    for _ in range(2):
        await drive(local, ctx, run)
    answers = Clarifications(local.access, requirements, lifetime=120)
    question = await answers.prepare(ctx, run, reference(task), reference(report))
    await drive(local, ctx, run)
    command = ClarifyTask(
        **meta(w, "cmd"),
        task=reference(task),
        question=question.id,
        idempotency_key="reply",
        answer="First inspector.",
    )

    # Only the writer is faulted. Persist the records and reload them before resume.
    # For the command substitutions both fingerprints match the substituted record.
    saved = command
    if damage in ("question", "task"):
        target = (
            {"question": w.service.ids.new("hst")}
            if damage == "question"
            else {"task": asdict(w.target("task", "tsk"))}
        )
        saved = revise(command, id=w.service.ids.new("cmd"), **target)
        async with transaction(w.database.store, ctx) as unit:
            await (await unit.repository(ClarifyTask)).append(saved, 0)
    fingerprint = digest(saved.model_dump(mode="json"))
    if damage == "fingerprint":
        fingerprint = digest(["different answer"])
    pointer_digest = digest(["another pointer"]) if damage == "unequal" else fingerprint
    replacement = None
    if damage == "revision":
        replacement = reference(spec)
    if damage == "identity":
        other = revise(spec, id=w.service.ids.new("spc"))
        unrelated = revise(other, revision=2)
        async with transaction(w.database.store, ctx) as unit:
            repo = await unit.repository(TaskSpecification)
            await repo.append(other, 0)
            await repo.append(unrelated, 1)
        replacement = reference(unrelated)
    intended = []
    bind = RequestBindings.bind

    async def substitute(index, entry):
        if entry.key == question.id:
            if index.operation == "workflow.clarification":
                if damage == "no-receipt":
                    return
                entry = IdempotencyEntry(
                    key=entry.key, fingerprint=fingerprint, result=reference(saved)
                )
            elif index.operation == "workflow.clarified":
                intended.append(entry)
                if damage in ("missing", "missing-deadline"):
                    return
                entry = IdempotencyEntry(
                    key=entry.key, fingerprint=pointer_digest, result=replacement or entry.result
                )
        await bind(index, entry)

    with monkeypatch.context() as patch:
        patch.setattr(RequestBindings, "bind", substitute)
        revised = await answers.answer(ctx, command)
    (expected,) = intended
    assert expected.fingerprint == digest(command.model_dump(mode="json"))
    assert expected.result == reference(revised) and revised.revision == 2
    assert revised.fields.unpack() == {"inspector": command.answer}
    async with transaction(w.database.store, ctx, write=False) as unit:
        receipt = await (await unit.idempotency("workflow.clarification")).lookup(question.id)
        pointer = await (await unit.idempotency("workflow.clarified")).lookup(question.id)
        if damage == "no-receipt":
            assert receipt is None
        else:
            assert receipt.fingerprint == fingerprint
            assert await (await unit.repository(ClarifyTask)).get(receipt.result) == saved
        assert await (await unit.repository(TaskSpecification)).get(expected.result) == revised
        if damage in ("missing", "missing-deadline"):
            assert pointer is None
        else:
            assert pointer.result == (replacement or expected.result)
            assert pointer.fingerprint == pointer_digest

    async def history():
        async with transaction(w.database.store, ctx, write=False) as unit:
            return (
                await (await unit.repository(Task)).history(task.id),
                await (await unit.repository(WorkflowRun)).history(run.id),
                await (await unit.repository(HumanStep)).history(question.id),
                sorted(m.id for m in await (await unit.repository(StageCheckpoint)).list()),
            )

    restarted = engine(w, service, stages)
    assert w.database.clock.now() < question.expires_at
    if damage == "no-receipt":
        with pytest.raises(StorageConflict, match="still suspended"):
            await restarted.acquire(run, "resumer")
        w.database.clock.advance(timedelta(seconds=121))
    lease = await restarted.acquire(run, "resumer")
    before = await history()
    assert before[0][-1].state == "waiting_human" and before[2][-1].state == "open"
    assert w.database.clock.now() < before[1][-1].deadline
    assert (w.database.clock.now() >= question.expires_at) == (damage == "no-receipt")
    refused = False
    try:
        await restarted.resume(service, run, lease)
    except StorageConflict:
        refused = True
    after = await history()
    current = after[0][-1]
    assert current.delivery is None and current.outcome is None
    assert refused and after == before, (
        current.state.value,
        current.revision - before[0][-1].revision,
        current.specification.revision,
        after[2][-1].state,
        len(after[3]) - len(before[3]),
    )
    if damage == "missing":
        ended = await restarted.cancel(ctx, run, "Withdraw the question")
        assert ended.status == "cancelled"
    elif damage == "missing-deadline":
        w.database.clock.advance(before[1][-1].deadline - w.database.clock.now())
        ended = await drive(restarted, service, run)
        assert ended.status == "failed" and ended.problem_code == "operation-timeout"
    else:
        return
    final = (await history())[0][-1]
    assert final.state.value == ended.status
    assert final.transition_reason == ("cancellation" if damage == "missing" else "deadline")
    assert final.delivery is None and final.outcome is None
    assert await restarted.query(ctx, run) == ended
