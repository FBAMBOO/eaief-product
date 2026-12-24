"""Derived knowledge and lost footing (229.33, 229.34, 231.4).

A stop refuses every later use in its own commit. The governed pass then quarantines or flags each
derived item, level by level, and quarantines every item whose evidence, object or source was lost.
From the stop's commit every level is refused at use and at each task gate, before any pass has
run (245.4.5).
"""

import json
from dataclasses import asdict, replace

import pytest

from eaief import model as m
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.context.invalidation import invalidate
from eaief.services.knowledge import Holds, Knowledge, KnowledgeRules, KnowledgeUse, Propagation
from eaief.services.knowledge import propagation as propagation_module
from eaief.services.knowledge import use as use_module
from eaief.services.knowledge.records import ref
from eaief.services.sources import Sources
from eaief.services.task_knowledge import OUTSTANDING, UNSUPPORTED, require_current
from tests.catalog.examples import Workshop, finding, witnesses
from tests.integration.test_knowledge_notices import history
from tests.integration.test_knowledge_ordering import RULES, command, prepare, row
from tests.integration.test_knowledge_ordering import case as case
from tests.integration.test_knowledge_use import publish, ready
from tests.requirements.examples import meta, revise, source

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
    use = KnowledgeUse(w.service, RULES)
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
    use = KnowledgeUse(w.service, RULES)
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
    use = KnowledgeUse(w.service, RULES)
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
    use = KnowledgeUse(w.service, RULES)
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
    use = KnowledgeUse(w.service, RULES)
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


# Eight subjects, each with its own final witness: two chains of four, one witness per level.
SUBJECTS = ("anvil", "bench", "crane", "drill", "easel", "forge", "gauge", "hoist")


async def support(case, evidence, key):
    """The same reviewers and procedure, with a claim and assessment on another witness."""
    w = case.w
    claim = m.Claim(
        **meta(w, "clm"),
        subjects=evidence.subjects,
        predicate=evidence.predicate,
        conclusion=evidence.conclusion,
        citations=(key,),
        material=True,
        epistemic_status=EpistemicStatus.OBSERVED,
        lifecycle_status=LifecycleStatus.RAW,
    )
    assessment = m.ClaimAssessment(
        **meta(w, "asm"),
        claim=ref(claim),
        witnesses=(key,),
        identity_matches=True,
        authoritative=True,
        final_in_force=True,
        conclusion_supported=True,
        competing_evidence=(),
        outcome="supported",
    )
    async with transaction(w.database.store, w.ctx) as unit:
        for record in (claim, assessment):
            await (await unit.repository(type(record))).append(record, 0)
    return replace(
        case, claim=ref(claim), evidence=key, obj=evidence.object_ref, assessment=ref(assessment)
    )


@pytest.fixture
async def ladder(world):
    """A case on the first witness, and one case per witness for building chains."""
    w = world
    workshop = await Workshop(w).install()
    await source(workshop, {n: finding((n,), "sealed") for n in SUBJECTS}, SUBJECTS)
    workshop.later()
    found = sorted(await witnesses(w), key=lambda pair: str(pair[0].subjects))
    case = await prepare(w, *found[0])
    return [await support(case, *pair) for pair in found]


async def chain(cases, name):
    """Publish one item per case, each resting on the one before it."""
    levels = []
    for index, level in enumerate(cases):
        deps = (ref(levels[-1]),) if levels else ()
        levels.append(await publish(level, f"{name}-{index}", dependencies=deps))
    return levels


async def served(use, w, scope, series):
    """`served`, `none` (nothing occupies the slot) or the refusal's message."""
    try:
        got = await use.use(w.request(), w.target("task", "tsk"), scope, series)
    except MissingRecord as refusal:
        return str(refusal)
    return "none" if got is None else "served"


async def gate(w, task):
    async with transaction(w.database.store, w.ctx) as unit:
        try:
            await require_current(unit, task)
        except StorageConflict as refusal:
            return str(refusal)
    return "passes"


async def unreadable(w, cause):
    async with transaction(w.database.store, w.ctx) as unit:
        await invalidate(unit, w.ctx, cause, "unreadable", w.service.ids, w.database.clock.now())


