"""A stored review decision must match the question and the reviewer's recorded command.

Moved whole from ``test_workflow_authority.py`` into the ``workflow-reviews`` part (ruling 205.3).
"""

from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.model import StageCheckpoint, Task, WorkflowRun
from tests.policy.examples import permit
from tests.workflow.examples import drive, engine, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("bound-human-review")
@pytest.mark.parametrize(
    "difference",
    [
        "step",
        "delivery",
        "digest",
        "decision",
        "decision-deadline",
        "reverse",
        "reason",
        "other-command",
        "question",
        "task",
        "target",
        "target-digest",
        "author",
        "eligibility",
        "fingerprint",
        "absent",
        "adverse",
        "policy",
        "historical",
        "receipt-target",
        "receipt-lost",
        "unindexed",
    ],
)
async def test_review_matches_the_recorded_command(world, monkeypatch, difference):
    """Verify the stored decision against the question and the reviewer's command."""
    from eaief.model import (
        DecideReview,
        HumanStep,
        OriginalPrompt,
        RequestEnvelope,
        TaskState,
    )
    from eaief.ports import transaction
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_review import Reviews, close_review
    from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
    from tests.acceptance.test_verification_witnesses import observe
    from tests.integration.test_workflow_processes import validation
    from tests.requirements.examples import meta
    from tests.workflow.review import historical_release, record_review, result_of_read

    w = world
    t = await scene(w)
    service, reviewer = await setup(w)
    ctx = w.request()
    text = raw(part(t, value="Invalid" if difference == "adverse" else "X"))
    destinations = {t.ctx.destinations[t.adapter].resource.id: "restricted"}
    await w.install(permit("*"), destinations=destinations)
    observation = await observe(w, t.ctx, t.adapter, t.package, text)
    await w.install(
        permit("*"),
        permit("delivery.disposition", id="review", obligations=["escalate"]),
        destinations=destinations,
    )
    target, row, _, _ = await publish(t, release(t, observation))
    assert row.disposition == "escalated" and row.delivered_answer is None
    prompt = OriginalPrompt(**meta(w, "prm"), text="Read the stored inspection.")
    envelope = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        trace_id=ctx.trace_id,
        control_mode=ctx.control_mode,
    )
    task = Task(
        **(meta(w, "tsk") | {"id": t.task.id}),
        request=reference(envelope),
        specification=reference(t.s),
        state=TaskState.RECEIVED,
    )
    async with transaction(w.database.store, ctx) as unit:
        for item in (prompt, envelope, task):
            await (await unit.repository(type(item))).append(item, 0)

    async def wait(step):
        return Advance(human=question)

    async def published(step):
        return await historical_release(step, address)

    historical = difference in {"historical", "receipt-target", "receipt-lost"}
    finish = published if historical else close_review
    stages = (*validation()[:-1], Stage("RUN-20", "1", wait), Stage("RUN-21", "1", finish))
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "review")).run
    reviews = Reviews(local.access, t.gate.reader)
    question = await reviews.prepare(reviewer, run, t.task, target, row.digest, 120)
    for _ in range(len(stages) - 1):
        await drive(local, ctx, run)
    release_requested = difference in {
        "reverse",
        "policy",
        "receipt-target",
        "receipt-lost",
        "unindexed",
    }
    command = DecideReview(
        **(meta(w, "cmd") | {"created_by": reviewer.principal}),
        task=t.task,
        step=reference(question),
        delivery=target,
        delivery_digest=row.digest,
        decision="release" if release_requested else "withhold",
        reason="Release this inspection."
        if release_requested
        else "Do not release this inspection.",
        idempotency_key="review",
    )

    address = await record_review(w, reviews, reviewer, question, command, difference)
    if difference in {"unindexed", "receipt-lost"}:
        with pytest.raises(StorageConflict, match="still suspended"):
            await local.acquire(run, "resumer")
        w.database.clock.advance(timedelta(seconds=120))

    async def history():
        async with transaction(w.database.store, ctx, write=False) as unit:
            return (
                await (await unit.repository(Task)).history(task.id),
                await (await unit.repository(WorkflowRun)).history(run.id),
                await (await unit.repository(HumanStep)).history(question.id),
                sorted(m.id for m in await (await unit.repository(StageCheckpoint)).list()),
            )

    lease = await local.acquire(run, "resumer")
    before = await history()
    assert before[0][-1].state == "validating" and before[2][-1].state == "open"
    refused = False
    try:
        await local.resume(service, run, lease)
    except StorageConflict:
        refused = True
    after = await history()
    current = after[0][-1]
    ordinary = await t.gate.reader.read(ctx, t.task, target)
    assert ordinary.delivered_answer is None
    result = await result_of_read(reviews, ctx, address, text)
    if historical:
        assert current.outcome == "released_by_review" and current.review == address
        assert await result_of_read(reviews, reviewer, address, text) == ("missing", 0)
        assert result == ("conflict", 0), result
        return
    if difference == "policy":
        assert current.outcome == "released_by_review" and result == ("revealed", 1)
        return
    if difference == "unindexed":
        assert current.outcome == "review_expired" and after[2][-1].state == "expired"
        assert result == ("missing", 0)
        return

    replay = None
    if difference == "decision":
        try:
            replay = (await reviews.decide(reviewer, command)).decision
        except StorageConflict:
            replay = "conflict"
    assert refused and after == before and result == ("missing", 0), (
        replay,
        current.state.value,
        current.outcome,
        current.delivery == target,
        after[2][-1].state,
        len(after[3]) - len(before[3]),
        result,
    )
    if difference == "decision":
        assert replay == "conflict"
        ended = await local.cancel(ctx, run, "Withdraw the review")
        assert ended.status == "cancelled"
    elif difference == "decision-deadline":
        w.database.clock.advance(before[1][-1].deadline - w.database.clock.now())
        ended = await drive(local, service, run)
        assert ended.status == "failed" and ended.problem_code == "operation-timeout"
    else:
        return
    final = (await history())[0][-1]
    assert final.state.value == ended.status
    assert final.transition_reason == ("cancellation" if difference == "decision" else "deadline")
    assert final.delivery is None and final.outcome is None
    assert await local.query(ctx, run) == ended
    assert (await t.gate.reader.read(ctx, t.task, target)).delivered_answer is None
    assert await result_of_read(reviews, ctx, address, text) == ("missing", 0)


