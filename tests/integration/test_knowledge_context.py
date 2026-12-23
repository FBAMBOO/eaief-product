"""A stopped knowledge item invalidates the context packages built on it (229.29)."""

from dataclasses import asdict, replace

import pytest

from eaief import model as m
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import MissingRecord, StorageConflict
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.context import selection
from eaief.services.knowledge import KnowledgeUse
from eaief.services.knowledge.records import ref
from eaief.services.task_knowledge import OUTSTANDING
from tests.acceptance.test_context_lifecycle import events
from tests.acceptance.test_context_projection import command as project
from tests.acceptance.test_context_projection import service
from tests.catalog.examples import finding, witnesses
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, TEXT, provider
from tests.integration.test_knowledge_ordering import RULES, command, prepare
from tests.requirements.examples import gate, register, requirement, source, spec, workshop
from tests.security.test_provider_transport import Keys, peer

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("AC-15")]


async def invalid(w, package):
    async with transaction(w.database.store, w.ctx, False) as unit:
        state = await unit.security()
        return await state.get("context-invalidated", digest(asdict(package)))


@pytest.mark.case("knowledge-stop-invalidates-context")
@pytest.mark.parametrize("stop", ["revoked", "superseded"])
async def test_a_stopped_item_invalidates_every_package_built_on_it(world, monkeypatch, stop):
    w = world
    catalog, gates = await workshop(w)
    context, adapter = await service(w, gates)
    context.destinations[adapter] = replace(context.destinations[adapter], model=MODEL)
    task = w.target("task", "tsk")
    specification = spec(w)
    await register(w, gates, task, specification, (requirement(w),))
    await source(
        catalog,
        {"record": finding(specification.subjects, "The kiln record is final.")},
        specification.subjects,
    )
    catalog.later()
    step = gate(w, task)
    assert (await gates.evaluate(w.request(), step)).decision == "ready"
    [(evidence, key)] = await witnesses(w)
    case = await prepare(w, evidence, key)
    active = await case.promote(await case.ready(), 2)
    # The control package is built before the task uses the item and carries no knowledge.
    plain = context_ref(await context.project(w.request(), project(w, task, step.stage, adapter)))
    admitted = await KnowledgeUse(w.service, RULES).use(
        w.request(), task, active.scope, "inspection"
    )
    assert admitted is not None and admitted.item == active
    # Stand-in for the configured selector (not yet wired, 229.25): the item reaches the
    # package as the existing evidence item, bound to the exact knowledge revision.
    original = selection.evidence_segments

    async def bound(*args, **kwargs):
        cited = await original(*args, **kwargs)
        items = tuple(
            replace_item(i, ref(admitted.item)) if i.evidence == key else i for i in cited.items
        )
        return replace(cited, items=items)

    monkeypatch.setattr(selection, "evidence_segments", bound)
    built = await context.project(w.request(), project(w, task, step.stage, adapter))
    monkeypatch.setattr(selection, "evidence_segments", original)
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
            await live.complete_context(w.request(), task, step.stage, adapter, package)
        assert not connections
        if stop == "revoked":
            # The task itself used the item: its next call waits for re-evaluation (229.31).
            with pytest.raises(StorageConflict, match=f"^{OUTSTANDING}$"):
                await live.complete_context(w.request(), task, step.stage, adapter, plain)
            assert not connections
            # Stand-in for RUN-05's re-evaluation: the mark is settled. The invalidated package
            # stays refused; the package without the item reaches the model (positive control).
            async with transaction(w.database.store, w.ctx) as unit:
                data = await knowledge_data(unit)
                await data.settle(task, await data.through(task))
            with pytest.raises(MissingRecord, match=r"^The package is invalidated\.$"):
                await live.complete_context(w.request(), task, step.stage, adapter, package)
            call = live.complete_context(w.request(), task, step.stage, adapter, plain)
            assert (await call).text == TEXT and len(connections) == len(received) == 1
    async with transaction(w.database.store, w.ctx, False) as unit:
        [notice] = await (await unit.repository(m.InvalidationNotice)).list()
    assert notice.cause == ref(active) and package in notice.affected
    assert {(e.target, e.status) for e in notice.effects if e.target.kind == "context"} == {
        (package, "done")
    }
    assert await w.chain() > 0


def replace_item(item, knowledge):
    wire = item.model_dump(mode="json") | {"knowledge": asdict(knowledge)}
    return type(item).model_validate_json(canonical_json(wire))
