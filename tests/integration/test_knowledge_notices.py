"""Notices name every recorded dependant, and a use is ordered against a stop (229.27, 229.28)."""

import asyncio

import pytest

from eaief import model as m
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.kernel.errors import MissingRecord
from eaief.ports import transaction
from eaief.services.knowledge import KnowledgeUse
from eaief.services.knowledge import lifecycle as lifecycle_module
from eaief.services.knowledge import use as use_module
from eaief.services.knowledge.records import ref
from eaief.services.policy import Enforcement
from tests.integration.test_knowledge_ordering import RULES, command
from tests.integration.test_knowledge_ordering import case as case
from tests.integration.test_knowledge_use import engine, publish, users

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
