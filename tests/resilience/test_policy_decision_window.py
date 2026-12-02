"""Decision linearization, concurrent compilation and stable administrative deadlines."""

import asyncio
from dataclasses import replace

import anyio
import pytest

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.kernel.errors import EAIEFError, PolicyDenied
from eaief.model import JsonObject
from eaief.ports import transaction
from eaief.services.policy import Enforcement
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.resilience,
    pytest.mark.ac("WP04-A2"),
    pytest.mark.case("decision-commit-window"),
]


async def test_six_slow_decisions_overlap_and_load_revision_once(world):
    await world.install(permit("read"))
    loads, raw = [], []

    class Measured(BuiltinEngine):
        async def load(self, ctx, document):
            loads.append(ctx.tenant)
            await anyio.lowlevel.checkpoint()
            await super().load(ctx, document)

        async def decide(self, ctx, req):
            await anyio.sleep(1)
            result = await super().decide(ctx, req)
            raw.append(result.effect)
            return result

    service = Enforcement(
        world.database.store, world.database.clock, lambda: Measured(world.database.clock)
    )
    start = anyio.current_time()
    results = await asyncio.gather(
        *(service.enforce(world.ctx, "read", world.tenant) for _ in range(6)),
        return_exceptions=True,
    )
    elapsed = anyio.current_time() - start
    delivered = [getattr(result, "effect", type(result).__name__) for result in results]
    assert (delivered, len(raw), len(loads)) == (["permit"] * 6, 6, 1), (
        delivered,
        raw,
        loads,
        elapsed,
    )
    assert elapsed < 2.5, elapsed


@pytest.mark.parametrize(
    "mutation", ["unrelated-write", "activation", "remove-role", "disable-principal"]
)
async def test_writer_can_change_state_before_inflight_decision_commits(world, mutation):
    rule = permit(
        "read", when=[{"attribute": "principal.roles", "op": "contains", "value": "reader"}]
    )
    await world.install(rule)
    await world.identity.set_role(world.request(), world.tenant, "reader", True)
    reader = world.target(prefix="pri")
    await world.identity.create_principal(world.request(), reader, "Reader", ("reader",))
    ctx = await world.authenticate((await world.identity.issue_key(world.request(), reader)).take())
    entered, resume = asyncio.Event(), asyncio.Event()
    raw = []

    class Paused(BuiltinEngine):
        async def decide(self, ctx, req):
            result = await super().decide(ctx, req)
            raw.append(result.effect)
            entered.set()
            await resume.wait()
            return result

    service = Enforcement(
        world.database.store, world.database.clock, lambda: Paused(world.database.clock)
    )
    task = asyncio.create_task(service.enforce(ctx, "read", world.tenant))
    try:
        with anyio.fail_after(3):
            await entered.wait()
        with anyio.move_on_after(1.5) as change:
            if mutation == "unrelated-write":
                async with transaction(world.database.store, world.ctx) as unit:
                    await (await unit.security()).put(
                        "example", "status", JsonObject({"ready": True})
                    )
            elif mutation == "activation":
                from eaief.model.policy import epoch
                from eaief.services.policy import default_bundle

                await world.policies.activate(
                    world.request(), world.tenant, epoch(default_bundle())
                )
            elif mutation == "remove-role":
                await world.identity.assign_roles(world.request(), reader, ())
            else:
                await world.identity.set_enabled(world.request(), reader, False)
    finally:
        resume.set()
        (outcome,) = await asyncio.gather(task, return_exceptions=True)
    assert not change.cancel_called, (mutation, raw, getattr(outcome, "effect", None))
    assert raw[0] == "permit"
    if mutation == "unrelated-write":
        assert outcome.effect == "permit"
    else:
        assert isinstance(outcome, PolicyDenied)
        stored, audit, _ = await world.evidence(outcome.decision)
        assert stored.effect == audit.outcome == "deny"
        assert (
            await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
        ).effect == "permit"


@pytest.mark.parametrize("operation", ["change", "bootstrap"])
async def test_administrative_deadline_is_a_stable_problem_and_rolls_back(
    world, monkeypatch, operation
):
    ctx = (
        replace(world.ctx, tenant=world.service.ids.new("ten"))
        if operation == "bootstrap"
        else world.request()
    )
    before = await world.chain()
    service = world.service
    old_issue = world.identity._issue

    async def block(*_):
        await anyio.sleep_forever()

    async def stage(unit):
        await (await unit.security()).put("example", "staged", JsonObject({"ready": True}))
        return await block()

    service.timeout = 0.3
    if operation == "bootstrap":
        monkeypatch.setattr(world.identity, "_issue", block)
    with pytest.raises(EAIEFError) as found:
        if operation == "bootstrap":
            await world.identity.bootstrap(ctx, "Annex", "Steward")
        else:
            await service.change(ctx, "admin.role.set", world.tenant, JsonObject({}), stage)
    assert found.value.problem_details()["type"] == "urn:eaief:problem:operation-timeout"
    service.timeout = 5
    async with transaction(world.database.store, ctx, False) as unit:
        state = await unit.security()
        assert await state.get("example", "staged") is None
        if operation == "bootstrap":
            assert await state.get("principal", ctx.principal) is None
    assert await world.chain() == before + int(operation == "change")
    if operation == "bootstrap":
        monkeypatch.setattr(world.identity, "_issue", old_issue)
        initial = await world.identity.bootstrap(ctx, "Annex", "Steward")
        assert (
            await world.authenticate(initial.key.take(), tenant=ctx.tenant)
        ).principal == ctx.principal
    else:
        await world.identity.set_role(world.request(), world.tenant, "operator", True)