async def _prepared_review(w):
    """Build the escalated delivery, run and published review step used above (185.7 survey)."""
    from types import SimpleNamespace

    from eaief.model import DecideReview, OriginalPrompt, RequestEnvelope, TaskState
    from eaief.ports import transaction
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_review import Reviews, close_review
    from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
    from tests.acceptance.test_verification_witnesses import observe
    from tests.integration.test_workflow_processes import validation
    from tests.requirements.examples import meta

    t = await scene(w)
    service, reviewer = await setup(w)
    ctx = w.request()
    text = raw(part(t, value="X"))
    destinations = {t.ctx.destinations[t.adapter].resource.id: "restricted"}
    await w.install(permit("*"), destinations=destinations)
    observation = await observe(w, t.ctx, t.adapter, t.package, text)
    rules = (permit("*"), permit("delivery.disposition", id="review", obligations=["escalate"]))
    await w.install(*rules, destinations=destinations)
    target, row, _, _ = await publish(t, release(t, observation))
    assert row.disposition == "escalated" and row.delivered_answer is None
    prompt = OriginalPrompt(**meta(w, "prm"), text="Read the stored inspection.")
    envelope = RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        trace_id=ctx.trace_id,
        control_mode=ctx.control_mode,
    )
    task = Task(
        **(meta(w, "tsk") | {"id": t.task.id}),
        request=reference(envelope),
        specification=reference(t.s),
        state=TaskState.RECEIVED,
    )
    async with transaction(w.database.store, ctx) as unit:
        for item in (prompt, envelope, task):
            await (await unit.repository(type(item))).append(item, 0)

    async def wait(step):
        return Advance(human=question)

    stages = (*validation()[:-1], Stage("RUN-20", "1", wait), Stage("RUN-21", "1", close_review))
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "review")).run
    reviews = Reviews(local.access, t.gate.reader)
    question = await reviews.prepare(reviewer, run, t.task, target, row.digest, 120)
    for _ in range(len(stages) - 1):
        await drive(local, ctx, run)

    async def policy(*extra):
        await w.install(*rules, *extra, destinations=destinations)

    def command(**fields):
        values = dict(
            task=t.task,
            step=reference(question),
            delivery=target,
            delivery_digest=row.digest,
            decision="release",
            reason="Release this inspection.",
            idempotency_key="review",
        )
        return DecideReview(
            **(meta(w, "cmd") | {"created_by": reviewer.principal} | values | fields)
        )

    return SimpleNamespace(
        t=t,
        service=service,
        reviewer=reviewer,
        ctx=ctx,
        text=text,
        target=target,
        row=row,
        run=run,
        local=local,
        reviews=reviews,
        question=question,
        destinations=destinations,
        policy=policy,
        command=command,
    )


