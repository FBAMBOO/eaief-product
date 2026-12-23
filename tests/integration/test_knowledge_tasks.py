"""An open task that used a stopped item is re-evaluated before its next effect (229.31)."""

from datetime import timedelta

import pytest

from eaief import Engine
from eaief import model as m
from eaief.kernel.errors import StorageConflict, StorageWorkerUnavailable
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import KnowledgeUse, Propagation
from eaief.services.knowledge.records import ref
from eaief.services.task_knowledge import OUTSTANDING, UNSUPPORTED
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.catalog.examples import witnesses
from tests.integration.test_knowledge_ordering import RULES, command, prepare
from tests.integration.test_knowledge_use import publish as promoted
from tests.oracles.workflow_history import ANALYSIS
from tests.requirements.examples import meta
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
