"""A delivery that relied on a stopped item is flagged, and a reviewer closes the flag (229.32)."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from eaief import model as m
from eaief.kernel.errors import PolicyDenied, StorageConflict
from eaief.kernel.refs import Ref
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import KnowledgeFlags
from eaief.services.knowledge.records import ref
from eaief.services.verification.read import FlagView
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.integration.test_knowledge_reviews import audit
from tests.integration.test_knowledge_tasks import HELD, item, pending, revoke
from tests.policy.examples import permit
from tests.requirements.examples import meta

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


async def stored(w, *versions):
    """The stored delivery rows, wire included, and the notices naming each version."""
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await delivery_data(unit)
        rows = [(await data.get(v)).model_dump_json() for v in versions]
        notices = await (await unit.repository(m.InvalidationNotice)).list()
    named = [[e for n in notices for e in n.effects or () if e.target == v] for v in versions]
    return rows, named


async def views(t, *versions):
    w = t.w
    return [await t.gate.reader.read(w.request(), t.task, v, raw=True) for v in versions]


async def version(t, text):
    w = t.w
    return await publish(t, release(t, await observe(w, t.ctx, t.adapter, t.package, text)))


@pytest.mark.case("knowledge-stop-flags-delivery")
async def test_a_delivery_that_relied_on_a_stopped_item_is_flagged_and_closed(world):
    w = world
    t = await scene(w)
    text = raw(part(t))
    case, active = await item(w, t.task)
    second, row, _, _ = await version(t, text)
    assert row.disposition == "released"
    kept, _ = await stored(w, second)
    [seen] = await views(t, second)
    assert seen.flags == () and seen.raw_answer == text

    await revoke(w, case, active)
    # Raw: the stop names the version that relied on the item, flagged in its own transaction.
    rows, named = await stored(w, second)
    assert rows == kept
    assert [[(e.operation, e.status) for e in n] for n in named] == [[("flag", "done")]]
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        [(_, flag)] = await (await knowledge_data(unit)).flagged(second)
    # Delivered: both readers see the flag with the stop's reason; the answers are unchanged.
    [flagged] = await views(t, second)
    opened = FlagView(flag, "open", "Withdrawn.")
    assert flagged.flags == (opened,) and replace(flagged, flags=()) == seen
    plain = await t.gate.reader.read(w.request(), t.task, second)
    assert plain.flags == (opened,) and plain.delivered_answer == seen.delivered_answer

    flags = KnowledgeFlags(w.service)
    [listed] = await flags.list(w.request(), "open")
    assert (listed.target, listed.status, listed.outcome) == (second, "open", None)
    stale = Ref(flag.kind, flag.id, 2, flag.tenant)
    close = closing(w, flag, "flag")
    # Closing is a governed action of its own: a reviewer without it is refused, and nothing moves.
    await w.install(
        permit("*"), {"id": "no-close", "action": "knowledge.flag.close", "effect": "forbid"}
    )
    with pytest.raises(PolicyDenied):
        await flags.close(w.request(), close)
    assert [f.status for f in await flags.list(w.request(), "open")] == ["open"]
    await w.install(permit("*"))
    with pytest.raises(StorageConflict):
        await flags.close(w.request(), closing(w, stale, "stale"))
    closed = await flags.close(w.request(), close)
    assert await flags.close(w.request(), close) == closed
    with pytest.raises(StorageConflict):
        await flags.close(w.request(), closing(w, flag, "again"))
    assert await flags.list(w.request(), "open") == ()
    [done] = await flags.list(w.request(), "closed")
    assert (done.revision, done.status, done.outcome) == (2, "closed", close.outcome)
    [record] = [r for r in await audit(w, "knowledge.flag.close") if "closed" in r]
    assert record["outcome"] == close.outcome and record["target"]["id"] == second.id
    # Closing records the review only: the item stays revoked, the task's notice stays pending
    # and the delivery is as it was.
    assert (await views(t, second))[0].flags == (FlagView(closed, "closed", "Withdrawn."),)
    assert (await stored(w, second))[0] == kept
    assert await pending(w, t.task)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        rows = await (await unit.repository(m.KnowledgeItem)).history(active.id)
    assert rows[-1].state == "revoked"


def closing(w, flag, key):
    return m.CloseKnowledgeFlag(
        **meta(w, "cmd"), idempotency_key=key, flag=flag, outcome="Re-checked: still correct."
    )


@pytest.mark.case("knowledge-stop-withheld-lineage")
async def test_only_versions_after_the_use_are_named_and_a_withheld_one_is_not_flagged(world):
    """A version released before the task used the item does not rest on it. A withheld result
    was never delivered: the stop names it for its lineage, opens no flag, and its raw answer
    stays behind the same read guard."""
    w = world
    t = await scene(w)
    first, _, _, _ = await version(t, raw(part(t)))
    case, active = await item(w, t.task)
    mixed = raw(part(t), part(t, value="different"))
    held, row, _, _ = await version(t, mixed)
    assert row.disposition == "withheld" and row.raw_answer == mixed and held.revision == 2
    kept, _ = await stored(w, first, held)
    seen = await views(t, first, held)
    await revoke(w, case, active)
    rows, named = await stored(w, first, held)
    assert rows == kept
    assert [[(e.operation, e.status) for e in n] for n in named] == [[], [("lineage", "done")]]
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await knowledge_data(unit)
        assert await data.marks(first) == await data.marks(held) == ()
    assert await views(t, first, held) == seen and [v.flags for v in seen] == [(), ()]
    plain = await t.gate.reader.read(w.request(), t.task, held)
    assert (plain.delivered_answer, plain.flags) == (None, ())
    assert not hasattr(plain, "raw_answer")
    assert await KnowledgeFlags(w.service).list(w.request(), "open") == ()


@pytest.mark.case("knowledge-flag-reason-hidden")
async def test_a_reader_without_complete_access_sees_the_flag_but_not_its_reason(world):
    """The stop's reason is free text: a reader who cannot see every dependency of the delivery
    sees the flag with the public code only (verification/read.py). Control: a reader with
    complete access sees the reason."""
    w = world
    t = await scene(w)
    text = raw(part(t))
    case, active = await item(w, t.task)
    second, row, _, _ = await version(t, text)
    await revoke(w, case, active)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        [(_, flag)] = await (await knowledge_data(unit)).flagged(second)
    full = await t.gate.reader.read(w.request(), t.task, second)
    assert full.flags == (FlagView(flag, "open", "Withdrawn."),)
    assert full.delivered_answer == text
    # The same reader without context access: the dependencies can no longer all be shown.
    await w.install(permit("*"), {"id": "no-context", "action": "context.read", "effect": "forbid"})
    hidden = await t.gate.reader.read(w.request(), t.task, second)
    assert hidden.flags == (FlagView(flag, "open", "knowledge_notice"),)
    assert hidden.reasons == (row.disposition,) and hidden.delivered_answer is None
    # Raw: the notice keeps its reason.
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        stored_flag = (await (await unit.repository(m.KnowledgeFlag)).history(flag.id))[-1]
        notice = await (await unit.repository(m.InvalidationNotice)).get(stored_flag.notice)
    assert notice.reason == "Withdrawn."


@pytest.mark.case("knowledge-relied-active-only")
async def test_a_use_made_before_a_stop_does_not_link_a_later_delivery(world):
    """The task used two items; one is revoked and the task re-evaluated. The release that
    follows records only the item still active as relied on (verification/gate.py). Control:
    the active item is linked to the delivery."""
    w = world
    t = await scene(w)
    case, stopped = await item(w, t.task)
    kept = await second_item(w, t.task)
    await revoke(w, case, stopped)
    async with transaction(w.database.store, w.ctx) as unit:
        data = await knowledge_data(unit)
        assert await data.settle(t.task, await data.through(t.task)) == 1
    target, row, _, _ = await version(t, raw(part(t)))
    assert row.disposition == "released"
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await knowledge_data(unit)
        stopped_users = await data.dependants(ref(stopped))
        kept_users = await data.dependants(ref(kept))
    # Raw: the revoked revision names the task only; the active one names task and delivery.
    assert target not in stopped_users and t.task in stopped_users
    assert target in kept_users and t.task in kept_users
    # Delivered: the version carries no flag and reads unchanged.
    [seen] = await views(t, target)
    assert seen.flags == () and seen.raw_answer == row.raw_answer


async def second_item(w, consumer):
    """A second active item, on another series of the same witness, used by the consumer."""
    from eaief.services.knowledge import KnowledgeUse
    from tests.catalog.examples import witnesses
    from tests.integration.test_knowledge_ordering import prepare
    from tests.integration.test_knowledge_tasks import RULES

    [(evidence, key), *_] = [(e, k) for e, k in await witnesses(w) if e.is_final]
    case = await prepare(w, evidence, key)
    active = await case.promote(await case.ready("survey"), 2)
    assert await KnowledgeUse(w.service, RULES).use(w.request(), consumer, active.scope, "survey")
    return active


async def reviewed(w):
    """An escalated delivery that relied on an active item, with the reviewer's question open
    (the harness of test_workflow_reviews)."""
    from eaief.ports.workflow import Advance, Stage
    from eaief.services.requirements.store import reference
    from eaief.services.task_review import Reviews, close_review
    from tests.integration.test_workflow_processes import validation
    from tests.workflow.examples import drive, engine, setup

    t = await scene(w)
    service, reviewer = await setup(w)
    ctx = w.request()
    destinations = {t.ctx.destinations[t.adapter].resource.id: "restricted"}
    await w.install(permit("*"), destinations=destinations)
    case, active = await item(w, t.task)
    observation = await observe(w, t.ctx, t.adapter, t.package, raw(part(t)))
    await w.install(
        permit("*"),
        permit("delivery.disposition", id="review", obligations=["escalate"]),
        destinations=destinations,
    )
    target, row, _, _ = await publish(t, release(t, observation))
    assert row.disposition == "escalated" and row.delivered_answer is None
    prompt = m.OriginalPrompt(**meta(w, "prm"), text="Read the stored inspection.")
    envelope = m.RequestEnvelope(
        **meta(w, "req"),
        prompt=reference(prompt),
        principal=ctx.principal,
        purpose=ctx.purpose,
        trace_id=ctx.trace_id,
        control_mode=ctx.control_mode,
    )
    task = m.Task(
        **(meta(w, "tsk") | {"id": t.task.id}),
        request=reference(envelope),
        specification=reference(t.s),
        state=m.TaskState.RECEIVED,
    )
    async with transaction(w.database.store, ctx) as unit:
        for record in (prompt, envelope, task):
            await (await unit.repository(type(record))).append(record, 0)
    asked = {}

    async def wait(step):
        return Advance(human=asked["question"])

    stages = (*validation()[:-1], Stage("RUN-20", "1", wait), Stage("RUN-21", "1", close_review))
    local = engine(w, service, stages)
    run = (await local.start(ctx, task, "review")).run
    reviews = Reviews(local.access, t.gate.reader)
    question = await reviews.prepare(reviewer, run, t.task, target, row.digest, 120)
    asked["question"] = question
    for _ in range(len(stages) - 1):
        await drive(local, ctx, run)

    def decide(decision, key):
        return m.DecideReview(
            **(meta(w, "cmd") | {"created_by": reviewer.principal}),
            task=t.task,
            step=reference(question),
            delivery=target,
            delivery_digest=row.digest,
            decision=decision,
            reason="Release this inspection." if decision == "release" else "Do not release.",
            idempotency_key=key,
        )

    async def finish():
        lease = await local.acquire(run, "resumer")
        await local.resume(service, run, lease)
        async with transaction(w.database.store, ctx, write=False) as unit:
            return (await (await unit.repository(m.Task)).history(task.id))[-1]

    return SimpleNamespace(
        t=t,
        case=case,
        active=active,
        target=target,
        reviews=reviews,
        reviewer=reviewer,
        decide=decide,
        finish=finish,
    )


@pytest.mark.case("knowledge-stop-holds-review-release")
async def test_a_stop_holds_a_reviewer_release_until_reassessment(world):
    """A stop on the item the task used, landing while the reviewer's question is open, refuses
    the reviewer's release in its own transaction (task_review.py). Settling the mark lets the
    same release through."""
    w = world
    r = await reviewed(w)
    await revoke(w, r.case, r.active)
    assert await pending(w, r.t.task)
    with pytest.raises(StorageConflict, match=HELD):
        await r.reviews.decide(r.reviewer, r.decide("release", "held"))
    # Raw: no decision was stored.
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert await (await unit.repository(m.ReviewDecision)).list() == ()
    async with transaction(w.database.store, w.ctx) as unit:
        data = await knowledge_data(unit)
        assert await data.settle(r.t.task, await data.through(r.t.task)) == 1
    accepted = await r.reviews.decide(r.reviewer, r.decide("release", "settled"))
    assert accepted.decision == "release"
    assert (await r.finish()).outcome == "released_by_review"


@pytest.mark.case("knowledge-stop-flags-released-escalation")
@pytest.mark.parametrize("decision", ["release", "withhold"])
async def test_a_stop_flags_an_escalation_only_once_a_reviewer_released_it(world, decision):
    """An escalated delivery a reviewer released was delivered: a later stop on the item it relied
    on opens a flag (flags.py). Control: an escalation the reviewer withheld was never delivered;
    the stop names it for its lineage and opens no flag."""
    w = world
    r = await reviewed(w)
    await r.reviews.decide(r.reviewer, r.decide(decision, "decided"))
    final = await r.finish()
    assert (final.outcome == "released_by_review") == (decision == "release")
    await revoke(w, r.case, r.active)
    _, named = await stored(w, r.target)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        flagged = await (await knowledge_data(unit)).flagged(r.target)
    if decision == "release":
        assert [[(e.operation, e.status) for e in n] for n in named] == [[("flag", "done")]]
        assert len(flagged) == 1
        reread = await r.t.gate.reader.read(w.request(), r.t.task, r.target)
        assert [f.status for f in reread.flags] == ["open"]
    else:
        assert [[(e.operation, e.status) for e in n] for n in named] == [[("lineage", "done")]]
        assert flagged == ()