@contextmanager
def _calls(reviews):
    """Count policy evaluations and delivery reads without changing either."""
    seen = {"enforce": 0, "read": 0}
    enforce, read = reviews.policy.enforce, reviews.reader.read

    async def evaluated(*args, **kw):
        seen["enforce"] += 1
        return await enforce(*args, **kw)

    async def opened(*args, **kw):
        seen["read"] += 1
        return await read(*args, **kw)

    with (
        patch.object(reviews.policy, "enforce", evaluated),
        patch.object(reviews.reader, "read", opened),
    ):
        yield seen


async def _refused(reviews, error, message, call, *args, evaluations=None, reads=0):
    with _calls(reviews) as seen, pytest.raises(error, match=message):
        await call(*args)
    assert seen["read"] == reads, seen
    if evaluations is not None:
        assert seen["enforce"] == evaluations, seen


async def _review_records(w, question):
    from eaief.model import DecideReview, ReviewDecision
    from eaief.ports import transaction

    async with transaction(w.database.store, w.ctx, write=False) as unit:
        return (
            await (await unit.repository(DecideReview)).list(),
            await (await unit.repository(ReviewDecision)).list(),
            await (await unit.idempotency("workflow.review")).lookup(question.id),
        )


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("review-refusal-survey")
async def test_review_refuses_unbound_reviewers_steps_and_commands(world):
    """185.7: each review refusal is reached alone, and the unaltered review still releases."""
    from copy import copy
    from dataclasses import asdict, fields, replace

    from eaief.kernel.canonical import digest
    from eaief.kernel.context import RequestContext
    from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied
    from eaief.kernel.refs import Ref
    from eaief.model import HumanStep, TaskState
    from eaief.model.policy import reference as permit_ref
    from eaief.ports import transaction
    from eaief.ports.workflow import Step
    from eaief.ports.workflow_storage import workflow_data
    from eaief.services.policy.enforcement import Continuation
    from eaief.services.requirements.store import reference
    from eaief.services.task_review import Reviews, close_review
    from tests.requirements.examples import revise

    w = world
    s = await _prepared_review(w)
    reviews, reviewer, question, target, t = s.reviews, s.reviewer, s.question, s.target, s.t
    denied = "not authorised"
    asked = reference(question)
    other_tenant = w.service.ids.new("ten")
    other_task = w.target("task", "tsk")
    other_target = w.target(prefix="dlv")
    second = w.target(prefix="pri")
    await w.identity.create_principal(w.request(), second, "Second reviewer")
    peer = replace(w.request(), principal=second.id)

    # 104.1: the reviewer must share the workflow store.
    moved = copy(s.local.access)
    moved.store = object()
    with pytest.raises(InvalidValue, match="Review must use the workflow store"):
        Reviews(moved, t.gate.reader)
    assert Reviews(s.local.access, t.gate.reader).policy.store is s.local.access.store

    # 159.1 and 159.2: a lifetime must be a positive integer.
    for lifetime in (1.5, True, 0, -1):
        with pytest.raises(InvalidValue, match="A review requires a positive lifetime"):
            await reviews.prepare(reviewer, s.run, t.task, target, s.row.digest, lifetime)

    # 123.1-123.3 refuse before any policy evaluation; 132.2 and 132.1 (for 166.1 and
    # 166.2) refuse before any content read.
    carried = Continuation(
        **{f.name: getattr(reviewer, f.name) for f in fields(RequestContext)},
        run_id=s.run.id,
        coordinator=s.service.principal,
    )
    for actor, task, delivery, evaluations in (
        (replace(reviewer, tenant=other_tenant), t.task, target, 0),
        (reviewer, t.task, replace(target, tenant=other_tenant), 0),
        (carried, t.task, target, 0),
        (reviewer, other_task, target, None),
        (s.ctx, t.task, target, None),
    ):
        await _refused(
            reviews,
            PolicyDenied,
            denied,
            reviews.prepare,
            actor,
            s.run,
            task,
            delivery,
            s.row.digest,
            120,
            evaluations=evaluations,
        )

    # 216.1, 140.1-140.3 and 231.1-231.4 refuse before content; 252.1 before any record.
    await _refused(
        reviews,
        MissingRecord,
        r"^Review unavailable\.$",
        reviews.read,
        reviewer,
        replace(asked, tenant=other_tenant),
        evaluations=0,
    )
    await _refused(reviews, PolicyDenied, denied, reviews.read, peer, asked)
    for change in (
        {"delivery": other_target},
        {"task": replace(t.task, revision=2)},
    ):
        command = s.command(**change)
        await _refused(reviews, PolicyDenied, denied, reviews.decide, reviewer, command)
    for change in (
        {"tenant": other_tenant},
        {"step": replace(asked, tenant=other_tenant)},
        {"created_by": s.ctx.principal},
        {"revision": 2},
    ):
        command = s.command(**change)
        await _refused(
            reviews,
            InvalidValue,
            "Supply an author-bound review command",
            reviews.decide,
            reviewer,
            command,
            evaluations=0,
        )
    command = s.command(delivery_digest=digest(["another delivery"]))
    await _refused(
        reviews,
        StorageConflict,
        "The decision does not match the question",
        reviews.decide,
        reviewer,
        command,
        reads=1,
    )
    assert await _review_records(w, question) == ((), (), None)

    # 203.4 needs a stored refusal for this reviewer; 143.2 a raw view without the context.
    await s.policy({"id": "hold", "effect": "forbid", "action": "review.decide"})
    with pytest.raises(PolicyDenied) as refusal:
        await reviews.policy.enforce(reviewer, "review.decide", target, bind_identity=True)
    refusal_ref = Ref("policy_decision", refusal.value.decision, 1, w.ctx.tenant)
    await s.policy({"id": "hide", "effect": "forbid", "action": "context.read"})
    await _refused(reviews, PolicyDenied, denied, reviews.read, reviewer, asked, reads=1)
    await s.policy()

    # 203.1-203.5, 211.1, 211.2 and 211.4: each altered step differs in one respect only.
    async def decided(actor, action="review.decide", resource=target):
        return await reviews.policy.enforce(actor, action, resource, bind_identity=True)

    own = await decided(reviewer)
    peer_permit = await decided(peer)
    owner_permit = await decided(s.ctx)
    elsewhere = await decided(reviewer, resource=other_target)
    reading = await decided(reviewer, action="delivery.read")
    cases = (
        (peer, peer_permit, {}, PolicyDenied, denied),
        (reviewer, own, {"eligibility": asdict(permit_ref(reading))}, PolicyDenied, denied),
        (reviewer, own, {"eligibility": asdict(permit_ref(elsewhere))}, PolicyDenied, denied),
        (reviewer, own, {"eligibility": asdict(refusal_ref)}, PolicyDenied, denied),
        (
            s.ctx,
            owner_permit,
            {"eligibility": asdict(permit_ref(owner_permit))},
            PolicyDenied,
            denied,
        ),
        (reviewer, own, {"kind": "approval"}, StorageConflict, "no open review"),
        (reviewer, own, {"state": "expired"}, StorageConflict, "no open review"),
        (reviewer, own, {"task": asdict(other_task)}, StorageConflict, "no open review"),
    )
    for actor, granted, change, error, message in cases:
        step = revise(question, **change) if change else question
        assert reference(step) == asked
        async with transaction(w.database.store, actor, write=False) as unit:
            with pytest.raises(error, match=message):
                await reviews._open(unit, actor, step, granted)
    async with transaction(w.database.store, reviewer, write=False) as unit:
        assert await reviews._open(unit, reviewer, question, own) is None

    # 315.1, 315.2 and 318.1-318.3: the closing stage needs this run's waiting review.
    async with transaction(w.database.store, s.ctx) as unit:
        position = await (await unit.repository(WorkflowRun)).get(
            await (await workflow_data(unit)).head(s.run)
        )
        current = await (await unit.repository(Task)).get(position.task)
        assert position.waiting == asked and current.state == TaskState.VALIDATING

        def at(run=position, task=current):
            return Step(unit, s.service, task, run, 1)

        expired = await close_review(at())
        assert expired.outcome == "review_expired" and expired.delivery == target
        with pytest.raises(InvalidValue, match="Expected a review during validation"):
            await close_review(at(run=revise(position, waiting=None)))
        with pytest.raises(InvalidValue, match="Expected a review during validation"):
            await close_review(at(task=revise(current, state=TaskState.PLANNING.value)))
        for change in (
            {"kind": "approval"},
            {"task": asdict(other_task)},
            {"run": asdict(replace(s.run, id=w.service.ids.new("wfr")))},
        ):
            other = revise(question, id=w.service.ids.new("hst"), **change)
            await (await unit.repository(HumanStep)).append(other, 0)
            with pytest.raises(InvalidValue, match="Invalid review target"):
                await close_review(at(run=revise(position, waiting=asdict(reference(other)))))

    # Positive control: the designated reviewer reads, decides and the requester reads.
    with _calls(reviews) as seen:
        view = await reviews.read(reviewer, asked)
    assert view.raw_answer == s.text and seen["read"] == 1
    assert await _review_records(w, question) == ((), (), None)
    decision = await reviews.decide(reviewer, s.command())
    assert decision.decision == "release"
    await s.local.resume(s.service, s.run, await s.local.acquire(s.run, "resumer"))
    address = reference(decision)
    released = await reviews.released(s.ctx, address)
    assert released.original.raw_answer == s.text and released.reviewer == reviewer.principal

    # 211.3: a closed review cannot be read again by its reviewer.
    await _refused(
        reviews,
        StorageConflict,
        "There is no open review for this delivery",
        reviews.read,
        reviewer,
        asked,
        reads=1,
    )

    # 305.1 and 305.2: the requester needs the raw answer, and its context, to read a release.
    for rule in (
        {"id": "hide", "effect": "forbid", "action": "delivery.raw.read"},
        {"id": "hide", "effect": "forbid", "action": "context.read"},
    ):
        await s.policy(rule)
        with pytest.raises(MissingRecord, match=r"^No review release\.$"):
            await reviews.released(s.ctx, address)
    await s.policy()
    assert (await reviews.released(s.ctx, address)).original.raw_answer == s.text

    # 301.3: the released task names another review; 301.4: it names this review but no
    # longer reports its release. The untampered read above is the positive control.
    other_review = Ref("other_registered", w.service.ids.new("rvd"), 1, w.ctx.tenant)
    for change in (
        {"review": asdict(other_review)},
        {"review": asdict(address), "outcome": "withheld_by_review"},
    ):
        async with transaction(w.database.store, s.ctx) as unit:
            runs, tasks = await unit.repository(WorkflowRun), await unit.repository(Task)
            position = await runs.get(await (await workflow_data(unit)).head(s.run))
            current = await tasks.get(position.task)
            assert current.outcome == "released_by_review"
            changed = revise(current, revision=current.revision + 1, **change)
            await tasks.append(changed, current.revision)
            later = revise(
                position, revision=position.revision + 1, task=asdict(reference(changed))
            )
            await runs.append(later, position.revision)
            await (await workflow_data(unit)).track(later, None)
        with pytest.raises(MissingRecord, match=r"^No review release\.$"):
            await reviews.released(s.ctx, address)


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("review-release-superseded")
async def test_superseded_release_is_refused_before_the_raw_read(world):
    """210.6.1 (L-2): supersession is checked before the raw read and its policy decision."""
    from eaief.model import PolicyDecision
    from eaief.services.requirements.store import reference
    from tests.acceptance.test_verification_delivery import part, publish, raw, release
    from tests.acceptance.test_verification_witnesses import observe
    from tests.workflow.examples import rows

    w = world
    s = await _prepared_review(w)
    t = s.t
    decision = await s.reviews.decide(s.reviewer, s.command())
    await s.local.resume(s.service, s.run, await s.local.acquire(s.run, "resumer"))
    address = reference(decision)
    # Positive control: the current escalation is released after one raw read.
    with _calls(s.reviews) as seen:
        released = await s.reviews.released(s.ctx, address)
    assert released.original.raw_answer == s.text and seen["read"] == 1

    await w.install(permit("*"), destinations=s.destinations)
    observation = await observe(w, t.ctx, t.adapter, t.package, raw(part(t, value="X")))
    newer, _, _, _ = await publish(t, release(t, observation))
    assert newer.id == s.target.id and newer.revision == s.target.revision + 1
    await s.policy()
    decisions = len(await rows(w, PolicyDecision))
    with _calls(s.reviews) as seen, pytest.raises(StorageConflict) as refused:
        await s.reviews.released(s.ctx, address)
    print("RAW-L2", {"read": seen["read"], "error": str(refused.value)})
    assert str(refused.value) == "This delivery has been superseded."
    assert seen["read"] == 0
    assert len(await rows(w, PolicyDecision)) == decisions


