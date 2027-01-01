"""An open task that used a stopped item is re-evaluated before its next effect (229.31)."""

import json
from dataclasses import asdict, replace
from datetime import timedelta

import anyio
import pytest

from eaief import Engine
from eaief import model as m
from eaief.kernel.canonical import digest
from eaief.kernel.errors import (
    ConfigurationError,
    MissingRecord,
    StorageConflict,
    StorageWorkerUnavailable,
)
from eaief.kernel.refs import Ref
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.ports.source_storage import source_data
from eaief.services.knowledge import KnowledgeUse, NoticeSettings, Propagation
from eaief.services.knowledge.records import ref
from eaief.services.sources import Ingestion, ingestion
from eaief.services.sources.objects import object_head
from eaief.services.task_knowledge import OUTSTANDING, UNSUPPORTED
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.catalog.examples import finding, witnesses
from tests.integration.test_knowledge_derived import support
from tests.integration.test_knowledge_notices import APPLY, entries, history, refusing
from tests.integration.test_knowledge_ordering import RULES, command, prepare
from tests.integration.test_knowledge_use import publish as promoted
from tests.oracles.workflow_history import ANALYSIS
from tests.policy.examples import permit
from tests.requirements.examples import meta, source
from tests.storage.shutdown import until_loop_end
from tests.workflow.active_knowledge import in_use, parents
from tests.workflow.embedded import embedded_analysis
from tests.workflow.examples import OPTIONS, rows

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]
closing = pytest.fixture(until_loop_end)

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
    await Propagation(w.service, (w.ctx,)).tick()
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
    await Propagation(w.service, (w.ctx,)).tick()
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


async def close_between_passes(serving):
    """Close a serving engine while its notice pass holds no connection. The engine's own loop
    says so: it has left the pass before, and the next one waits here instead of starting."""
    outside = anyio.Event()

    async def held():
        outside.set()
        await anyio.sleep_forever()

    serving.tasks.notices.tick = held
    await outside.wait()
    await serving.close()


@pytest.mark.case("knowledge-pass-served")
async def test_a_serving_engine_runs_the_notice_pass_on_its_own_interval(world, tmp_path):
    """The production caller of the pass (251.4). Nobody calls `tick`: a serving engine applies a
    loss that was waiting, and one that lands later, under its coordinator, while its recovery
    sweep hangs. Closing ends it quietly; a failure of the pass is raised as it is. Control:
    before the engine serves, the item is where the loss left it."""
    seen = []

    async def exercise(w, ctx, engine, t, action, create, prompt, envelope, sent):
        config = replace(engine.config, notices=NoticeSettings(interval_seconds=0.1))
        stranger = replace(ctx, tenant=w.service.ids.new("ten"))
        for contexts in ((stranger,), (*engine.tasks.access.coordinators, stranger)):
            with pytest.raises(ConfigurationError, match="one notice context per served tenant"):
                Engine(replace(config, notice_contexts=contexts))
        pairs = []
        for name in ("first", "second"):
            case, base = await in_use(w, w.target("task", "tsk"), name + " base")
            _, item = await in_use(w, w.target("task", "tsk"), name, dependencies=(ref(base),))
            pairs.append((case, base, item))
        [(case, base, first), (_, second_base, second)] = pairs
        serving = Engine(config)
        sweeping = anyio.Event()

        async def hang(holder, *, sweep):
            sweeping.set()
            await anyio.sleep_forever()

        serving.tasks.workflow.tick = hang

        async def quarantined(active):
            while (await history(w, active))[-1].state != "quarantined":
                await anyio.sleep(0.1)

        await revoke(w, case, base)
        assert (await history(w, first))[-1].state == "active"
        with anyio.fail_after(30):
            async with anyio.create_task_group() as group:
                group.start_soon(serving.tasks.serve)
                await sweeping.wait()
                await quarantined(first)
                assert (await history(w, second))[-1].state == "active"
                await revoke(w, case, second_base)
                await quarantined(second)
                await close_between_passes(serving)
        moved = (await history(w, first))[-1]
        assert moved.created_by == serving.tasks.notices.contexts[0].principal
        failing = Engine(config)

        async def broken():
            raise RuntimeError("Injected.")

        failing.tasks.workflow.tick = hang
        failing.tasks.notices.tick = broken
        with pytest.raises(RuntimeError, match="Injected"):
            await failing.tasks.serve()
        seen.append(moved)

    await embedded_analysis(world, "cancelled", tmp_path, interruption=exercise)
    assert seen


