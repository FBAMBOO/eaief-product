"""Notices name every recorded dependant, and a use is ordered against a stop (229.27, 229.28).

The pass that applies them handles each one on its own: a failing one is recorded, tried again at
growing distances and holds back no other (251.3).
"""

import asyncio
import json
from dataclasses import asdict
from datetime import timedelta

import pytest
from sqlalchemy import select

from eaief import model as m
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import Knowledge, KnowledgeUse, Propagation
from eaief.services.knowledge import lifecycle as lifecycle_module
from eaief.services.knowledge import propagation as propagation_module
from eaief.services.knowledge import use as use_module
from eaief.services.knowledge.records import ref
from eaief.services.policy import Enforcement
from eaief.services.task_knowledge import UNSUPPORTED, require_current
from tests.catalog.examples import Workshop, finding
from tests.integration.test_knowledge_ordering import RULES, command
from tests.integration.test_knowledge_ordering import case as case
from tests.integration.test_knowledge_use import engine, publish, users
from tests.policy.examples import make_world, permit
from tests.requirements.examples import revise, source
from tests.workflow.active_knowledge import in_use, unreadable

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


async def notices(w, cause):
    async with transaction(w.database.store, w.ctx, False) as unit:
        rows = await (await unit.repository(m.InvalidationNotice)).list()
    return [r for r in rows if r.cause.id == cause.id and r.revision == 1]


def check(notice, expected):
    """The notice names every expected dependant and the store shows what it does to each."""
    assert set(expected) <= set(notice.affected)
    assert len(set(notice.affected)) == len(notice.affected)
    assert {e.target for e in notice.effects} == set(notice.affected)
    assert {e.operation for e in notice.effects} <= {"invalidate", "flag"}


@pytest.mark.case("knowledge-notice-dependants")
async def test_each_stop_writes_one_notice_naming_every_recorded_dependant(case):
    w = case.w
    use = KnowledgeUse(w.service, RULES)
    task, other = w.target("task", "tsk"), w.target("task", "tsk")
    parent = await publish(case)
    scope = parent.scope
    child = await publish(case, "derived", dependencies=(ref(parent),))
    assert await use.use(w.request(), task, scope, "inspection")
    assert await use.use(w.request(), other, scope, "derived")
    derived = set(await users(w, ref(parent))) - {task}
    assert ref(child) in derived
    # Supersession: one notice in the publishing transaction, naming the use and the derived item.
    successor = await case.ready()
    await case.promote(successor, 2, replaces=ref(parent))
    [superseded] = await notices(w, ref(parent))
    check(superseded, {task, *derived})
    assert superseded.reason == "Review completed."
    # A later stop of the superseded revision still reaches what rested on the earlier one.
    latest = (await history(w, parent))[-1]
    await case.service.execute(
        w.request(), command(w, w.ctx, m.RevokeKnowledge, item=ref(latest), reason="Withdrawn.")
    )
    first, second = await notices(w, ref(parent))
    assert first == superseded and second.reason == "Withdrawn."
    check(second, {task, *derived})
    # Quarantine of the derived item names its own use, once, and nothing of the parent's.
    await case.service.execute(
        w.request(),
        command(w, w.ctx, m.QuarantineKnowledge, item=ref(child), reason="Under investigation."),
    )
    [quarantined] = await notices(w, ref(child))
    check(quarantined, {other})
    assert task not in quarantined.affected
    # Every use attempted after the commit is refused; the unrelated successor stays served.
    assert await use.use(w.request(), task, scope, "derived") is None
    assert (await use.use(w.request(), task, scope, "inspection")).item.id == successor.id


async def history(w, item):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await (await unit.repository(m.KnowledgeItem)).history(item.id)


def pause(monkeypatch, module, name):
    """Hold the caller inside its writer just after the named step until released."""
    entered, release = asyncio.Event(), asyncio.Event()
    original = getattr(module, name)

    async def held(*args, **kw):
        result = await original(*args, **kw)
        entered.set()
        await release.wait()
        return result

    monkeypatch.setattr(module, name, held)
    return entered, release