@pytest.mark.ac("WP13-A5")
@pytest.mark.case("review-refusal-survey")
async def test_review_requires_its_stored_evidence_and_escalation(world):
    """185.7: a decision without its command and a delivery that is not an escalation."""
    from eaief.kernel.errors import InvalidValue
    from eaief.ports import transaction
    from eaief.services.task_review import escalation
    from tests.acceptance.test_verification_delivery import part, publish, raw, release
    from tests.acceptance.test_verification_witnesses import observe
    from tests.workflow.review import record_review

    w = world
    s = await _prepared_review(w)
    t = s.t
    command = s.command(decision="withhold", reason="Do not release this inspection.")
    await record_review(w, s.reviews, s.reviewer, s.question, command, "absent")

    # 67: the stored decision's command is missing, on replay and when the stage closes.
    with pytest.raises(StorageConflict, match=r"^Missing review evidence\.$"):
        await s.reviews.decide(s.reviewer, command)
    lease = await s.local.acquire(s.run, "resumer")
    with pytest.raises(StorageConflict, match=r"^Missing review evidence\.$"):
        await s.local.resume(s.service, s.run, lease)
    async with transaction(w.database.store, s.ctx, write=False) as unit:
        current = await (await unit.repository(Task)).get(
            (await (await unit.repository(WorkflowRun)).history(s.run.id))[-1].task
        )
        assert current.state == "validating" and current.outcome is None

        # Positive control, then 48.1: another task cannot claim this delivery. The head
        # check (45.1) refuses first; the stored row always names its indexed task.
        assert await escalation(unit, t.task, s.target, s.row.digest) == s.row
        with pytest.raises(StorageConflict, match="This delivery has been superseded"):
            await escalation(unit, w.target("task", "tsk"), s.target, s.row.digest)

    # 48.2: a current delivery that was released, not escalated.
    await w.install(permit("*"), destinations=s.destinations)
    observation = await observe(w, t.ctx, t.adapter, t.package, raw(part(t, value="X")))
    newer, row, _, _ = await publish(t, release(t, observation))
    assert row.disposition != "escalated"
    async with transaction(w.database.store, s.ctx, write=False) as unit:
        with pytest.raises(InvalidValue, match="Review requires an unchanged escalated delivery"):
            await escalation(unit, t.task, newer, row.digest)
