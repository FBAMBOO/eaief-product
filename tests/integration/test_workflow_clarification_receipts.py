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

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A5")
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


async def _scene(w, *, drives=2, asked=True):
    """The scene of the test above: the requester's run, its gate report and one question."""
    from types import SimpleNamespace

    from eaief.model import Predicate, TaskSpecification, TaskState
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_clarification import Clarifications, close_clarification
    from tests.requirements.examples import gate, profile, requirement, workshop

    shop, requirements = await workshop(w)
    service, other = await setup(w)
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
    s = SimpleNamespace(
        w=w,
        shop=shop,
        requirements=requirements,
        service=service,
        other=other,
        ctx=ctx,
        task=task,
        spec=spec,
        report=report,
        question=None,
    )

    async def ask(step):
        return Advance(TaskState.WAITING_HUMAN, human=s.question)

    first, second, last = pipeline([], wait=None)
    s.stages = (
        first,
        second,
        Stage("RUN-11", "1", ask),
        Stage("clarify", "1", close_clarification),
        last,
    )
    s.local = engine(w, service, s.stages)
    s.run = (await s.local.start(ctx, task, "clarification")).run
    for _ in range(drives):
        await drive(s.local, ctx, s.run)
    s.answers = Clarifications(s.local.access, requirements, lifetime=120)
    if asked:
        s.question = await s.answers.prepare(ctx, s.run, reference(task), reference(report))
        await drive(s.local, ctx, s.run)
    return s


async def _store(s, *records):
    """Append records as revision 1 of new identities."""
    from eaief.ports import transaction

    async with transaction(s.w.database.store, s.ctx) as unit:
        for record in records:
            await (await unit.repository(type(record))).append(record, 0)


