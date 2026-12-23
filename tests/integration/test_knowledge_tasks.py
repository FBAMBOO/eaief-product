"""An open task that used a stopped item is re-evaluated before its next effect (229.31)."""

import json
from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief import Engine
from eaief import model as m
from eaief.kernel.canonical import digest
from eaief.kernel.errors import MissingRecord, StorageConflict, StorageWorkerUnavailable
from eaief.kernel.refs import Ref
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.source_storage import source_data
from eaief.services import task_runtime as tasks_module
from eaief.services.knowledge import KnowledgeUse, Propagation
from eaief.services.knowledge.records import ref
from eaief.services.sources import Ingestion, ingestion
from eaief.services.sources.objects import object_head
from eaief.services.task_knowledge import OUTSTANDING, UNSUPPORTED
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.catalog.examples import finding, witnesses
from tests.integration.test_knowledge_derived import support
from tests.integration.test_knowledge_notices import history
from tests.integration.test_knowledge_ordering import RULES, command, prepare
from tests.integration.test_knowledge_use import publish as promoted
from tests.oracles.workflow_history import ANALYSIS
from tests.requirements.examples import meta, source
from tests.workflow.action_checks import approve, resume
from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import OPTIONS, rows

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]
HELD = f"^{OUTSTANDING}$"


# The worker dies between the stop and the stage's checkpoint: a storage error leaves the stage
# without a checkpoint and its lease held, as a killed process would.
Crash = StorageWorkerUnavailable


def before(stage):
    return list(ANALYSIS[: ANALYSIS.index(stage)])


async def route(w, run):
    """Stage names in checkpoint order, with the iteration each ran at."""
    steps = [s for s in await rows(w, m.StageCheckpoint) if s.run.id == run.id]
    return sorted(steps, key=lambda s: s.sequence)


async def pending(w, task):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        return await (await knowledge_data(unit)).outstanding(task)


async def states(w, task):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        return [t.state for t in await (await unit.repository(m.Task)).history(task.id)]


async def effects(w, task):
    """The task's effect on the latest revision of every notice."""
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        notices = await (await unit.repository(m.InvalidationNotice)).list()
    latest = {}
    for n in notices:
        if n.revision >= latest.get(n.id, n).revision:
            latest[n.id] = n
    return [e.status for n in latest.values() for e in n.effects or () if e.target.id == task.id]


async def item(w, consumer):
    """Promote one item on a final witness and record its use by the consumer."""
    [(evidence, key), *_] = [(e, k) for e, k in await witnesses(w) if e.is_final]
    case = await prepare(w, evidence, key)
    active = await case.promote(await case.ready(), 2)
    admitted = await KnowledgeUse(w.service, RULES).use(
        w.request(), consumer, active.scope, "inspection"
    )
    assert admitted is not None and admitted.item == active
    assert not await pending(w, consumer)
    return case, active


async def used(w, ctx, engine, t, create, prompt, envelope):
    op = await engine.tasks.create(ctx, create, prompt, envelope, t.s)
    return (op, *await item(w, op.task))


async def revoke(w, case, active, kind=m.RevokeKnowledge):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        current = (await (await unit.repository(m.KnowledgeItem)).history(active.id))[-1]
    await case.service.execute(
        w.request(), command(w, w.ctx, kind, item=ref(current), reason="Withdrawn.")
    )


async def closed(w, task):
    """The notice pass records the task's re-evaluation, or its final state, on the notice."""
    await Propagation(w.service, RULES, (w.ctx,)).tick()
    return await effects(w, task)


