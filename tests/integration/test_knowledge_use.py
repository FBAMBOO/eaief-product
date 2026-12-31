"""Task use of knowledge (229.23, 229.24, 229.25): one read path, checked at the moment of use."""

from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from eaief import model as m
from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.errors import PolicyDenied
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.knowledge import Holds, KnowledgeUse, UseRefused
from eaief.services.knowledge.notices import issue
from eaief.services.knowledge.records import ref
from eaief.services.policy import Enforcement
from tests.integration.test_knowledge_ordering import RULES, command, row
from tests.integration.test_knowledge_ordering import case as case
from tests.policy.examples import permit
from tests.requirements.examples import revise

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]
SCOPE = "tenant"


def refused(reason, detail):
    """The site that refuses names the code a selection record keeps (249.6)."""
    return pytest.raises(UseRefused, match=detail, check=lambda e: e.reason == reason)


async def engine(db):
    """Open a second engine with its own pool on the same store."""
    if db.name == "sqlite":
        return database_engine(db.store.engine.url)
    async with db.store.engine.connect() as conn:
        schema = await conn.scalar(text("select current_schema()"))
    return create_async_engine(
        db.store.engine.url, connect_args={"server_settings": {"search_path": schema}}
    )


async def publish(case, series="inspection", **kw):
    item = await case.ready(series) if not kw else await ready(case, series, **kw)
    return await case.promote(item, 2)


async def ready(case, series, **kw):
    item = await case.propose(series, **kw)
    for index, stage in enumerate(("verified", "accepted", "active")):
        await case.vote(item, stage, case.actors[index])
        if index < 2:
            item = await case.promote(item, index)
    return item


async def users(w, key):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return await (await knowledge_data(unit)).dependants(key)


@pytest.mark.case("knowledge-use-active-only")
async def test_only_the_active_revision_is_served_and_reviewers_read_the_rest(case):
    w = case.w
    use = KnowledgeUse(w.service, RULES)
    task = w.target("task", "tsk")
    scope = (await case.propose("draft")).scope
    item = await case.propose()
    # Candidate, verified and accepted revisions never occupy the slot a task reads.
    for index in range(2):
        assert await use.use(w.request(), task, scope, "inspection") is None
        assert await case.service.read(w.request(), ref(item)) == item
        await case.vote(item, ("verified", "accepted")[index], case.actors[index])
        item = await case.promote(item, index)
    assert await use.use(w.request(), task, scope, "inspection") is None
    await case.vote(item, "active", case.actors[2])
    active = await case.promote(item, 2)
    assert await users(w, ref(active)) == ()
    served = await use.use(w.request(), task, scope, "inspection")
    assert served.item == active and ref(served.claim) == case.claim
    assert [b.evidence for b in served.witnesses] == [await row(w, m.Evidence, case.evidence)]
    # The use is recorded as a dependant of the exact revision, in the same commit.
    assert await users(w, ref(active)) == (task,)
    # A later candidate for the same series changes nothing a task can read.
    newer = await case.propose()
    assert newer.state == "candidate"
    assert (await use.use(w.request(), task, scope, "inspection")).item == active
    assert await case.service.read(w.request(), ref(newer)) == newer
    assert await users(w, ref(newer)) == ()
    assert await w.chain() > 0


