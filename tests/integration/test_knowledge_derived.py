"""Derived knowledge and lost footing (229.33, 229.34, 231.4).

A stop refuses every later use in its own commit. The governed pass then quarantines or flags each
derived item, level by level, and quarantines every item whose evidence, object or source was lost.
"""

import json

import pytest

from eaief import model as m
from eaief.kernel.errors import InvalidValue, MissingRecord
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.context.invalidation import invalidate
from eaief.services.knowledge import Holds, Knowledge, KnowledgeRules, KnowledgeUse, Propagation
from eaief.services.knowledge.records import ref
from eaief.services.sources import Sources
from tests.integration.test_knowledge_notices import history
from tests.integration.test_knowledge_ordering import RULES, command, row
from tests.integration.test_knowledge_ordering import case as case
from tests.integration.test_knowledge_use import publish

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


def rules(setting="flag", depth=8, keep=None):
    """The shipped policy with the class setting, the depth bound or the classes replaced."""
    data = RULES.model_dump(mode="json")
    data["derivation_depth"] = depth
    for entry in data["classes"]:
        entry["on_supersession"] = setting
    if keep:
        data["classes"] = [c for c in data["classes"] if c["knowledge_class"] == keep]
        data["default_class"] = keep
    return KnowledgeRules.model_validate_json(json.dumps(data))


def propagation(case, configured=RULES):
    return Propagation(case.w.service, configured, (case.w.request(),))


async def states(w, *items):
    return [(await history(w, item))[-1].state for item in items]


async def transitions(w, item):
    async with transaction(w.database.store, w.ctx, False) as unit:
        rows = await (await unit.repository(m.KnowledgeTransition)).list()
    return [r for r in rows if r.item.id == item.id]


async def notices(w, cause):
    """The latest revision of every notice the cause issued, in issue order."""
    async with transaction(w.database.store, w.ctx, False) as unit:
        repo = await unit.repository(m.InvalidationNotice)
        rows = await repo.list()
        found = [(await repo.history(key))[-1] for key in dict.fromkeys(r.id for r in rows)]
    return sorted((n for n in found if n.cause.id == cause.id), key=lambda n: (n.created_at, n.id))


async def revoke(case, item, reason="Withdrawn."):
    latest = (await history(case.w, item))[-1]
    await case.service.execute(
        case.w.request(),
        command(case.w, case.w.ctx, m.RevokeKnowledge, item=ref(latest), reason=reason),
    )


@pytest.mark.case("knowledge-derived-revocation")
async def test_revoking_a_parent_quarantines_each_level_with_its_own_notice(case):
    w = case.w
    use = KnowledgeUse(w.service)
    task = w.target("task", "tsk")
    parent = await publish(case)
    scope = parent.scope
    child = await publish(case, "derived", dependencies=(ref(parent),))
    grandchild = await publish(case, "derived-again", dependencies=(ref(child),))
    control = await publish(case, "unrelated")
    for series in ("derived", "derived-again", "unrelated"):
        assert await use.use(w.request(), task, scope, series)
    await revoke(case, parent)
    # From the revocation's commit the child is refused, before any pass has run.
    with pytest.raises(MissingRecord):
        await use.use(w.request(), task, scope, "derived")
    [notice] = await notices(w, ref(parent))
    assert {e.operation for e in notice.effects if e.target.id == child.id} == {"invalidate"}
    applied = await propagation(case).tick()
    # One pass reaches both levels: the child's own notice names the grandchild.
    assert applied.quarantined == {w.ctx.tenant: 2} and not applied.failed
    assert await states(w, parent, child, grandchild) == ["revoked", "quarantined", "quarantined"]
    [own] = await notices(w, ref(child))
    assert ref((await history(w, grandchild))[2]) in own.affected
    assert task in own.affected
    [last] = await notices(w, ref(grandchild))
    assert task in last.affected
    for item in (child, grandchild):
        [moved] = [t for t in await transitions(w, item) if t.current == "quarantined"]
        assert moved.reason.startswith("An item it rests on was stopped")
    assert await use.use(w.request(), task, scope, "derived") is None
    assert await use.use(w.request(), task, scope, "derived-again") is None
    # The parent's and child's knowledge effects are done; a second pass changes nothing.
    for cause in (parent, child):
        [current] = await notices(w, ref(cause))
        assert all(e.status == "done" for e in current.effects if e.target.kind == "knowledge")
    again = await propagation(case).tick()
    assert again.quarantined == {w.ctx.tenant: 0} and again.flagged == {w.ctx.tenant: 0}
    assert (await use.use(w.request(), task, scope, "unrelated")).item == control