@pytest.mark.case("knowledge-pass-served")
async def test_a_refused_notice_pass_is_reported_to_the_operator(closing, world, tmp_path):
    """303.2 R2. Policy permits everything but the pass. The task that used the lost item hears of
    the loss at once; the one that used an item resting on it does not, until the pass may run.
    Each refusal in the audit reaches the operator once, naming the action and the principal.
    Control: with the permit the pass does its work and reports nothing more. The engine closes
    while the pass is in the store, and the statement ends only with the event loop (#23)."""
    seen = []

    async def exercise(w, ctx, engine, t, action, create, prompt, envelope, sent):
        reports = []

        class Operator:
            async def log(self, context, point):
                reports.append((context.tenant, point.name, point.attributes.unpack()))

        w.service.telemetry = Operator()
        direct, indirect = (w.target("task", "tsk") for _ in range(2))
        case, base = await in_use(w, direct, "base")
        _, item = await in_use(w, indirect, "resting", dependencies=(ref(base),))
        await w.install(*refusing())
        await revoke(w, case, base)
        serving = Engine(replace(engine.config, notices=NoticeSettings(interval_seconds=0.05)))
        ticks, tick = [], serving.tasks.notices.tick

        async def counted():
            ticks.append(await tick())
            return ticks[-1]

        async def refused():
            return [e for e in await entries(w, APPLY) if e["outcome"] == "deny"]

        async def idle(holder, *, sweep):
            await anyio.sleep_forever()

        serving.tasks.notices.tick, serving.tasks.workflow.tick = counted, idle
        with anyio.fail_after(30):
            async with anyio.create_task_group() as group:
                group.start_soon(serving.tasks.serve)
                while len(ticks) < 5:
                    await anyio.sleep(0.05)
                # Two attempts at once, then the pass waits: the clock of the scene stands still.
                [keeper] = serving.tasks.notices.contexts
                about = {"action": APPLY, "principal": keeper.principal}
                said = (w.ctx.tenant, "eaief.knowledge.notice.refused", about)
                assert reports == [said] * 2 and len(await refused()) == 2
                assert await pending(w, direct) and not await pending(w, indirect)
                assert (await history(w, item))[-1].state == "active"
                await w.install(permit("*"))
                while not await pending(w, indirect):
                    await anyio.sleep(0.05)
                assert (await history(w, item))[-1].state == "quarantined"
                await closing.during_notice(serving, w.database)
        assert reports == [said] * 2
        seen.append(said)

    await embedded_analysis(world, "cancelled", tmp_path, interruption=exercise)
    assert seen and closing.sentinel is not None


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
    on knowledge citing it is named and held from that commit (249.5), and the pass quarantines
    that knowledge without telling the task again.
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
    # issued that names the task; the knowledge item itself is still active.
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        data = await knowledge_data(unit)
        assert [c for _, c in await data.stops(0, 10)] == [obj]
        invalid = await (await unit.security()).get(
            "context-invalidated", digest(asdict(context_ref(t.package)))
        )
        notices = await (await unit.repository(m.InvalidationNotice)).list()
    assert invalid is not None and invalid.unpack()["reason"] == "withdrawn"
    assert [(n.cause, n.reason) for n in notices] == [(obj, "withdrawn")]
    assert (await history(w, active))[-1].state == "active"
    assert await pending(w, t.task) and await effects(w, t.task) == ["pending"]
    # Delivered: the item is refused (its witness check refuses first, as before this change),
    # the task held at the call and at the delivery, and the sibling served.
    assert await served(w, w.target("task", "tsk"), active) == "Witness unavailable."
    with pytest.raises(MissingRecord, match=r"^Context unavailable\.$"):
        await observe(w, t.ctx, t.adapter, t.package, text)
    with pytest.raises(StorageConflict, match=HELD):
        await t.gate.release(w.request(), release(t, observed))
    assert await served(w, w.target("task", "tsk"), kept) == "served"

    async def tick():
        applied = await Propagation(w.service, (w.ctx,)).tick()
        assert applied.quarantined == {w.ctx.tenant: 1} and not applied.failed
        assert (await history(w, active))[-1].state == "quarantined"
        assert await pending(w, t.task)
        # Told once: the item's own notice names the task for its lineage, already done.
        assert sorted(await effects(w, t.task)) == ["done", "pending"]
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


@pytest.mark.case("knowledge-active-item-fixture")
async def test_a_directly_activated_item_stands_like_a_promoted_one(world):
    """Control for the scenes that activate an item without its three votes: beside an item
    promoted by the product on the same witness, it has the same content, state and lineage, its
    use is admitted on the same witness, and its stop marks its consumer and no other."""
    w = world
    await scene(w)
    facts = {}
    for name, make in (("promoted", current), ("direct", in_use)):
        consumer, other = w.target("task", "tsk"), w.target("task", "tsk")
        case, active = await make(w, consumer, name)
        await in_use(w, other, name + " elsewhere")
        assert (await history(w, active))[-1] == active
        async with transaction(w.database.store, w.ctx, write=False) as unit:
            slot = await (await knowledge_data(unit)).active(active.scope, name)
        assert slot == ref(active)
        lineage = await parents(w, active)
        assert active.claim in lineage
        fields = active.model_dump(
            mode="json",
            include={"evidence", "dependencies", "scope", "knowledge_class", "state"},
        )
        await revoke(w, case, active)
        facts[name] = (
            fields,
            lineage - {active.claim},
            (await history(w, active))[-1].state,
            await pending(w, consumer),
            await pending(w, other),
            await served(w, consumer, active),
        )
    assert facts["direct"] == facts["promoted"]
    assert facts["direct"][2:] == ("revoked", True, False, "none")