@pytest.mark.case("knowledge-stop-reevaluates-open-task")
async def test_a_task_resumed_after_a_crash_is_reassessed_before_its_model_call(world, tmp_path):
    """A quarantine lands as RUN-13 starts and the worker dies. Resumed on a new engine, the
    enriching task takes no model call: RUN-13 sends it to RUN-05 on a new iteration. A revocation
    landing as that iteration reaches RUN-08 sends it back once more, again to a new iteration."""
    seen = []

    async def exercise(w, ctx, engine, t, action, create, prompt, envelope, sent):
        op, case, active = await used(w, ctx, engine, t, create, prompt, envelope)
        first = engine.tasks._drive

        async def crash(name, step):
            if name == "RUN-13":
                await revoke(w, case, active, m.QuarantineKnowledge)
                raise Crash()
            return await first(name, step)

        engine.tasks._drive = crash
        run = m.RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="run")
        with pytest.raises(Crash):
            await engine.tasks.run(ctx, run)
        # Raw: no checkpoint for RUN-13, the mark is stored with the notice, nothing was sent.
        assert [s.stage for s in await route(w, op.run)] == before("RUN-13")
        assert await pending(w, op.task) and await effects(w, op.task) == ["pending"]
        assert (await states(w, op.task))[-1] == "enriching" and not sent
        w.database.clock.advance(timedelta(seconds=OPTIONS["lease_seconds"] + 1))
        restarted = Engine(engine.config)
        second = restarted.tasks._drive
        met = []

        async def stop(name, step):
            if name == "RUN-08":
                met.append(await pending(w, op.task))
                if len(met) == 1:
                    await revoke(w, case, active)
                else:
                    raise Crash()
            return await second(name, step)

        restarted.tasks._drive = stop
        with pytest.raises(Crash):
            await restarted.tasks.run(ctx, run)
        # Delivered: each routed stage published only the way back, then RUN-05 ran again.
        steps = await route(w, op.run)
        returned = ["RUN-13", "RUN-05", "RUN-08", "RUN-05"]
        assert [s.stage for s in steps] == [*before("RUN-13"), *returned]
        assert [s.next_stage for s in steps[-4::2]] == ["RUN-05", "RUN-05"]
        assert met == [False, False] and not await pending(w, op.task) and not sent
        rounds = [s.iteration for s in steps if s.stage == "RUN-05"]
        assert rounds[0] < rounds[1] < rounds[2]
        assert steps[-2].iteration == rounds[1]
        # No self-edge: the task stayed enriching.
        history = await states(w, op.task)
        assert history[history.index("enriching") :] == ["enriching"]
        assert await closed(w, op.task) == ["done", "done"]
        seen.append(history)

    await embedded_analysis(world, "cancelled", tmp_path, interruption=exercise)
    assert seen


@pytest.mark.case("knowledge-stop-holds-call-and-delivery")
async def test_a_stop_holds_the_model_call_and_the_delivery_until_reassessment(world):
    """A stop landing inside a stage after its routing check meets the guard at the call's
    admission and in the release's own transaction. Settling the mark lets both through."""
    w = world
    t = await scene(w)
    case, active = await item(w, t.task)
    text = raw(part(t))
    observed = await observe(w, t.ctx, t.adapter, t.package, text)
    await revoke(w, case, active)
    assert await pending(w, t.task)
    # Raw: the second call is refused before it is sent; the release writes no delivery.
    with pytest.raises(StorageConflict, match=HELD):
        await observe(w, t.ctx, t.adapter, t.package, text)
    with pytest.raises(StorageConflict, match=HELD):
        await t.gate.release(w.request(), release(t, observed))
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert await (await delivery_data(unit)).head(t.task) is None
    # Delivered: once RUN-05's publication settles the mark (here directly), both pass.
    async with transaction(w.database.store, w.ctx) as unit:
        data = await knowledge_data(unit)
        assert await data.settle(t.task, await data.through(t.task)) == 1
    assert not await pending(w, t.task)
    again = await observe(w, t.ctx, t.adapter, t.package, text)
    _, row, _, _ = await publish(t, release(t, again))
    assert row.disposition == "released"


@pytest.mark.case("knowledge-derived-chain-gates")
async def test_a_stop_under_a_relied_item_holds_the_call_and_the_delivery_before_any_pass(world):
    """The task relied on the deepest of four levels; the root is revoked and no pass has run.
    No notice names the task yet, and both gates still hold it (245.4.5 b). After the pass
    the deepest level's notice names it; settling that lets both through."""
    w = world
    t = await scene(w)
    [(evidence, key), *_] = [(e, k) for e, k in await witnesses(w) if e.is_final]
    case = await prepare(w, evidence, key)
    levels = []
    for name in ("inspection", "survey", "summary", "digest"):
        deps = (ref(levels[-1]),) if levels else ()
        levels.append(await promoted(case, name, dependencies=deps))
    use = KnowledgeUse(w.service, RULES)
    assert await use.use(w.request(), t.task, levels[0].scope, "digest")
    text = raw(part(t))
    observed = await observe(w, t.ctx, t.adapter, t.package, text)
    await revoke(w, case, levels[0])
    # Raw: the stop's notice names the second level's users only; nothing names this task.
    assert not await pending(w, t.task)
    # Delivered: both gates walk the relied item's footing and refuse.
    with pytest.raises(StorageConflict, match=f"^{UNSUPPORTED}$"):
        await observe(w, t.ctx, t.adapter, t.package, text)
    with pytest.raises(StorageConflict, match=f"^{UNSUPPORTED}$"):
        await t.gate.release(w.request(), release(t, observed))
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert await (await delivery_data(unit)).head(t.task) is None
    await Propagation(w.service, RULES, (w.ctx,)).tick()
    with pytest.raises(StorageConflict, match=HELD):
        await observe(w, t.ctx, t.adapter, t.package, text)
    async with transaction(w.database.store, w.ctx) as unit:
        data = await knowledge_data(unit)
        assert await data.settle(t.task, await data.through(t.task)) == 1
    # The relied item is quarantined, so it no longer counts as relied on; the task proceeds.
    again = await observe(w, t.ctx, t.adapter, t.package, text)
    _, row, _, _ = await publish(t, release(t, again))
    assert row.disposition == "released"