@pytest.mark.case("knowledge-derived-supersession")
@pytest.mark.parametrize("setting", ["flag", "quarantine"])
async def test_supersession_flags_or_quarantines_the_child_by_its_class(case, setting):
    w = case.w
    case.service = Knowledge(w.service, rules(setting))
    use = KnowledgeUse(w.service)
    task = w.target("task", "tsk")
    parent = await publish(case)
    scope = parent.scope
    child = await publish(case, "derived", dependencies=(ref(parent),))
    successor = await case.ready()
    await case.promote(successor, 2, replaces=ref(parent))
    [notice] = await notices(w, ref(parent))
    operation = "flag" if setting == "flag" else "invalidate"
    assert {e.operation for e in notice.effects if e.target.id == child.id} == {operation}
    # Until the pass applies the effect, the child is held back by its outstanding notice.
    with pytest.raises(MissingRecord, match="outstanding"):
        await use.use(w.request(), task, scope, "derived")
    applied = await propagation(case, rules(setting)).tick()
    assert not applied.failed
    async with transaction(w.database.store, w.ctx, False) as unit:
        flags = await (await knowledge_data(unit)).flagged(ref(child))
    if setting == "flag":
        assert applied.flagged == {w.ctx.tenant: 1} and applied.quarantined[w.ctx.tenant] == 0
        assert await states(w, child) == ["active"]
        [(_, key)] = flags
        flag = await row(w, m.KnowledgeFlag, key)
        assert flag.status == "open" and flag.notice.id == notice.id
        assert flag.target == ref(child)
        # Used only while its own evidence passes: served now, with its witnesses checked.
        served = await use.use(w.request(), task, scope, "derived")
        assert served.item == child and served.witnesses
    else:
        assert applied.quarantined == {w.ctx.tenant: 1} and applied.flagged[w.ctx.tenant] == 0
        assert await states(w, child) == ["quarantined"] and flags == ()
        assert await use.use(w.request(), task, scope, "derived") is None
    assert (await use.use(w.request(), task, scope, "inspection")).item.id == successor.id


@pytest.mark.case("knowledge-derived-default-quarantine")
async def test_a_class_the_rules_do_not_name_is_quarantined_on_supersession(case):
    w = case.w
    parent = await publish(case)
    # The derived item is of the shipped `catalogue_finding` class, whose setting is `flag`.
    proposed = await case.service.execute(
        w.request(),
        command(
            w,
            w.ctx,
            m.ProposeKnowledge,
            claim=case.claim,
            evidence=(case.evidence,),
            series="derived",
            knowledge_class="catalogue_finding",
            dependencies=(ref(parent),),
        ),
    )
    child = await row(w, m.KnowledgeItem, proposed)
    for index, stage in enumerate(("verified", "accepted", "active")):
        await case.vote(child, stage, case.actors[index])
        child = await case.promote(child, index)
    # The publisher's rules no longer name that class: its setting reads as quarantine.
    case.service = Knowledge(
        w.service,
        rules(keep="high_risk"),
    )
    successor = await case.ready()
    await case.promote(successor, 2, replaces=ref(parent))
    [notice] = await notices(w, ref(parent))
    assert {e.operation for e in notice.effects if e.target.id == child.id} == {"invalidate"}


@pytest.mark.case("knowledge-derived-cycle")
async def test_a_cycle_in_recorded_edges_ends_with_each_item_changed_once(case):
    w = case.w
    parent = await publish(case)
    child = await publish(case, "derived", dependencies=(ref(parent),))
    # Corrupted data: the parent's active revision is recorded as resting on the child.
    async with transaction(w.database.store, w.ctx) as unit:
        await (await knowledge_data(unit)).link({ref(child)}, ref(parent))
    await revoke(case, parent)
    applied = await propagation(case).tick()
    assert applied.quarantined == {w.ctx.tenant: 1} and not applied.failed
    assert await states(w, parent, child) == ["revoked", "quarantined"]
    # The child's notice names the parent; the pass finds it stopped and only marks it done.
    [own] = await notices(w, ref(child))
    assert ref(parent) in own.affected
    assert [t.current for t in await transitions(w, parent)][-1] == "revoked"
    assert sum(t.current == "quarantined" for t in await transitions(w, child)) == 1
    again = await propagation(case).tick()
    assert again.quarantined == {w.ctx.tenant: 0}


