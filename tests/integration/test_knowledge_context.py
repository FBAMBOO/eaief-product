"""Knowledge a profile selects enters the package, and its stop invalidates it (229.25, 229.29)."""

from dataclasses import asdict, replace
from functools import partial
from types import SimpleNamespace

import pytest

from eaief import model as m
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import (
    ConfigurationError,
    InvalidValue,
    MissingRecord,
    StorageConflict,
)
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.context.knowledge import Configured, configured
from eaief.services.knowledge import KnowledgeUse
from eaief.services.knowledge.notices import issue
from eaief.services.knowledge.records import ref
from eaief.services.requirements.store import reference
from eaief.services.task_knowledge import OUTSTANDING
from tests.acceptance.test_context_lifecycle import events
from tests.acceptance.test_context_projection import command as project
from tests.acceptance.test_context_projection import service
from tests.catalog.examples import finding, witnesses
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, TEXT, provider
from tests.integration.test_knowledge_ordering import RULES, command, prepare, row
from tests.integration.test_knowledge_use import publish as promoted
from tests.integration.test_knowledge_use import users
from tests.policy.examples import permit
from tests.requirements.examples import (
    gate,
    register,
    requirement,
    revise,
    slots,
    source,
    spec,
    workshop,
)
from tests.security.test_provider_transport import Keys, peer

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


async def invalid(w, package):
    async with transaction(w.database.store, w.ctx, False) as unit:
        state = await unit.security()
        return await state.get("context-invalidated", digest(asdict(package)))


async def scene(w, knowledge=(), status=m.LifecycleStatus.ACTIVE):
    """A ready gate on one final record, and reviewers able to publish knowledge resting on it."""
    catalog, gates = await workshop(w)
    context, adapter = await service(w, gates)
    context.knowledge = KnowledgeUse(w.service, RULES)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    task = w.target("task", "tsk")
    s = spec(w)
    profile = await register(w, gates, task, s, (requirement(w),), status, knowledge)
    await source(catalog, {"record": finding(s.subjects, "The kiln record is final.")}, s.subjects)
    catalog.later()
    step = gate(w, task)
    await gates.evaluate(w.request(), step)
    [(evidence, key)] = await witnesses(w)
    case = await prepare(w, evidence, key)
    return SimpleNamespace(
        context=context,
        adapter=adapter,
        gates=gates,
        task=task,
        stage=step.stage,
        profile=profile,
        case=case,
        publish=partial(promoted, case),
    )


async def selected(t, w, *, context=None, ctx=None, cmd=None):
    """Project and return the stored result with its selection record."""
    cmd = cmd or project(w, t.task, t.stage, t.adapter)
    made = await (context or t.context).projection(ctx or w.request(), cmd)
    record = await row(w, m.KnowledgeSelection, made.selection)
    assert made.recorded == ((made.selection, record.digest),)
    return made.result, record


@pytest.mark.case("knowledge-stop-invalidates-context")
@pytest.mark.parametrize("stop", ["revoked", "superseded"])
async def test_a_stopped_item_invalidates_every_package_built_on_it(world, stop):
    w = world
    t = await scene(w, slots("inspection"))
    context, adapter, task, stage = t.context, t.adapter, t.task, t.stage
    # The control package is built while the slot is empty and carries no knowledge.
    first = await context.projection(w.request(), project(w, task, stage, adapter))
    plain = context_ref(first.result)
    assert [i.knowledge for i in first.result.items] == [None]
    case, active = t.case, await t.publish()
    second = await context.projection(w.request(), project(w, task, stage, adapter))
    built = second.result
    records = [await row(w, m.KnowledgeSelection, p.selection) for p in (first, second)]
    assert [[(r.outcome, r.item) for r in s.rows] for s in records] == [
        [("empty", None)],
        [("used", ref(active))],
    ]
    # The task relies on the item; the package is found by the same key as its other causes.
    assert await users(w, ref(active)) == (task,)
    async with transaction(w.database.store, w.ctx, False) as unit:
        packages = await (await context_data(unit)).dependents(ref(active))
    assert tuple(packages) == (context_ref(built),)
    package = context_ref(built)
    assert [i.knowledge for i in built.items] == [ref(active)]
    assert built.items[0].kind == "evidence" and built.items[0].untrusted
    assert not (await context.reopen(w.request(), task, package)).invalidated
    if stop == "revoked":
        await case.service.execute(
            w.request(),
            command(w, w.ctx, m.RevokeKnowledge, item=ref(active), reason="Withdrawn."),
        )
    else:
        await case.promote(await case.ready(), 2, replaces=ref(active))
    # Raw: the mark, its reason and the event are written with the stop.
    mark = await invalid(w, package)
    assert mark is not None and mark.unpack()["reason"] == stop
    assert mark.unpack()["cause"] == asdict(ref(active))
    assert await events(w) == [asdict(package)]
    assert await invalid(w, plain) is None
    # Delivered: every later read sees the package invalidated; the control is untouched.
    view = await context.reopen(w.request(), task, package)
    assert view.invalidated and tuple(v.item for v in view.items) == built.items
    assert not (await context.reopen(w.request(), task, plain)).invalidated
    async with peer() as (url, received, replies, connections):
        live = provider(w, context.destinations[adapter].resource, url, Keys())
        live.context_inputs = context
        replies.append((200, canonical_json(EXCHANGE["response"])))
        with pytest.raises(MissingRecord, match=r"^The package is invalidated\.$"):
            await live.complete_context(w.request(), task, stage, adapter, package)
        assert not connections
        if stop == "revoked":
            # The task itself used the item: its next call waits for re-evaluation (229.31).
            with pytest.raises(StorageConflict, match=f"^{OUTSTANDING}$"):
                await live.complete_context(w.request(), task, stage, adapter, plain)
            assert not connections
            # Stand-in for RUN-05's re-evaluation: the mark is settled. The invalidated package
            # stays refused; the package without the item reaches the model (positive control).
            async with transaction(w.database.store, w.ctx) as unit:
                data = await knowledge_data(unit)
                await data.settle(task, await data.through(task))
            with pytest.raises(MissingRecord, match=r"^The package is invalidated\.$"):
                await live.complete_context(w.request(), task, stage, adapter, package)
            call = live.complete_context(w.request(), task, stage, adapter, plain)
            assert (await call).text == TEXT and len(connections) == len(received) == 1
    async with transaction(w.database.store, w.ctx, False) as unit:
        [notice] = await (await unit.repository(m.InvalidationNotice)).list()
    assert notice.cause == ref(active) and package in notice.affected
    assert {(e.target, e.status) for e in notice.effects if e.target.kind == "context"} == {
        (package, "done")
    }
    assert await w.chain() > 0