def announce(monkeypatch, store):
    """Signal just before this store opens a transaction, before any lock is acquired.

    PostgreSQL readers take the tenant lock shared, so they wait for a writer as well.
    """
    asked = asyncio.Event()
    begin = store.begin

    async def announced(context, write=True):
        asked.set()
        return await begin(context, write)

    monkeypatch.setattr(store, "begin", announced)
    return asked


@pytest.mark.case("knowledge-use-overlap")
@pytest.mark.parametrize("order", ["use-first", "revoke-first"])
async def test_a_use_and_a_revocation_that_overlap_miss_neither_outcome(case, monkeypatch, order):
    w = case.w
    task, control = w.target("task", "tsk"), w.target("task", "tsk")
    item = await publish(case)
    unrelated = await publish(case, "other")
    connection = await engine(w.database)
    try:
        store = SQLStore(connection, w.database.clock)
        use = KnowledgeUse(
            Enforcement(store, w.database.clock, lambda: BuiltinEngine(w.database.clock)), RULES
        )
        revoke = command(w, w.ctx, m.RevokeKnowledge, item=ref(item), reason="Withdrawn.")
        if order == "use-first":
            # The use holds its writer after every check; the revocation then asks for one.
            entered, release = pause(monkeypatch, use_module, "admit")
            using = asyncio.create_task(use.use(w.request(), task, item.scope, "inspection"))
            await entered.wait()
            asked = announce(monkeypatch, w.database.store)
            revoking = asyncio.create_task(case.service.execute(w.request(), revoke))
            await asked.wait()
            release.set()
            served = await using
            await revoking
            assert served.item == item
            # The use committed first, so its edge is in the revocation's enumeration.
            [notice] = await notices(w, ref(item))
            check(notice, {task})
        else:
            # The revocation holds its writer after its stop and notice; the use then asks for a
            # transaction to read the slot.
            entered, release = pause(monkeypatch, lifecycle_module, "issue")
            revoking = asyncio.create_task(case.service.execute(w.request(), revoke))
            await entered.wait()
            asked = announce(monkeypatch, store)
            using = asyncio.create_task(use.use(w.request(), task, item.scope, "inspection"))
            await asked.wait()
            release.set()
            await revoking
            if w.database.name == "sqlite":
                # SQLite readers see the last commit, which still names the item in the slot.
                # The use is admitted only in its own writer, after the stop: it is refused.
                with pytest.raises(MissingRecord, match="not active"):
                    await using
            else:
                # PostgreSQL readers wait for the writer, so the slot read already sees the stop.
                assert await using is None
            [notice] = await notices(w, ref(item))
            assert task not in notice.affected
            assert await users(w, ref(item)) == ()
        # Every later use is refused; an unrelated item stays served on both engines.
        monkeypatch.undo()
        assert await use.use(w.request(), control, item.scope, "inspection") is None
        assert (await use.use(w.request(), control, item.scope, "other")).item == unrelated
        assert (
            await KnowledgeUse(w.service, RULES).use(w.request(), control, item.scope, "other")
        ).item == unrelated
    finally:
        await connection.dispose()


APPLY = "knowledge.notice.apply"


async def revoke(w, held, item):
    stop = command(w, w.ctx, m.RevokeKnowledge, item=ref(item), reason="Withdrawn.")
    await held.service.execute(w.request(), stop)


async def bench(w, *subjects):
    """One usable witness per subject, for items the pass has to move."""
    workshop = await Workshop(w).install()
    await source(workshop, {n: finding((n,)) for n in subjects}, subjects)
    workshop.later()


def refusing(target=None):
    """A policy that refuses the pass everywhere, or on one target only."""
    rule = {"id": "refuse-pass", "effect": "forbid", "action": APPLY}
    if target is not None:
        rule["when"] = [{"attribute": "resource.id", "op": "equals", "value": target.id}]
    return permit("*"), rule


async def entries(w, action=None):
    """Every audit entry of the tenant, or the pass's own under one action name."""
    async with transaction(w.database.store, w.ctx, False) as unit:
        wires = await unit.scope.db.scalars(
            select(audit_entries.c.wire).filter_by(tenant=w.ctx.tenant)
        )
        rows = [json.loads(wire) for wire in wires]
    return [r for r in rows if action is None or r["action"] == action]