GONE = "Knowledge rests on an item no longer in use."
LOST = "Support this knowledge rests on is no longer available."


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-derived-chain-at-use")
@pytest.mark.parametrize("cause", ["revoked", "unreadable"])
async def test_every_level_of_a_chain_is_refused_from_the_stop_before_any_pass(ladder, cause):
    """A chain of four, each level on its own witness (6a-2). The root is revoked, or its witness
    reported unreadable; no pass runs. Every level is refused, the task that used the deepest
    is held at its gates, and a sibling chain of two levels is served. After the pass the
    outcome holds."""
    w = ladder[0].w
    use = KnowledgeUse(w.service, RULES)
    task = w.target("task", "tsk")
    levels = await chain(ladder[:4], "left")
    await chain(ladder[4:6], "right")
    scope = levels[0].scope
    assert await use.use(w.request(), task, scope, "left-3")
    assert await gate(w, task) == "passes"
    if cause == "revoked":
        await revoke(ladder[0], levels[0])
    else:
        await unreadable(w, ladder[0].evidence)
    # Raw: the store as the stop left it, nothing applied yet.
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await states(w, *levels[1:]) == ["active"] * 3
        assert not await (await knowledge_data(unit)).outstanding(task)
    # Delivered: every level refused at use, the deepest level's task held, the sibling served.
    refused = [GONE] * 3 if cause == "revoked" else [LOST] * 4
    first = 1 if cause == "revoked" else 0
    assert [await served(use, w, scope, f"left-{i}") for i in range(first, 4)] == refused
    assert await gate(w, task) == UNSUPPORTED
    assert [await served(use, w, scope, f"right-{i}") for i in range(2)] == ["served"] * 2
    applied = await propagation(case_of(ladder)).tick()
    assert not applied.failed
    assert await states(w, *levels[1:]) == ["quarantined"] * 3
    assert [await served(use, w, scope, f"left-{i}") for i in range(4)] == ["none"] * 4
    # The pass told the task through the deepest level's own notice.
    assert await gate(w, task) == OUTSTANDING
    assert [await served(use, w, scope, f"right-{i}") for i in range(2)] == ["served"] * 2


def case_of(ladder):
    return ladder[0]


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-derived-chain-ceiling")
async def test_a_walk_past_the_fixed_ceiling_refuses(ladder, monkeypatch):
    w = ladder[0].w
    use = KnowledgeUse(w.service, RULES)
    levels = await chain(ladder[:4], "left")
    monkeypatch.setattr(use_module, "CEILING", 2)
    assert await served(use, w, levels[0].scope, "left-2") == "served"
    assert await served(use, w, levels[0].scope, "left-3") == (
        "Knowledge rests on a chain too deep to check."
    )


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-derived-depth-lowered")
async def test_lowering_the_depth_bound_below_a_chain_fails_closed(ladder):
    w = ladder[0].w
    levels = await chain(ladder[:3], "left")
    use = KnowledgeUse(w.service, rules(depth=1))
    assert await served(use, w, levels[0].scope, "left-1") == "served"
    assert await served(use, w, levels[0].scope, "left-2") == (
        "Knowledge rests on a chain deeper than the configured bound."
    )
    assert await served(KnowledgeUse(w.service, RULES), w, levels[0].scope, "left-2") == "served"


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-class-removed")
async def test_removing_a_class_that_live_items_use_fails_closed(case):
    w = case.w
    item = await publish(case)
    # The item is of the `high_risk` class; these rules keep `catalogue_finding` only.
    use = KnowledgeUse(w.service, rules(keep="catalogue_finding"))
    assert await served(use, w, item.scope, "inspection") == (
        "The knowledge class is no longer configured."
    )
    assert await served(KnowledgeUse(w.service, RULES), w, item.scope, "inspection") == "served"


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-footing-retry")
async def test_a_failing_footing_cause_is_retried_and_the_pass_goes_on(ladder, monkeypatch):
    w = ladder[0].w
    first = await publish(ladder[0], "first")
    second = await publish(ladder[1], "second")
    for level in ladder[:2]:
        await unreadable(w, level.evidence)
    original = propagation_module.move
    failures = []

    async def failing(writer, item, *args, **kwargs):
        if item.id == first.id and not failures:
            failures.append(item.id)
            raise StorageConflict("Injected failure.")
        return await original(writer, item, *args, **kwargs)

    monkeypatch.setattr(propagation_module, "move", failing)
    applied = await propagation(ladder[0]).tick()
    # The first cause failed and is recorded; the second was applied in the same tick.
    assert applied.failed == {w.ctx.tenant: ["storage-conflict"]}
    assert applied.quarantined == {w.ctx.tenant: 1}
    assert await states(w, first, second) == ["active", "quarantined"]
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await (await unit.security()).get("knowledge-footing-failed", "1")
    again = await propagation(ladder[0]).tick()
    assert not again.failed and again.quarantined == {w.ctx.tenant: 1}
    assert await states(w, first, second) == ["quarantined", "quarantined"]
    last = await propagation(ladder[0]).tick()
    assert last.quarantined == {w.ctx.tenant: 0} and not last.failed


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-footing-unreadable-unrested")
@pytest.mark.parametrize("kind", ["evidence", "information", "source"])
async def test_unreadable_support_nothing_rested_on_refuses_a_later_proposal(case, kind):
    w = case.w
    obj = await row(w, m.InformationObject, case.obj)
    cause = {"evidence": case.evidence, "information": case.obj, "source": obj.provenance.source}
    await unreadable(w, cause[kind])
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert [c for _, c in await (await knowledge_data(unit)).stops(0, 10)] == [cause[kind]]
    with pytest.raises(MissingRecord, match=LOST):
        await case.propose()


