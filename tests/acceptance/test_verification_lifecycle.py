"""Read governed answer bytes against current access and store decisions atomically."""

import json
from dataclasses import replace
from types import SimpleNamespace

import anyio
import pytest
from sqlalchemy import select

from eaief.adapters.storage.schema import outbox
from eaief.kernel.errors import StorageConflict
from eaief.ports import transaction
from eaief.ports.delivery_storage import delivery_data
from eaief.services.verification import DeliveryGate
from tests.acceptance.test_context_lifecycle import build_s1
from tests.acceptance.test_context_projection import command
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe, record_verification
from tests.requirements.examples import gate, register, requirement, spec
from tests.storage.examples import bind_admin

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("delivery-lifecycle"),
]


@pytest.mark.parametrize("dependency", ["echoed", "package-only", "intact"])
async def test_echoed_answers_follow_their_stored_dependencies(
    world, tmp_path, monkeypatch, dependency
):
    w = world
    case = await build_s1(w, tmp_path, monkeypatch)
    delivery = DeliveryGate(await record_verification(case.context, case.catalog, w))
    task, specification, package = case.task, case.package.specification, case.package
    if dependency == "intact":
        task = w.target("task", "tsk")
        specification = spec(w, kind="Verify the card", left="Willow", right="Storage")
        gates = case.context.requirements
        await register(
            w, gates, task, specification, (requirement(w, left="Willow", right="Storage"),)
        )
        g = gate(w, task)
        assert (await gates.evaluate(w.request(), g)).decision == "ready"
        package = await case.context.project(w.request(), command(w, task, g.stage, case.adapter))
        assert [i.text for i in package.items] == [case.card]
    t = SimpleNamespace(w=w, task=task, s=specification, package=package, gate=delivery)
    predicate, content = (
        ("manual", case.manual) if dependency == "echoed" else ("inspection", case.card)
    )
    text = raw(part(t, predicate=predicate, value=content))
    obs = await observe(w, case.context, case.adapter, package, text)
    ref, row, _, _ = await publish(t, release(t, obs))
    assert row.raw_answer == row.delivered_answer == text and row.disposition == "released"
    visitor = replace(w.ctx, principal=case.visitor.id)

    async def check(caller, show_delivered, show_raw):
        ordinary = await delivery.reader.read(w.request(caller), task, ref)
        detailed = await delivery.reader.read(w.request(caller), task, ref, raw=True)
        assert not hasattr(ordinary, "raw_answer")
        assert (
            ordinary.delivered_answer
            == detailed.delivered_answer
            == (text if show_delivered else None)
        )
        assert detailed.raw_answer == (text if show_raw else None)
        if not show_raw:
            assert ordinary.reasons == ("released",)

    after = (dependency != "echoed", dependency == "intact")
    await check(visitor, True, True)
    await w.identity.assign_roles(w.request(), case.visitor, ())
    await check(visitor, *after)
    await check(w.ctx, True, True)
    case.path.unlink()
    await case.catalog.ingest(await case.catalog.sources.current(w.request(), case.source))
    for caller in (w.ctx, visitor):
        await check(caller, *after)
    async with transaction(w.database.store, w.ctx, False) as unit:
        reread = await (await delivery_data(unit)).get(ref)
        assert reread == row and reread.digest == row.digest


async def test_delivery_transaction_and_concurrent_request(world, monkeypatch):
    w = world
    t = await scene(w)
    text = raw(part(t))
    obs = await observe(w, t.ctx, t.adapter, t.package, text)
    cmd = release(t, obs)
    original = t.gate._notice

    async def events():
        async with w.database.admin.begin() as conn:
            await bind_admin(conn, w.ctx)
            wires = await conn.scalars(select(outbox.c.wire).where(outbox.c.tenant == w.ctx.tenant))
            return sorted(
                d["type"]
                for wire in wires
                if (d := json.loads(wire))["source"] == "urn:eaief:verification"
            )

    async def interrupted(unit, ctx, name, subject, disposition, joints):
        if name == "result.released":
            raise StorageConflict("Injected publication failure")
        await original(unit, ctx, name, subject, disposition, joints)

    with monkeypatch.context() as patch:
        patch.setattr(t.gate, "_notice", interrupted)
        with pytest.raises(StorageConflict, match="Injected publication failure"):
            await t.gate.release(w.request(), cmd)
    assert not await t.gate.reader.versions(w.request(), t.task) and not await events()
    results = []

    async def same_request():
        results.append(await t.gate.release(w.request(), cmd))

    async with anyio.create_task_group() as group:
        group.start_soon(same_request)
        group.start_soon(same_request)
    assert len(results) == 2 and results[0] == results[1]
    assert await t.gate.reader.versions(w.request(), t.task) == (results[0],)
    assert await events() == ["eaief.result.released.v1", "eaief.validation.completed.v1"]
    blank = await observe(w, t.ctx, t.adapter, t.package, "")
    _, held, _, _ = await publish(t, release(t, blank))
    assert held.disposition == "withheld" and held.previous == results[0]
    assert await events() == [
        "eaief.result.released.v1",
        "eaief.validation.completed.v1",
        "eaief.validation.completed.v1",
    ]