async def latest(w, *items):
    return [(await history(w, item))[-1].state for item in items]


async def quiet(w, keeper, times=3):
    """Further ticks change nothing and write nothing."""
    before = await entries(w)
    for _ in range(times):
        applied = await keeper.tick()
        assert not applied.failed and not any(applied.quarantined.values())
    assert await entries(w) == before
    return applied


@pytest.mark.case("knowledge-pass-refused-cause")
async def test_a_cause_the_pass_may_not_handle_holds_back_nothing_and_stops_filling_the_audit(
    world,
):
    """Q3 and note 1 of 251.3. Policy refuses the pass on one lost cause. The later stop, a
    notice and another tenant are handled in the same tick. The refused one is tried again at
    once, then ever more rarely: ticks in between write nothing, and a day of ticks every half
    hour adds a bounded number of attempts. Lifting the refusal makes it due at the next tick."""
    w = world
    other = await make_world(w.database)
    await bench(w, "anvil", "bench", "crane", "drill")
    await bench(other, "anvil")
    task = w.target("task", "tsk")
    made = {}
    for name in ("anvil", "bench", "crane"):
        made[name] = await in_use(w, task, name, subjects=(name,))
    _, parent = made["crane"]
    _, child = await in_use(w, task, "drill", subjects=("drill",), dependencies=(ref(parent),))
    far, distant = await in_use(other, other.target("task", "tsk"), subjects=("anvil",))
    for name in ("anvil", "bench"):
        await unreadable(w, made[name][0].evidence)
    await unreadable(other, far.evidence)
    await revoke(w, made["crane"][0], parent)
    refused, (_, held), (_, moved) = made["anvil"][0].evidence, made["anvil"], made["bench"]
    await w.install(*refusing(refused))
    keeper = Propagation(w.service, (w.ctx, other.ctx))

    applied = await keeper.tick()
    assert applied.failed == {w.ctx.tenant: ["policy-denied"]}
    assert applied.quarantined == {w.ctx.tenant: 2, other.ctx.tenant: 1}
    assert await latest(w, held, moved, child) == ["active", "quarantined", "quarantined"]
    assert await latest(other, distant) == ["quarantined"]
    # The use of the held item is refused all the same, from the loss's own commit.
    with pytest.raises(MissingRecord):
        await KnowledgeUse(w.service, RULES).use(w.request(), task, held.scope, "anvil")
    assert (await keeper.tick()).failed == {w.ctx.tenant: ["policy-denied"]}
    assert (await quiet(w, keeper)).postponed[w.ctx.tenant] == 1

    attempts = 0
    for _ in range(48):
        w.database.clock.advance(timedelta(minutes=30))
        attempts += len((await keeper.tick()).failed.get(w.ctx.tenant, []))
    assert 1 <= attempts <= 12
    await w.install(permit("*"))
    applied = await keeper.tick()
    assert not applied.failed and applied.quarantined[w.ctx.tenant] == 1
    assert await latest(w, held) == ["quarantined"]


@pytest.mark.case("knowledge-pass-refused-target")
async def test_one_refused_target_of_a_notice_leaves_the_others_applied(world):
    """The pass may not touch one of two items a notice names. The other is quarantined and its
    effect done; the refused one stays pending. An open task the notice names is waited for
    without an entry; so is a tick with nothing to do."""
    w = world
    await bench(w, "anvil", "bench", "crane")
    task = w.target("task", "tsk")
    held, parent = await in_use(w, task, "anvil", subjects=("anvil",))
    children = [
        (await in_use(w, task, n, subjects=(n,), dependencies=(ref(parent),)))[1]
        for n in ("bench", "crane")
    ]
    keeper = Propagation(w.service, (w.ctx,))
    await quiet(w, keeper, 1)
    await revoke(w, held, parent)
    await w.install(*refusing(children[0]))
    applied = await keeper.tick()
    assert applied.failed == {w.ctx.tenant: ["policy-denied"]}
    assert applied.quarantined == {w.ctx.tenant: 1}
    assert await latest(w, *children) == ["active", "quarantined"]
    assert await statuses(w, parent) == {
        children[0].id: "pending",
        children[1].id: "done",
        task.id: "pending",
    }
    assert (await keeper.tick()).failed == {w.ctx.tenant: ["policy-denied"]}
    assert (await quiet(w, keeper)).postponed[w.ctx.tenant] == 1
    await w.install(permit("*"))
    assert (await keeper.tick()).quarantined == {w.ctx.tenant: 1}
    assert (await statuses(w, parent))[children[0].id] == "done"
    # Only the open task's effects are left: waiting for it writes nothing.
    assert (await quiet(w, keeper)).postponed[w.ctx.tenant] == 0