@pytest.mark.ac("AC-15")
@pytest.mark.case("knowledge-footing-unreadable-promotion")
async def test_a_candidate_whose_witness_became_unreadable_is_not_promoted(ladder):
    w = ladder[0].w
    candidate = await ready(ladder[0], "inspection")
    control = await ready(ladder[1], "control")
    await unreadable(w, ladder[0].evidence)
    with pytest.raises(MissingRecord, match=LOST):
        await ladder[0].promote(candidate, 2)
    assert (await ladder[1].promote(control, 2)).state == "active"


@pytest.mark.case("knowledge-derived-cycle")
async def test_a_recorded_cycle_refuses_a_proposal_resting_on_it(case):
    """Corrupted data: later revisions of a root and of its child name each other, an exact-revision
    cycle. A proposal resting on it is refused (lifecycle.derivation walks with an on-path set);
    without that set the walk does not end. Control: a proposal on the child, before the
    corruption, is accepted."""
    w = case.w
    root = await publish(case)
    child = await publish(case, "derived", dependencies=(ref(root),))
    control = await case.propose("control", dependencies=(ref(child),))
    assert control.state == "candidate"
    later = replace(ref(child), revision=child.revision + 1)
    looped = revise(root, revision=root.revision + 1, dependencies=[asdict(later)])
    back = revise(child, revision=later.revision, dependencies=[asdict(ref(looped))])
    async with transaction(w.database.store, w.ctx) as unit:
        repo = await unit.repository(m.KnowledgeItem)
        await repo.append(looped, root.revision)
        await repo.append(back, child.revision)
    with pytest.raises(InvalidValue, match=r"^Knowledge dependencies form a cycle\.$"):
        await case.propose("looped", dependencies=(ref(looped),))
    # Raw: nothing was proposed on the looped revision.
    async with transaction(w.database.store, w.ctx, False) as unit:
        rows = await (await unit.repository(m.KnowledgeItem)).list()
    assert not [r for r in rows if r.series == "looped"]


@pytest.mark.case("knowledge-pass-two-engines")
@pytest.mark.parametrize("setting", ["flag", "quarantine"])
async def test_two_engines_running_the_pass_at_once_apply_each_effect_once(case, setting):
    """Finding H (245.4.7). Two engines run the pass over the same supersession notice. The
    second reads the notice's pending effects, then waits while the first applies every effect;
    it then finds them done in its own write and applies nothing. Control: the first pass applies
    the effect once, as a single pass does."""
    import anyio

    from eaief.adapters.policy.builtin import BuiltinEngine
    from eaief.adapters.storage import SQLStore
    from eaief.services.policy import Enforcement
    from tests.integration.test_knowledge_use import engine

    w = case.w
    configured = rules(setting)
    case.service = Knowledge(w.service, configured)
    parent = await publish(case)
    child = await publish(case, "derived", dependencies=(ref(parent),))
    successor = await case.ready()
    await case.promote(successor, 2, replaces=ref(parent))
    [notice] = await notices(w, ref(parent))
    connection = await engine(w.database)
    try:
        clock = w.database.clock
        store = SQLStore(connection, clock)
        first = propagation(case, configured)
        second = Propagation(
            Enforcement(store, clock, lambda: BuiltinEngine(clock)), configured, (w.request(),)
        )
        entered, applied = anyio.Event(), anyio.Event()
        target = second._target
        results = {}

        async def held(*args):
            entered.set()
            await applied.wait()
            return await target(*args)

        second._target = held

        async def late():
            results["second"] = await second.tick()

        with anyio.fail_after(60):
            async with anyio.create_task_group() as group:
                group.start_soon(late)
                await entered.wait()
                results["first"] = await first.tick()
                between = (await notices(w, ref(parent)))[0]
                applied.set()
    finally:
        await connection.dispose()
    tenant = w.ctx.tenant
    one, two = results["first"], results["second"]
    assert not one.failed and not two.failed
    async with transaction(w.database.store, w.ctx, False) as unit:
        flags = await (await knowledge_data(unit)).flagged(ref(child))
    # Raw: the notice took no further revision from the second pass; one transition or one flag.
    after = (await notices(w, ref(parent)))[0]
    assert after == between and after.revision > notice.revision
    assert {e.status for e in after.effects if e.target.id == child.id} == {"done"}
    moved = [t for t in await transitions(w, child) if t.current == "quarantined"]
    if setting == "flag":
        assert (one.flagged[tenant], two.flagged[tenant]) == (1, 0)
        assert len(flags) == 1 and moved == [] and await states(w, child) == ["active"]
    else:
        assert (one.quarantined[tenant], two.quarantined[tenant]) == (1, 0)
        assert flags == () and len(moved) == 1 and await states(w, child) == ["quarantined"]