@pytest.mark.case("knowledge-use-checks")
async def test_each_use_checks_access_period_notices_footing_and_evidence(case):
    w = case.w
    use = KnowledgeUse(w.service, RULES)
    task = w.target("task", "tsk")
    now = w.database.clock.now()
    parent = await publish(case)
    scope = parent.scope
    child = await publish(case, "derived", dependencies=(ref(parent),))
    await publish(case, "window", valid_until=now + timedelta(days=1))
    noticed = await publish(case, "noticed")
    for series in ("inspection", "derived", "window", "noticed"):
        assert await use.use(w.request(), task, scope, series)
    # Present access to the exact item: a principal refused knowledge.use is not served.
    reader = case.actors[3]
    await w.install(
        permit("*"),
        {
            "id": "no-use",
            "effect": "forbid",
            "action": "knowledge.use",
            "when": [{"attribute": "principal.id", "op": "equals", "value": reader.principal}],
        },
    )
    with pytest.raises(PolicyDenied):
        await use.use(w.request(reader), task, scope, "inspection")
    assert await use.use(w.request(case.actors[2]), task, scope, "inspection")
    # The period of validity is read from the injected clock at the moment of use.
    w.database.clock.advance(timedelta(days=2))
    with refused("not-in-force", "in force"):
        await use.use(w.request(), task, scope, "window")
    # A notice not yet applied keeps its target out of use.
    async with transaction(w.database.store, w.ctx) as unit:
        await issue(
            unit,
            w.ctx,
            w.service.ids,
            w.database.clock.now(),
            w.target("policy_decision", "pol"),
            ref(noticed),
            "Under review.",
            (ref(noticed),),
        )
    with refused("notice-outstanding", "outstanding"):
        await use.use(w.request(), task, scope, "noticed")
    # A derived item stops being served when the item it rests on is revoked.
    await case.service.execute(
        w.request(),
        command(w, w.ctx, m.RevokeKnowledge, item=ref(parent), reason="Withdrawn."),
    )
    assert await use.use(w.request(), task, scope, "inspection") is None
    with refused("dependency-stopped", "no longer in use"):
        await use.use(w.request(), task, scope, "derived")
    assert (await row(w, m.KnowledgeItem, ref(child))).state == "active"
    # A tombstone on the evidence it rests on.
    fresh = await publish(case, "fresh")
    assert await use.use(w.request(), task, scope, "fresh")
    await Holds(w.service).delete_source(
        w.request(),
        command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Source removed."),
    )
    with refused("evidence-unavailable", "Evidence"):
        await use.use(w.request(), task, scope, "fresh")
    assert set(await users(w, ref(fresh))) == {task}


@pytest.mark.case("knowledge-use-two-engines")
async def test_a_revocation_through_one_engine_stops_the_next_read_of_another(case):
    w = case.w
    task = w.target("task", "tsk")
    first = await publish(case)
    second = await publish(case, "other")
    third = await publish(case, "third")
    connection = await engine(w.database)
    try:
        store = SQLStore(connection, w.database.clock)
        other = KnowledgeUse(
            Enforcement(store, w.database.clock, lambda: BuiltinEngine(w.database.clock)), RULES
        )
        for series, item in (("inspection", first), ("other", second), ("third", third)):
            assert (await other.use(w.request(), task, first.scope, series)).item == item
        await case.service.execute(
            w.request(),
            command(w, w.ctx, m.RevokeKnowledge, item=ref(first), reason="Withdrawn."),
        )
        # No process memory, epoch or expiry answers for the store: the next read sees the stop.
        assert await other.use(w.request(), task, first.scope, "inspection") is None
        assert (await other.use(w.request(), task, first.scope, "other")).item == second
        # The third slot is unchanged, but a notice against its item now holds it back: the other
        # engine keeps no admitted result either (K10b, 245.4.7).
        async with transaction(w.database.store, w.ctx) as unit:
            await issue(
                unit,
                w.ctx,
                w.service.ids,
                w.database.clock.now(),
                w.target("policy_decision", "pol"),
                ref(third),
                "Under review.",
                (ref(third),),
            )
        with refused("notice-outstanding", "outstanding"):
            await other.use(w.request(), task, first.scope, "third")
        assert (await other.use(w.request(), task, first.scope, "other")).item == second
    finally:
        await connection.dispose()


@pytest.mark.case("knowledge-use-latest-revision")
async def test_a_slot_naming_an_earlier_revision_is_refused(case):
    """The publication slot still names an active revision, but a later revision of the same item
    exists (written here directly, as an interleaved writer would leave it): the use is refused
    by the latest-revision check alone (K1, 245.4.7). Control: another item is served."""
    w = case.w
    use = KnowledgeUse(w.service, RULES)
    task = w.target("task", "tsk")
    first = await publish(case)
    second = await publish(case, "other")
    assert (await use.use(w.request(), task, first.scope, "inspection")).item == first
    later = revise(first, revision=first.revision + 1)
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(m.KnowledgeItem)).append(later, first.revision)
    # Raw: the slot still names the earlier revision, which is active and in scope.
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await (await knowledge_data(unit)).active(first.scope, "inspection") == ref(first)
        rows = await (await unit.repository(m.KnowledgeItem)).history(first.id)
    assert [r.state for r in rows[-2:]] == ["active", "active"]
    # Delivered: refused, and the refused use is not recorded.
    with refused("not-active", r"^Knowledge is not active\.$"):
        await use.use(w.request(), task, first.scope, "inspection")
    assert await users(w, ref(later)) == ()
    assert (await use.use(w.request(), task, first.scope, "other")).item == second