@pytest.mark.case("knowledge-stop-final-task")
async def test_a_final_task_is_not_reopened(world, tmp_path):
    seen = []

    async def exercise(w, ctx, engine, t, action, create, prompt, envelope, sent):
        op, case, active = await used(w, ctx, engine, t, create, prompt, envelope)
        cancel = m.CancelTask(
            **meta(w, "cmd"), task=op.task, idempotency_key="withdraw", reason="Changed scope"
        )
        stopped = await engine.tasks.cancel(ctx, cancel)
        kept = (await states(w, op.task), [s.stage for s in await route(w, op.run)])
        await revoke(w, case, active)
        # Raw: the stop names the task; the pass closes its effect without moving it.
        assert await effects(w, op.task) == ["pending"]
        assert await closed(w, op.task) == ["done"]
        # Delivered: the task stays cancelled and running it changes nothing.
        run = m.RunTask(**meta(w, "cmd"), task=op.task, idempotency_key="run")
        assert await engine.tasks.run(ctx, run) == stopped
        assert (await states(w, op.task), [s.stage for s in await route(w, op.run)]) == kept
        assert kept[0][-1] == "cancelled" and not sent
        seen.append(kept)

    await embedded_analysis(world, "cancelled", tmp_path, interruption=exercise)
    assert seen


LOCATOR = "inspection.json"


async def witness(w, obj):
    """The latest witness captured from the object, at its latest revision."""
    found = [(e, k) for e, k in await witnesses(w) if e.is_final and e.object_ref.id == obj.id]
    return max(found, key=lambda pair: pair[0].object_ref.revision)


async def served(w, consumer, active):
    try:
        got = await KnowledgeUse(w.service, RULES).use(
            w.request(), consumer, active.scope, active.series
        )
    except MissingRecord as refusal:
        return str(refusal)
    return "none" if got is None else "served"