async def _move(s, **fields):
    """Append a run revision with altered fields and keep the run index at the same due time."""
    from eaief.ports import transaction
    from eaief.ports.workflow_storage import workflow_data
    from tests.requirements.examples import revise

    async with transaction(s.w.database.store, s.ctx) as unit:
        data = await workflow_data(unit)
        repo = await unit.repository(WorkflowRun)
        row = await repo.get(await data.head(s.run))
        moved = revise(row, revision=row.revision + 1, **fields)
        await repo.append(moved, row.revision)
        await data.track(moved, s.question.expires_at)
    return row


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("clarification-refusals")
async def test_clarification_service_requires_expiry_and_one_store(world):
    """185.7: a clarification service needs a positive integer expiry and the workflow store."""
    from copy import copy

    from eaief.adapters.policy.builtin import BuiltinEngine
    from eaief.kernel.errors import ConfigurationError
    from eaief.services.policy.enforcement import Enforcement
    from eaief.services.requirements import Requirements
    from eaief.services.task_clarification import Clarifications
    from tests.requirements.examples import workshop

    w = world
    shop, requirements = await workshop(w)
    service, _ = await setup(w)
    access = engine(w, service, pipeline([])).access
    message = "Configure clarification expiry and a shared workflow store."
    # Disjunct 1: a lifetime that is not an int (bool, float, text). Disjunct 2: not positive.
    for lifetime in (True, 120.0, "120", 0, -1):
        with pytest.raises(ConfigurationError, match=message):
            Clarifications(access, requirements, lifetime=lifetime)
    # Disjunct 3: the requirement service writes to another store than the workflow.
    store = copy(w.database.store)
    assert store is not access.store
    foreign = Enforcement(store, w.database.clock, lambda: BuiltinEngine(w.database.clock))
    with pytest.raises(ConfigurationError, match=message):
        Clarifications(access, Requirements(foreign, shop.catalogue), lifetime=120)
    assert Clarifications(access, requirements, lifetime=1).lifetime == 1


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("clarification-refusals")
async def test_prepare_requires_the_requested_current_question(world):
    """185.7: a question is prepared only for the requester's current, unanswered gate field."""
    from dataclasses import replace

    from eaief.kernel.canonical import canonical_json
    from eaief.kernel.errors import InvalidValue, PolicyDenied
    from eaief.model import HumanStep, SufficiencyReport
    from eaief.model.context_address import gate_key
    from eaief.ports import transaction
    from eaief.services.requirements.publication import GatePublication, publish_gate
    from eaief.services.requirements.store import reference
    from tests.requirements.examples import gate, revise

    w = world
    s = await _scene(w, drives=0, asked=False)
    ctx, run, task, report = s.ctx, s.run, reference(s.task), s.report
    current = "A current question is required."
    changed = "The question has changed."
    unstructured = "The requested field needs a structured specification."
    specification = "The specification has changed."

    async def prepare(target, *, caller=ctx, subject=task):
        return await s.answers.prepare(caller, run, subject, reference(target))

    # 95.2: the gate is current but the task has not reached enrichment.
    with pytest.raises(StorageConflict, match=specification):
        await prepare(report)
    for _ in range(2):
        await drive(s.local, ctx, run)
    question = await prepare(report)
    assert question.target == reference(report) and question.state == "open"
    # 91.1: another principal of the tenant. 91.2: another task than the run's.
    with pytest.raises(PolicyDenied):
        await prepare(report, caller=s.other)
    with pytest.raises(PolicyDenied):
        await prepare(report, subject=replace(task, id=w.service.ids.new("tsk")))
    # 53.1-53.4: stored reports that are not an open question of this task.
    elsewhere = asdict(replace(task, id=w.service.ids.new("tsk")))
    variants = {
        "task": dict(task=elsewhere),
        "decision": dict(decision="blocked"),
        "awaited": dict(awaited_input=[]),
        "stage": dict(stage=None),
    }
    altered = {k: revise(report, id=w.service.ids.new("suf"), **v) for k, v in variants.items()}
    other_stage = revise(report, id=w.service.ids.new("suf"), stage="Assess another inspection")
    await _store(s, *altered.values(), other_stage)
    for target in altered.values():
        with pytest.raises(InvalidValue, match=current):
            await prepare(target)
    # 56.1: no gate was published for the report's stage.
    with pytest.raises(StorageConflict, match=changed):
        await prepare(other_stage)

    # 63.1-63.3: a published, current report that names no usable free-form field.
    async with transaction(w.database.store, ctx, write=False) as unit:
        raw = await (await unit.security()).get("gate-latest", gate_key(task, report.stage))
    publication = GatePublication.model_validate_json(canonical_json(raw.unpack()))

    async def publish(target):
        async with transaction(w.database.store, ctx) as unit:
            value = revise(publication, report=asdict(reference(target)))
            await publish_gate(unit, task, report.stage, value)

    for awaited in (
        "Clarify field .",
        "Please clarify field inspector.",
        "Clarify field objective.",
    ):
        field = revise(report, id=w.service.ids.new("suf"), awaited_input=[awaited])
        await _store(s, field)
        await publish(field)
        with pytest.raises(InvalidValue, match=unstructured):
            await prepare(field)
    await publish(report)
    assert (await prepare(report)).asked_digest == question.asked_digest

    # 56.2: the specification changed after the gate published its report.
    revised = revise(s.spec, revision=2, objective="Count the inspected parts.")
    await s.requirements.specifications.submit(w.request(), task, revised)
    with pytest.raises(StorageConflict, match=changed):
        await prepare(report)
    # 56.3: the gate was evaluated again; the earlier report is no longer current.
    later = await s.requirements.evaluate(w.request(), gate(w, task))
    assert later.decision == "awaiting_input" and later.id != report.id
    with pytest.raises(StorageConflict, match=changed):
        await prepare(report)
    # 95.1: the run's task still names the earlier specification.
    with pytest.raises(StorageConflict, match=specification):
        await prepare(later)
    assert not await rows(w, HumanStep)
    assert {r.id for r in await rows(w, SufficiencyReport)} >= {report.id, later.id}


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("clarification-refusals")
async def test_answer_requires_the_requester_and_the_open_question(world):
    """185.7: only the requester's own first command answers the question the run waits on."""
    from dataclasses import fields, replace

    from eaief.adapters.workflow.records import ref
    from eaief.kernel.canonical import digest
    from eaief.kernel.errors import MissingRecord, PolicyDenied
    from eaief.model import ClarifyTask, HumanStep, TaskSpecification
    from eaief.ports import transaction
    from eaief.services.policy.enforcement import Continuation
    from eaief.services.requirements.store import reference
    from tests.requirements.examples import meta, revise

    w = world
    s = await _scene(w)
    ctx, question = s.ctx, s.question
    command = ClarifyTask(
        **meta(w, "cmd"),
        task=reference(s.task),
        question=question.id,
        idempotency_key="reply",
        answer="First inspector.",
    )
    tenant = w.service.ids.new("ten")
    unavailable, closed = "Question unavailable.", "The question is no longer open."
    changed = "The active request has changed."
    # 117.1: a command in another tenant. 117.2: a command naming another tenant's task.
    with pytest.raises(MissingRecord, match=unavailable):
        await s.answers.answer(ctx, revise(command, tenant=tenant))
    with pytest.raises(MissingRecord, match=unavailable):
        await s.answers.answer(
            ctx, revise(command, task=asdict(replace(command.task, tenant=tenant)))
        )
    # 123.1: a workflow continuation acting for the requester.
    values = {f.name: getattr(ctx, f.name) for f in fields(ctx)}
    continuation = Continuation(**values, run_id=s.run.id, coordinator=s.service.principal)
    with pytest.raises(PolicyDenied):
        await s.answers.answer(continuation, command)
    # 123.2: a command created by another principal. 123.3: a later command revision.
    with pytest.raises(PolicyDenied):
        await s.answers.answer(ctx, revise(command, created_by=s.other.principal))
    with pytest.raises(PolicyDenied):
        await s.answers.answer(ctx, revise(command, revision=2))
    # 144.2: the command names another revision of the task than the question.
    later = asdict(replace(command.task, revision=command.task.revision + 1))
    with pytest.raises(StorageConflict, match=closed):
        await s.answers.answer(ctx, revise(command, task=later))

    async def answer(target, message):
        attempt = revise(command, id=w.service.ids.new("cmd"), question=target.id)
        with pytest.raises(StorageConflict, match=message):
            await s.answers.answer(ctx, attempt)

    # 144.1: a stored copy of the question that the run does not wait on.
    copy = revise(question, id=w.service.ids.new("hst"))
    await _store(s, copy)
    await answer(copy, closed)
    # 144.3, 144.4, 152.3: the run waits on a stored question of another kind, a closed
    # question or a question whose digest does not bind the current gate.
    variants = (
        (dict(kind="review"), closed),
        (dict(state="expired"), closed),
        (dict(asked_digest=digest(["another question"])), changed),
    )
    for change, message in variants:
        target = revise(question, id=w.service.ids.new("hst"), **change)
        await _store(s, target)
        original = await _move(s, waiting=asdict(ref(target)))
        await answer(target, message)
        await _move(s, waiting=asdict(original.waiting))
    # 152.1: the run names the task revision from before enrichment.
    async with transaction(w.database.store, ctx) as unit:
        repo = await unit.repository(Task)
        pending = await repo.get(original.task)
        assert pending.state == "waiting_human"
        # 152.2: the run names a waiting task revision with another specification.
        other = revise(
            pending,
            revision=pending.revision + 1,
            specification=asdict(replace(pending.specification, id=w.service.ids.new("spc"))),
        )
        await repo.append(other, pending.revision)
    for target in (reference(s.task), ref(other)):
        await _move(s, task=asdict(target))
        await answer(question, changed)
    await _move(s, task=asdict(original.task))
    assert not await rows(w, ClarifyTask)
    assert len(await rows(w, TaskSpecification)) == 1
    revised = await s.answers.answer(ctx, command)
    assert revised.fields.unpack() == {"inspector": command.answer} and revised.revision == 2
    assert [c.id for c in await rows(w, ClarifyTask)] == [command.id]
    assert len(await rows(w, HumanStep)) == 5


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("clarification-refusals")
async def test_closing_requires_the_suspended_clarification(world):
    """185.7: the clarify stage reads only this run's suspended clarification and its command."""
    from dataclasses import replace

    from eaief.adapters.workflow.records import ref
    from eaief.kernel.canonical import digest
    from eaief.kernel.errors import InvalidValue
    from eaief.model import ClarifyTask, HumanStep, IdempotencyEntry, TaskState
    from eaief.ports import transaction
    from eaief.ports.workflow import Step
    from eaief.ports.workflow_storage import workflow_data
    from eaief.services.requirements.store import reference
    from eaief.services.task_clarification import close_clarification
    from tests.requirements.examples import meta, revise

    w = world
    s = await _scene(w)
    question = s.question
    wrong = "The clarification is for another task."
    suspended = "Expected a suspended clarification."

    async def close(task=None, **run):
        async with transaction(w.database.store, s.service, write=False) as unit:
            head = await (await workflow_data(unit)).head(s.run)
            row = await (await unit.repository(WorkflowRun)).get(head)
            current = await (await unit.repository(Task)).get(row.task)
            step = Step(unit, s.service, revise(current, **(task or {})), revise(row, **run), 0)
            return await close_clarification(step)

    expired = await close()
    assert expired.state == TaskState.BLOCKED
    assert expired.outputs == ((reference(s.report), s.report.digest),)
    # 192.1: the task is not suspended. 192.2: the run waits on no question.
    with pytest.raises(InvalidValue, match=suspended):
        await close(task={"state": "enriching"})
    with pytest.raises(InvalidValue, match=suspended):
        await close(waiting=None)
    # 199.1-199.3: the run waits on a review, another run's or another task's question.
    variants = (
        dict(kind="review"),
        dict(run=asdict(replace(question.run, id=w.service.ids.new(WorkflowRun.prefix)))),
        dict(task=asdict(replace(question.task, id=w.service.ids.new("tsk")))),
    )
    for change in variants:
        target = revise(question, id=w.service.ids.new("hst"), **change)
        await _store(s, target)
        with pytest.raises(StorageConflict, match=wrong):
            await close(waiting=asdict(ref(target)))
    # 214: both bindings agree, but the bound command was never stored.
    absent = ClarifyTask(
        **meta(w, "cmd"),
        task=reference(s.task),
        question=question.id,
        idempotency_key="reply",
        answer="First inspector.",
    )
    fingerprint = digest(absent.model_dump(mode="json"))
    async with transaction(w.database.store, s.ctx) as unit:
        for operation, result in (
            ("workflow.clarification", reference(absent)),
            ("workflow.clarified", s.task.specification),
        ):
            await (await unit.idempotency(operation)).bind(
                IdempotencyEntry(key=question.id, fingerprint=fingerprint, result=result)
            )
    missing = "Missing clarification command."
    with pytest.raises(StorageConflict, match=missing):
        await close()
    assert not await rows(w, ClarifyTask)
    assert len(await rows(w, HumanStep)) == 4


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("bound-clarification")
@pytest.mark.parametrize("fault", ["ordinary", "answer", "author", "content", "spec-author"])
async def test_accepted_clarification_uses_the_specification_its_answer_produced(world, fault):
    """209.4.3 (L-1): the specification an accepted answer points to is the one it produced.

    Only a writer is faulted, as in the test above. ``answer`` (B2) and ``author`` (B5) bind both
    receipts to a stored command that is consistent in itself, with another answer or another
    author; ``content`` (B6) and ``spec-author`` store specification revision 2 with a value the
    requester did not give or under another author. ``ordinary`` is the positive control: the
    answer, its identical replay and the resume onto the answered specification.
    """
    import json
    from unittest.mock import patch

    from eaief.adapters.storage.coordination import RequestBindings
    from eaief.adapters.storage.records import RevisionRepository
    from eaief.kernel.canonical import digest
    from eaief.kernel.errors import EAIEFError
    from eaief.model import ClarifyTask, HumanStep, IdempotencyEntry, TaskSpecification
    from eaief.ports import transaction
    from eaief.services.requirements.store import reference
    from tests.requirements.examples import gate, meta, revise

    w = world
    s = await _scene(w)
    ctx, question = s.ctx, s.question
    command = ClarifyTask(
        **meta(w, "cmd"),
        task=reference(s.task),
        question=question.id,
        idempotency_key="reply",
        answer="First inspector.",
    )
    stored = None
    if fault in ("answer", "author"):
        change = (
            {"answer": "Second inspector."}
            if fault == "answer"
            else {"created_by": s.other.principal}
        )
        stored = revise(command, id=w.service.ids.new("cmd"), **change)
        await _store(s, stored)
    bind, append = RequestBindings.bind, RevisionRepository.append

    async def substitute(index, entry):
        if stored is not None and entry.key == question.id:
            result = reference(stored) if index.operation == "workflow.clarification" else None
            entry = IdempotencyEntry(
                key=entry.key,
                fingerprint=digest(stored.model_dump(mode="json")),
                result=result or entry.result,
            )
        await bind(index, entry)

    async def write(repo, record, expected_revision):
        if isinstance(record, TaskSpecification) and record.revision == 2:
            if fault == "content":
                record = revise(record, fields=record.fields.unpack() | {"inspector": "vacant"})
            elif fault == "spec-author":
                record = revise(record, created_by=s.other.principal)
        await append(repo, record, expected_revision)

    raw = {}
    with patch.object(RequestBindings, "bind", substitute):
        with patch.object(RevisionRepository, "append", write):
            replies = [await s.answers.answer(ctx, command)]
            if fault == "ordinary":
                replies.append(await s.answers.answer(ctx, command))
    raw["answer"] = [[r.id, r.revision, r.fields.unpack()] for r in replies]

    async def delivered():
        async with transaction(w.database.store, ctx, write=False) as unit:
            tasks = await (await unit.repository(Task)).history(s.task.id)
            specs = await (await unit.repository(TaskSpecification)).history(s.spec.id)
            return {
                "task": [t.state.value for t in tasks],
                "task_specification": tasks[-1].specification.revision,
                "outcome": tasks[-1].outcome,
                "delivery": tasks[-1].delivery is not None,
                "run": len(await (await unit.repository(WorkflowRun)).history(s.run.id)),
                "question": (await (await unit.repository(HumanStep)).history(question.id))[
                    -1
                ].state,
                "specifications": [
                    [p.revision, p.created_by == ctx.principal, p.fields and p.fields.unpack()]
                    for p in specs
                ],
                "checkpoints": len(await (await unit.repository(StageCheckpoint)).list()),
            }

    before = await delivered()
    restarted = engine(w, s.service, s.stages)
    try:
        lease = await restarted.acquire(s.run, "resumer")
        status = await restarted.resume(s.service, s.run, lease)
        raw["resume"] = {"returned": status.status, "problem": status.problem_code}
    except EAIEFError as exc:
        raw["resume"] = {"raised": type(exc).__name__, "message": str(exc)}
    after = await delivered()
    # Recorded, not asserted: a later sufficiency check reads the specification pointer that
    # the answer set (``task-specification``), not the task's own pointer.
    sufficiency = await s.requirements.evaluate(w.request(), gate(w, reference(s.task)))
    after["sufficiency"] = sufficiency.decision
    print("RAW-L1", fault, json.dumps({"raw": raw, "before": before, "after": after}))
    assert all(r == replies[0] for r in replies)
    assert replies[0].revision == 2
    assert replies[0].fields.unpack() == {"inspector": command.answer}
    assert after["outcome"] is None and not after["delivery"]
    if fault == "ordinary":
        assert raw["resume"] == {"returned": "running", "problem": None}
        assert after["task"][-1] == "enriching" and after["task_specification"] == 2
        assert after["question"] == "answered"
        assert after["specifications"][-1] == [2, True, {"inspector": command.answer}]
        return
    assert raw["resume"] == {
        "raised": "StorageConflict",
        "message": "The specification is not the one the answer produced.",
    }
    assert {k: after[k] for k in before} == before
    assert before["task"][-1] == "waiting_human" and before["task_specification"] == 1
    assert before["question"] == "open"