def wire(selectors):
    return [s.model_dump(mode="json") for s in selectors]


def outcomes(record):
    return [(r.selector.series, r.outcome, r.item, r.reason) for r in record.rows]


async def stored(w):
    async with transaction(w.database.store, w.ctx, False) as unit:
        return len(await (await unit.repository(m.KnowledgeSelection)).list())


@pytest.mark.case("knowledge-selector-profile-in-force")
async def test_only_a_profile_in_force_selects(world):
    """A candidate contributes nothing, over an accepted revision or alone, until promoted."""
    w = world
    t = await scene(w, slots("inspection"), m.LifecycleStatus.ACCEPTED)
    profiles = t.gates.profiles
    with pytest.raises(InvalidValue, match="repeat a knowledge selector"):
        await profiles.install(
            w.request(), revise(t.profile, revision=2, knowledge=wire(slots("a", "a")))
        )
    active, other = await t.publish(), await t.publish("other")
    candidate = revise(
        t.profile,
        revision=2,
        lifecycle_status="candidate",
        knowledge=wire(slots("inspection", "other")),
    )
    await profiles.install(w.request(), candidate)
    package, record = await selected(t, w)
    assert record.profile == reference(t.profile) and record.context == context_ref(package)
    assert outcomes(record) == [("inspection", "used", ref(active), None)]
    assert await users(w, ref(other)) == ()
    # A task type with a candidate only: nothing is selected and the gate waits for a person.
    task, member = w.target("task", "tsk"), requirement(w)
    alone = await register(
        w, t.gates, task, spec(w, "survey"), (member,), m.LifecycleStatus.CANDIDATE, slots("other")
    )
    step = gate(w, task)
    assert (await t.gates.evaluate(w.request(), step)).decision == "awaiting_input"
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert await configured(unit, task) == Configured()
    held = await t.context.projection(w.request(), project(w, task, step.stage, t.adapter))
    assert isinstance(held.result, m.ContextBlock) and held.recorded == ()
    assert await users(w, ref(other)) == ()
    # Positive control: promotion keeps the selectors, and the same profile now selects.
    promoted = await profiles.promote(w.request(), reference(alone))
    assert promoted.knowledge == slots("other")
    assert (await t.gates.evaluate(w.request(), step)).decision == "ready"
    cmd = project(w, task, step.stage, t.adapter)
    package, record = await selected(t, w, cmd=cmd)
    assert record.profile == reference(promoted)
    assert outcomes(record) == [("other", "used", ref(other), None)]
    assert {i.knowledge for i in package.items} == {ref(other)}