async def statuses(w, cause):
    """The effects of the cause's one notice at its latest revision, by target."""
    async with transaction(w.database.store, w.ctx, False) as unit:
        rows = await (await unit.repository(m.InvalidationNotice)).list()
    [last] = [row for row in rows if row.cause.id == cause.id]
    return {e.target.id: e.status for e in last.effects}


@pytest.mark.case("knowledge-pass-refused-tenant")
async def test_a_tenant_wide_refusal_counts_once_and_waits(world):
    """A principal without the permit for the pass fails once per attempt, whatever is due, and
    is not asked again on every tick. Granting the permit makes the pass work at the next one."""
    w = world
    await bench(w, "anvil", "bench")
    task = w.target("task", "tsk")
    made = [await in_use(w, task, n, subjects=(n,)) for n in ("anvil", "bench")]
    for held, _ in made:
        await unreadable(w, held.evidence)
    await w.install(*refusing())
    keeper = Propagation(w.service, (w.ctx,))
    for _ in range(2):
        assert (await keeper.tick()).failed == {w.ctx.tenant: ["policy-denied"]}
    assert (await quiet(w, keeper)).postponed == {w.ctx.tenant: 1}
    w.database.clock.advance(timedelta(seconds=60))
    assert (await keeper.tick()).failed == {w.ctx.tenant: ["policy-denied"]}
    await w.install(permit("*"))
    applied = await keeper.tick()
    assert applied.quarantined == {w.ctx.tenant: 2} and not applied.failed
    assert await latest(w, *(item for _, item in made)) == ["quarantined"] * 2


@pytest.mark.case("knowledge-pass-failure-audited-once")
async def test_a_repeated_failure_is_audited_once_and_a_new_one_again(world, monkeypatch):
    """A failure that is no refusal has no audit entry of its own, so the pass writes one. The
    same code on the next attempts writes no other; a different code does."""
    w = world
    await bench(w, "anvil")
    held, active = await in_use(w, w.target("task", "tsk"), subjects=("anvil",))
    await unreadable(w, held.evidence)
    raised = [StorageConflict("Injected."), StorageConflict("Injected."), InvalidValue("Injected.")]
    original = propagation_module.move

    async def failing(*args, **kwargs):
        if raised:
            raise raised.pop(0)
        return await original(*args, **kwargs)

    monkeypatch.setattr(propagation_module, "move", failing)
    keeper = Propagation(w.service, (w.ctx,))
    codes = [StorageConflict.code, StorageConflict.code, InvalidValue.code]
    for index, code in enumerate(codes):
        assert (await keeper.tick()).failed == {w.ctx.tenant: [code]}
        found = [e["details"].get("failed") for e in await entries(w, APPLY + ".committed")]
        assert found == [codes[0], codes[2]][: 1 + (index == 2)]
        w.database.clock.advance(timedelta(minutes=5))
    assert (await keeper.tick()).quarantined == {w.ctx.tenant: 1}
    assert await latest(w, active) == ["quarantined"]


async def answer(use, w, item):
    """`served`, or the message of the refusal, for one more consumer of the item's series."""
    try:
        got = await use.use(w.request(), w.target("task", "tsk"), item.scope, item.series)
    except MissingRecord as refusal:
        return str(refusal)
    assert got.item == item
    return "served"


async def gate(w, task):
    """What the check of every task gate answers for a task that relied on knowledge."""
    async with transaction(w.database.store, w.ctx) as unit:
        try:
            await require_current(unit, task)
        except StorageConflict as refusal:
            return str(refusal)
    return "passes"