@pytest.mark.case("knowledge-derived-depth")
async def test_the_depth_bound_refuses_deeper_proposals_and_truncates_nothing(case):
    w = case.w
    case.service = Knowledge(w.service, rules(depth=2))
    root = await publish(case)
    first = await publish(case, "first", dependencies=(ref(root),))
    second = await publish(case, "second", dependencies=(ref(first),))
    with pytest.raises(InvalidValue, match="deeper than the configured bound"):
        await case.propose("third", dependencies=(ref(second),))
    # A lowered bound applies to admission only; a stop still reaches every level.
    case.service = Knowledge(w.service, rules(depth=1))
    with pytest.raises(InvalidValue, match="deeper"):
        await case.propose("again", dependencies=(ref(first),))
    await revoke(case, root)
    applied = await propagation(case, rules(depth=1)).tick()
    assert applied.quarantined == {w.ctx.tenant: 2}
    assert await states(w, first, second) == ["quarantined", "quarantined"]


@pytest.mark.case("knowledge-footing-erased")
async def test_an_erased_source_object_quarantines_what_rests_on_it(case):
    w = case.w
    use = KnowledgeUse(w.service)
    task = w.target("task", "tsk")
    item = await publish(case)
    scope = item.scope
    child = await publish(case, "derived", dependencies=(ref(item),))
    candidate = await case.propose("draft")
    assert await use.use(w.request(), task, scope, "inspection")
    await Holds(w.service).delete_source(
        w.request(),
        command(w, w.ctx, m.DeleteSourceObject, target=case.obj, reason="Source removed."),
    )
    # The loss is recorded with the tombstone; a use is refused from that commit.
    async with transaction(w.database.store, w.ctx, False) as unit:
        data = await knowledge_data(unit)
        assert [cause for _, cause in await data.stops(0, 10)] == [case.obj]
        assert await data.stranded(ref(item))
    with pytest.raises(MissingRecord):
        await use.use(w.request(), task, scope, "inspection")
    applied = await propagation(case).tick()
    assert not applied.failed
    assert await states(w, item, child, candidate) == ["quarantined"] * 3
    [moved] = [t for t in await transitions(w, item) if t.current == "quarantined"]
    assert moved.reason == "The information it rests on was erased."
    # The item's own notice names its use and the derived item, which the same pass reached.
    [own] = await notices(w, ref(item))
    assert task in own.affected
    assert child.id in {r.id for r in own.affected}
    again = await propagation(case).tick()
    assert again.quarantined == {w.ctx.tenant: 0}


@pytest.mark.case("knowledge-footing-revoked-source")
async def test_a_revoked_source_quarantines_what_rests_on_it(case):
    w = case.w
    use = KnowledgeUse(w.service)
    task = w.target("task", "tsk")
    item = await publish(case)
    obj = await row(w, m.InformationObject, case.obj)
    async with transaction(w.database.store, w.ctx, False) as unit:
        [*_, source] = await (await unit.repository(m.Source)).history(obj.provenance.source.id)
    await Sources(w.service, {}).transition(w.request(), ref(source), SourceState.REVOKED)
    with pytest.raises(MissingRecord):
        await use.use(w.request(), task, item.scope, "inspection")
    applied = await propagation(case).tick()
    assert applied.quarantined == {w.ctx.tenant: 1} and not applied.failed
    [moved] = [t for t in await transitions(w, item) if t.current == "quarantined"]
    assert moved.reason == "The source it rests on was revoked."


@pytest.mark.case("knowledge-footing-unreadable")
async def test_unreadable_evidence_is_refused_at_once_and_quarantined_by_the_pass(case):
    w = case.w
    use = KnowledgeUse(w.service)
    task = w.target("task", "tsk")
    item = await publish(case)
    # An authorised catalogue writer reports the evidence unreadable. Its own checks still pass,
    # so only the recorded loss of footing refuses the next use.
    async with transaction(w.database.store, w.ctx) as unit:
        await invalidate(
            unit, w.ctx, case.evidence, "unreadable", w.service.ids, w.database.clock.now()
        )
    with pytest.raises(MissingRecord, match="Support this knowledge rests on"):
        await use.use(w.request(), task, item.scope, "inspection")
    applied = await propagation(case).tick()
    assert applied.quarantined == {w.ctx.tenant: 1} and not applied.failed
    [moved] = [t for t in await transitions(w, item) if t.current == "quarantined"]
    assert moved.reason == "The evidence it rests on was unreadable."