@pytest.mark.case("knowledge-selector-refusals")
async def test_a_refused_selection_contributes_nothing_and_the_stage_goes_on(world, monkeypatch):
    """Each refused or empty slot is recorded with its code; the usable slot still contributes.
    A failure that is no refusal fails the stage and stores nothing."""
    w = world
    t = await scene(w, slots("nothing", "derived", "noticed", "inspection"))
    active, parent = await t.publish(), await t.publish("parent")
    derived = await t.publish("derived", dependencies=(ref(parent),))
    noticed = await t.publish("noticed")
    await t.case.service.execute(
        w.request(), command(w, w.ctx, m.RevokeKnowledge, item=ref(parent), reason="Withdrawn.")
    )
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
    use = t.context.knowledge.use

    async def broken(ctx, consumer, scope, series, check=None):
        if series == "noticed":
            raise StorageConflict("Knowledge publication changed.")
        return await use(ctx, consumer, scope, series, check)

    monkeypatch.setattr(t.context.knowledge, "use", broken)
    cmd = project(w, t.task, t.stage, t.adapter)
    with pytest.raises(StorageConflict, match="publication changed"):
        await t.context.projection(w.request(), cmd)
    assert await stored(w) == 0
    monkeypatch.setattr(t.context.knowledge, "use", use)
    package, record = await selected(t, w, cmd=cmd)
    assert outcomes(record) == [
        ("nothing", "empty", None, None),
        ("derived", "refused", None, "dependency-stopped"),
        ("noticed", "refused", None, "notice-outstanding"),
        ("inspection", "used", ref(active), None),
    ]
    assert {i.knowledge for i in package.items} == {ref(active)}
    assert [await users(w, ref(i)) for i in (derived, noticed)] == [(), ()]
    assert "Withdrawn" not in record.model_dump_json()
    # A profile that selects needs a reader; one that does not is recorded as such.
    t.context.knowledge = None
    with pytest.raises(ConfigurationError, match="no reader"):
        await t.context.project(w.request(), project(w, t.task, t.stage, t.adapter))
    plain = revise(t.profile, revision=2, knowledge=())
    await t.gates.profiles.install(w.request(), plain)
    await t.gates.evaluate(w.request(), gate(w, t.task))
    package, record = await selected(t, w)
    assert record.rows == () and record.profile == reference(plain)
    assert package.items and not [i for i in package.items if i.knowledge]


@pytest.mark.case("knowledge-selector-replay-and-readers")
async def test_a_replay_admits_again_and_codes_need_the_whole_package(world):
    """A stored projection returns only while its item may be used. A denied selection names its
    decision; readers without the whole package see neither the item nor the code."""
    w = world
    t = await scene(w, slots("inspection"))
    active = await t.publish()
    ctx, cmd = w.request(), project(w, t.task, t.stage, t.adapter)
    first = await selected(t, w, ctx=ctx, cmd=cmd)
    assert outcomes(first[1]) == [("inspection", "used", ref(active), None)]
    assert await selected(t, w, ctx=ctx, cmd=cmd) == first and await stored(w) == 1
    people = {}
    for name in ("reader", "partial"):
        people[name] = w.target(prefix="pri")
        await w.identity.create_principal(w.request(), people[name], name.title(), ())

    known = {t.context.destinations[t.adapter].resource.id: "restricted"}

    def forbid(name, action, principal):
        when = [{"attribute": "principal.id", "op": "equals", "value": principal}]
        return {"id": name, "effect": "forbid", "action": action, "when": when}

    await w.install(
        permit("*"),
        forbid("no-use", "knowledge.use", w.ctx.principal),
        forbid("no-explain", "policy.explain", people["reader"].id),
        forbid("no-source", "source.read", people["partial"].id),
        destinations=known,
    )
    # The same request no longer returns the package; a new one is built without the item.
    with pytest.raises(MissingRecord, match=r"^Context unavailable\.$"):
        await t.context.project(ctx, cmd)
    package, record = await selected(t, w)
    assert outcomes(record) == [("inspection", "refused", None, "policy-denied")]
    assert package.items and not [i for i in package.items if i.knowledge]
    decision = await row(w, m.PolicyDecision, record.rows[0].decision)
    assert (decision.action, decision.effect) == ("knowledge.use", "deny")
    views = {}
    for name, principal in (("author", w.ctx.principal), *((n, p.id) for n, p in people.items())):
        reader = w.request(replace(w.ctx, principal=principal))
        shown = await t.context.selections(reader, t.task)
        assert [v.context for v in shown] == [context_ref(first[0]), context_ref(package)]
        views[name] = [(r.outcome, r.item, r.reason, r.decision) for v in shown for r in v.rows]
    used, denied = ("used", ref(active), None, None), ("refused", None, "policy-denied")
    assert views["author"] == [used, (*denied, record.rows[0].decision)]
    assert views["reader"] == [used, (*denied, None)]
    assert views["partial"] == [
        ("used", None, None, None),
        ("refused", None, "knowledge_notice", None),
    ]
    # Positive control: with the permission back, the first request returns its package again.
    await w.install(permit("*"), destinations=known)
    assert await selected(t, w, ctx=ctx, cmd=cmd) == first
    assert await stored(w) == 2 and await w.chain() > 0