PENDING = "A notice against this knowledge is outstanding."


@pytest.mark.case("knowledge-lineage-notice")
async def test_a_notice_two_levels_down_holds_the_use_and_the_gate_until_the_pass(case):
    """251.4, L6 and L9. A root is superseded by the product's own promotion. Its notice names
    the child, not what rests on the child. The grandchild is refused at use, and at the gates
    of the task that relied on it, from that commit until the pass has flagged the child; then
    both answer again, because the class keeps a flagged item in use. Control: both answered
    before the promotion."""
    from tests.integration.test_knowledge_derived import rules

    w = case.w
    configured = rules("flag")
    case.service = Knowledge(w.service, configured)
    use, task = KnowledgeUse(w.service, configured), w.target("task", "tsk")
    _, root = await in_use(w, w.target("task", "tsk"))
    _, child = await in_use(w, w.target("task", "tsk"), "derived", dependencies=(ref(root),))
    _, last = await in_use(w, task, "further", dependencies=(ref(child),))
    assert (await answer(use, w, last), await gate(w, task)) == ("served", "passes")
    await case.promote(await case.ready(), 2, replaces=ref(root))
    # Raw: one notice, on the child and the root's own consumer; the grandchild is not named.
    [notice] = await notices(w, ref(root))
    assert ref(child) in notice.affected and ref(last) not in notice.affected
    assert (await answer(use, w, last), await gate(w, task)) == (PENDING, UNSUPPORTED)
    await Propagation(w.service, (w.request(),)).tick()
    assert await latest(w, child, last) == ["active", "active"]
    assert (await answer(use, w, last), await gate(w, task)) == ("served", "passes")


@pytest.mark.case("knowledge-lineage-cycle")
async def test_a_recorded_cycle_refuses_the_use_and_the_gate(world):
    """251.4, L3. Corrupted data: the later revisions of a root and of its child name each other.
    The use and the gate walk the exact revisions and refuse; without the check on the path the
    walk would not end. Control: the same child is served, and its task passes, before that."""
    w = world
    await bench(w, "anvil")
    use, task = KnowledgeUse(w.service, RULES), w.target("task", "tsk")
    _, root = await in_use(w, w.target("task", "tsk"))
    _, child = await in_use(w, task, "derived", dependencies=(ref(root),))
    assert (await answer(use, w, child), await gate(w, task)) == ("served", "passes")
    back = revise(child, revision=child.revision + 1)
    looped = revise(root, revision=root.revision + 1, dependencies=[asdict(ref(back))])
    back = revise(back, dependencies=[asdict(ref(looped))])
    async with transaction(w.database.store, w.ctx) as unit:
        repository = await unit.repository(m.KnowledgeItem)
        await repository.append(looped, root.revision)
        await repository.append(back, child.revision)
        data = await knowledge_data(unit)
        await data.swap(back.scope, back.series, ref(child), ref(back))
        await data.link({ref(back)}, task)
    assert await answer(use, w, back) == "Knowledge dependencies form a cycle."
    assert await gate(w, task) == UNSUPPORTED


@pytest.mark.case("knowledge-lineage-class")
async def test_an_item_resting_on_a_removed_class_is_refused_at_use(world):
    """251.4, L5b. The rules no longer name the class of an item two levels down. The item in
    use has a class they still name, and is refused all the same. Control: the shipped rules,
    which name both classes, serve it."""
    from tests.integration.test_knowledge_derived import rules

    w = world
    await bench(w, "anvil")
    other = next(c.knowledge_class for c in RULES.classes if c.knowledge_class != "high_risk")
    tasks = [w.target("task", "tsk") for _ in range(3)]
    _, root = await in_use(w, tasks[0], knowledge_class=other)
    _, child = await in_use(w, tasks[1], "derived", dependencies=(ref(root),))
    _, last = await in_use(w, tasks[2], "further", dependencies=(ref(child),))
    assert await answer(KnowledgeUse(w.service, RULES), w, last) == "served"
    reduced = KnowledgeUse(w.service, rules(keep="high_risk"))
    assert await answer(reduced, w, last) == "The knowledge class is no longer configured."