@pytest.mark.case("knowledge-source-quarantine-withdrawal")
@pytest.mark.parametrize("passed", ["before_release", "after_release"])
async def test_a_source_quarantine_of_an_accepted_object_is_a_withdrawal(
    world, monkeypatch, passed
):
    """An accepted locator is quarantined at the source (245.4.6). Packages holding it are
    invalidated, the loss is recorded and a notice issued in that commit; the task that relied
    on knowledge citing it is held, and the pass quarantines that knowledge and tells the task.
    Releasing the quarantine makes the object readable again and restores no knowledge item; a
    new item is proposed and reviewed. Knowledge on a sibling object stays served throughout.
    A pass that runs only after the release quarantines the old item and leaves the new one."""
    w = world
    t = await scene(w)
    src = t.sources["inspection"]
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        obj = (await object_head(await source_data(unit), src, LOCATOR)).object_ref
    other = await source(t.catalogue, {"sibling": finding(("crane",))}, ("crane",))
    t.catalogue.later()
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        sibling_obj = (await object_head(await source_data(unit), other, "sibling.json")).object_ref
    case = await prepare(w, *await witness(w, obj))
    active = await case.promote(await case.ready(), 2)
    sibling = await support(case, *await witness(w, sibling_obj))
    kept = await sibling.promote(await sibling.ready("survey"), 2)
    assert await served(w, t.task, active) == "served"
    assert await served(w, w.target("task", "tsk"), kept) == "served"
    text = raw(part(t))
    observed = await observe(w, t.ctx, t.adapter, t.package, text)

    # The policy no longer admits the source's classification: the next capture of the accepted
    # locator is quarantined. Restoring it lets the administrator release the quarantine.
    levels = ingestion._levels

    async def refused(unit, decision, record):
        return frozenset()

    monkeypatch.setattr(ingestion, "_levels", refused)
    records = (await t.catalogue.sources.read(w.request(), src)).configuration.unpack()["records"]
    revised = json.loads(records[LOCATOR]) | {"conclusion": "Y"}
    src = await t.catalogue.sources.configure(
        w.request(), src, m.JsonObject({"records": {LOCATOR: json.dumps(revised)}}), {}
    )
    intake = Ingestion(t.catalogue.sources)
    snapshot = (await intake.run(w.request(), src)).snapshot
    assert (await intake.quarantine(w.request(), src, snapshot, LOCATOR)).reason == "classification"
    # Raw: in the quarantine's commit the package is invalidated, the loss recorded and a notice
    # issued; the knowledge item is still active and no notice names the task yet.
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await knowledge_data(unit)
        assert [c for _, c in await data.stops(0, 10)] == [obj]
        invalid = await (await unit.security()).get(
            "context-invalidated", digest(asdict(context_ref(t.package)))
        )
        notices = await (await unit.repository(m.InvalidationNotice)).list()
    assert invalid is not None and invalid.unpack()["reason"] == "withdrawn"
    assert [(n.cause, n.reason) for n in notices] == [(obj, "withdrawn")]
    assert (await history(w, active))[-1].state == "active" and not await pending(w, t.task)
    # Delivered: the item is refused (its witness check refuses first, as before this change),
    # the task held at the call and at the delivery, and the sibling served.
    assert await served(w, w.target("task", "tsk"), active) == "Witness unavailable."
    with pytest.raises(MissingRecord, match=r"^Context unavailable\.$"):
        await observe(w, t.ctx, t.adapter, t.package, text)
    with pytest.raises(StorageConflict, match=f"^{UNSUPPORTED}$"):
        await t.gate.release(w.request(), release(t, observed))
    assert await served(w, w.target("task", "tsk"), kept) == "served"

    async def tick():
        applied = await Propagation(w.service, RULES, (w.ctx,)).tick()
        assert applied.quarantined == {w.ctx.tenant: 1} and not applied.failed
        assert (await history(w, active))[-1].state == "quarantined"
        assert await pending(w, t.task)
        assert await served(w, w.target("task", "tsk"), kept) == "served"

    if passed == "before_release":
        await tick()

    # Released: the object is readable again at a new revision; the item stays quarantined.
    monkeypatch.setattr(ingestion, "_levels", levels)
    assert await intake.release(w.request(), src, snapshot, LOCATOR)
    back = await intake.read(w.request(), src, LOCATOR)
    assert back.id == obj.id and back.revision > obj.revision + 1
    if passed == "before_release":
        assert (await history(w, active))[-1].state == "quarantined"
        assert await served(w, w.target("task", "tsk"), active) == "none"
    # A new item on the readmitted object is proposed, reviewed and served.
    while await t.catalogue.derive(src):
        pass
    t.catalogue.later()
    renewed = await support(case, *await witness(w, obj))
    # Before the pass the old item still holds its slot, so the new one takes another series.
    series = "inspection" if passed == "before_release" else "reinspection"
    fresh = await renewed.promote(await renewed.ready(series), 2)
    assert fresh.id != active.id
    if passed == "after_release":
        await tick()
    assert (await history(w, fresh))[-1].state == "active"
    assert await served(w, w.target("task", "tsk"), fresh) == "served"
    assert await served(w, w.target("task", "tsk"), kept) == "served"


async def current(w, consumer, series="inspection"):
    """Promote one item on a usable final witness at its latest revision and record its use."""
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        found = [e for e in await (await unit.repository(m.Evidence)).list() if e.is_final]
    latest = {}
    for e in found:
        if e.revision >= latest.get(e.id, e).revision:
            latest[e.id] = e
    # Some scenes hold witnesses that a later correction or retraction made unusable.
    for evidence in latest.values():
        key = Ref("evidence", evidence.id, evidence.revision, evidence.tenant)
        case = await prepare(w, evidence, key)
        try:
            active = await case.promote(await case.ready(series), 2)
        except MissingRecord:
            continue
        break
    else:
        raise AssertionError("No usable witness in this scene.")
    admitted = await KnowledgeUse(w.service, RULES).use(w.request(), consumer, active.scope, series)
    assert admitted is not None and admitted.item == active
    return case, active


