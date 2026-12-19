"""A stored review decision must match the question and the reviewer's recorded command.

Moved whole from ``test_workflow_authority.py`` into the ``workflow-reviews`` part (ruling 205.3).
"""

from datetime import timedelta

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.model import StageCheckpoint, Task, WorkflowRun
from tests.policy.examples import permit
from tests.workflow.examples import drive, engine, setup

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP13-A3")]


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
