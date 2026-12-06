"""Governed invalidation stays inside the caller's tenant and the referenced dependencies."""

from dataclasses import asdict, replace

import pytest

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import MissingRecord
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.services.context.invalidation import invalidate
from tests.acceptance.test_context_lifecycle import build_s1, events
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, TEXT, provider
from tests.policy.examples import make_world
from tests.requirements.examples import gate, register, requirement, source, spec, workshop
from tests.security.test_provider_transport import Keys, peer

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08"), pytest.mark.anyio]


@pytest.mark.case("same-source-id-independent-tenant-invalidation")
async def test_matching_source_identifier_in_two_tenants(world, tmp_path, monkeypatch):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    context, adapter, task, g, pack, permanent = (
        case.context,
        case.adapter,
        case.task,
        case.gate,
        case.package,
        case.sibling,
    )
    ref = context_ref(pack)
    second = await make_world(w.database)
    catalog, gates = await workshop(second)
    independent, other_adapter = await service(second, gates)
    independent.destinations[other_adapter] = replace(
        independent.destinations[other_adapter], model=MODEL
    )
    other = second.target("task", "tsk")
    specification = spec(second)
    await register(second, gates, other, specification, (requirement(second),))
    ordinary = second.target

    def aligned(kind="other_registered", prefix="obj"):
        if kind == "source":
            return replace(permanent, tenant=second.ctx.tenant, revision=1)
        return ordinary(kind, prefix)

    monkeypatch.setattr(second, "target", aligned)
    other_source = await source(
        catalog,
        {"record": finding(specification.subjects, "The second tenant kept its record.")},
        specification.subjects,
    )
    catalog.later()
    step = gate(second, other)
    assert (await gates.evaluate(second.request(), step)).decision == "ready"
    other_ref = context_ref(
        await independent.project(
            second.request(), command(second, other, step.stage, other_adapter)
        )
    )
    assert permanent.id == other_source.id and permanent.tenant != other_source.tenant
    with pytest.raises(MissingRecord, match="Context dependency unavailable"):
        await independent.invalidate(second.request(), permanent, "revoked")

    async def marks(owner, refs):
        async with transaction(owner.database.store, owner.ctx, False) as unit:
            state = await unit.security()
            return [
                await state.get("context-invalidated", digest(asdict(r))) is not None for r in refs
            ]

    with pytest.raises(MissingRecord, match=r"^Context dependency unavailable\.$"):
        async with transaction(second.database.store, second.ctx) as unit:
            await invalidate(
                unit,
                second.ctx,
                permanent,
                "revoked",
                second.service.ids,
                second.database.clock.now(),
            )
    assert await marks(w, (ref, case.independent_package)) == [False, False]
    assert await marks(second, (other_ref,)) == [False]
    assert await events(w) == await events(second) == []
    async with peer() as (url, received, replies, connections):
        live = provider(w, context.destinations[adapter].resource, url, Keys())
        live.context_inputs = context
        replies.append((200, canonical_json(EXCHANGE["response"])))
        assert (await live.complete_context(w.request(), task, g.stage, adapter, ref)).text == TEXT
        assert await context.invalidate(w.request(), permanent, "revoked") == (ref,)
        assert await context.invalidate(w.request(), permanent, "revoked") == ()
        assert await events(w) == [asdict(ref)] and await events(second) == []
        # The source ACL, visible evidence and egress decision still admit the same bytes.
        view = await context.reopen(w.request(), task, ref)
        assert view.invalidated and tuple(v.item for v in view.items) == pack.items
        replies.append((200, canonical_json(EXCHANGE["response"])))
        with pytest.raises(MissingRecord, match=r"^The package is invalidated\.$"):
            await live.complete_context(w.request(), task, g.stage, adapter, ref)
        assert len(connections) == len(received) == 1
    assert not (await independent.reopen(second.request(), other, other_ref)).invalidated
    async with peer() as (url, received, replies, connections):
        live = provider(second, independent.destinations[other_adapter].resource, url, Keys())
        live.context_inputs = independent
        replies.append((200, canonical_json(EXCHANGE["response"])))
        assert (
            await live.complete_context(
                second.request(), other, step.stage, other_adapter, other_ref
            )
        ).text == TEXT
        assert len(connections) == len(received) == 1
    async with transaction(second.database.store, second.ctx) as unit:
        assert await invalidate(
            unit,
            second.ctx,
            other_source,
            "revoked",
            second.service.ids,
            second.database.clock.now(),
        ) == (other_ref,)
    assert await marks(w, (ref, case.independent_package)) == [True, False]
    assert await marks(second, (other_ref,)) == [True]
    assert await events(w) == [asdict(ref)] and await events(second) == [asdict(other_ref)]


@pytest.mark.case("catalogue-withdrawal-and-supersession-invalidate-original")
@pytest.mark.parametrize("status", ["withdrawn", "final"], ids=["withdrawal", "supersession"])
async def test_catalogue_closure_marks_previous_packages(world, tmp_path, monkeypatch, status):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    cat, context, task, pack, src, path = (
        case.catalog,
        case.context,
        case.task,
        case.package,
        case.source,
        case.path,
    )
    import json

    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(status=status, conclusion="The workshop manual has a new edition.")
    path.write_text(json.dumps(record), encoding="utf-8")
    cat.later()
    await cat.ingest(src)
    assert await events(w) == []
    await cat.derive(src)
    ref = context_ref(pack)
    assert await events(w) == [asdict(ref)]
    assert (await context.reopen(w.request(), task, ref)).invalidated
    assert not (
        await context.reopen(w.request(), case.independent_task, case.independent_package)
    ).invalidated
    assert await cat.derive(src) == 0 and await events(w) == [asdict(ref)]