@pytest.mark.case("knowledge-stop-at-submission")
@pytest.mark.parametrize("stopped", ["used", "sibling"])
async def test_a_stop_at_submission_refuses_the_queue_and_returns_the_task_to_reassessment(
    world, tmp_path, stopped
):
    """A stop on the item the task used lands inside RUN-16, after its routing check: the queue's
    own check refuses the submission (task_actions, 229.31) and RUN-17 returns the executing task
    to RUN-05 rather than blocking it. Control: a stop on an item only another consumer used lets
    the submission through."""
    seen = []

    async def exercise(w, ctx, tasks, op, command, s, sent):
        case, active = await current(w, op.task)
        other_case, other = await current(w, w.target("task", "tsk"), "survey")
        await tasks.run(ctx, command)
        await approve(w, s)
        queue = s.broker.queue
        calls = []

        async def intercept(caller, request, *, check):
            if not calls:
                if stopped == "used":
                    await revoke(w, case, active)
                else:
                    await revoke(w, other_case, other)
                calls.append(await pending(w, op.task))
            row = await queue(caller, request, check=check)
            calls.append(row.state)
            return row

        s.broker.queue = intercept
        await tasks.resume(ctx, resume(w, op))
        trail = [(x.stage, x.next_stage) for x in await route(w, op.run)]
        settle = trail.index(("RUN-16", "RUN-17")) + 1
        executions = await rows(w, m.Execution)
        state = (await tasks.read(ctx, op.task)).task.state
        if stopped == "used":
            # Raw: the mark was pending when the queue's check ran; nothing was queued.
            assert calls == [True] and not executions
            # Delivered: RUN-17 sent the executing task back to RUN-05, which settled the mark;
            # the next model call came after that reassessment and the task waits for a ballot.
            assert trail[settle] == ("RUN-17", "RUN-05")
            assert [x for x, _ in trail[settle + 1 :]] == [
                *ANALYSIS[4:8],
                "RUN-13",
                "RUN-14",
                "RUN-15",
            ]
            assert not await pending(w, op.task)
            assert state == "awaiting_approval" and len(sent) == 2
        else:
            assert calls == [False, "queued"] and len(executions) == 1
            assert trail[settle] == ("RUN-17", "RUN-18") and state == "completed"
        seen.append(stopped)

    await embedded_analysis(world, "action-approved", tmp_path, exercise=exercise)
    assert seen


@pytest.mark.case("knowledge-stop-while-waiting-for-a-person")
async def test_a_task_waiting_for_a_person_is_reassessed_before_its_model_call(
    world, tmp_path, monkeypatch
):
    """RUN-12 (245.4.8): the task waits for a clarification, the item it used is revoked, and
    the person answers. RUN-12 closes the clarification before its own routing check, but the
    answer carries a new specification, so the run returns to RUN-05, which settles the mark
    before RUN-13 and the model call. The waiting_human way back is not reached: the
    clarification's own return to RUN-05 comes first."""
    met = []
    held = {}
    drive = tasks_module.Tasks._drive

    async def watched(self, name, step):
        if name in ("RUN-13", "RUN-18") and "op" in held:
            met.append((name, await pending(world, held["op"].task)))
        return await drive(self, name, step)

    monkeypatch.setattr(tasks_module.Tasks, "_drive", watched)

    async def created(w, ctx, engine, op):
        case, active = await current(w, op.task)
        held["op"] = op
        clarify = engine.tasks.clarify

        async def answered(caller, command):
            assert (await engine.tasks.read(caller, op.task)).task.state == "waiting_human"
            await revoke(w, case, active)
            held["pending"] = await pending(w, op.task)
            return await clarify(caller, command)

        engine.tasks.clarify = answered

    await embedded_analysis(world, "s2-clarify", tmp_path, created=created)
    op = held["op"]
    # Raw: the mark was pending when the person answered.
    assert held["pending"] is True
    trail = [(x.stage, x.iteration, x.next_stage) for x in await route(world, op.run)]
    closed_at = trail.index(("RUN-12", 0, "RUN-05"))
    # Delivered: RUN-05 ran again directly after the clarification; RUN-13 and the model call
    # at RUN-18 met no pending mark, and one model call was made.
    assert trail[closed_at + 1][:2] == ("RUN-05", 1)
    assert met == [("RUN-13", False), ("RUN-18", False)]
    assert not await pending(world, op.task)
    assert len(await rows(world, m.ModelObservation)) == 1
