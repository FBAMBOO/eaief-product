"""Exercise rejected inputs at the public service boundary, including valid controls."""

from dataclasses import asdict

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.model import ActionIntent, JsonObject, Plan
from eaief.ports import transaction
from tests.governed_actions import setup, validated
from tests.storage.examples import changed
from tests.unit.test_governed_action_validation import descriptor

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.mark.ac("WP12-A1")
@pytest.mark.case("register-malformed-or-unknown")
async def test_invalid_descriptor_and_unknown_adapter_are_refused_without_registration(world):
    w = world
    c = await setup(w)
    for field in ("input_schema", "output_schema"):
        value = descriptor(c.ex, **{field: JsonObject({"type": "missing"})})
        with pytest.raises(InvalidValue):
            await c.registry.register(w.request(), c.registration(value))
        with pytest.raises(MissingRecord):
            await c.registry.resolve(w.request(), c.ref("capability", value))
    cap = descriptor(c.ex)
    absent = w.target("adapter", "adp")
    with pytest.raises(MissingRecord):
        await c.registry.register(w.request(), changed(c.registration(cap), adapter=asdict(absent)))
    with pytest.raises(InvalidValue):
        await c.registry.register(w.request(), c.registration(changed(cap, adapter=asdict(absent))))
    assert await c.registry.register(w.request(), c.registration(cap)) == c.ref("capability", cap)


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("plan-graph-and-profile-rejections")
async def test_invalid_proposals_and_unsatisfied_profile_are_audited(world):
    c = await setup(world)
    w = c.world
    original = c.plan.model_dump(mode="json")["steps"][0]
    for steps, error in (
        ([original, original], InvalidValue),
        ([original | {"dependencies": ["missing"]}], InvalidValue),
        ([original | {"dependencies": [original["key"]]}], InvalidValue),
        ([original | {"capability": asdict(w.target("capability", "cap"))}], MissingRecord),
    ):
        with pytest.raises(error):
            await c.planning.propose(w.request(), c.proposed(changed(c.plan, steps=steps)))
    empty = changed(c.plan, steps=[original | {"criteria": []}])
    await c.planning.propose(w.request(), c.proposed(empty))
    await c.planning.install_profile(
        w.request(), c.profile, JsonObject({"checks": ["step_criteria"]})
    )
    with pytest.raises(InvalidValue, match="criteria"):
        await c.planning.validate(w.request(), c.validation(empty))
    with pytest.raises(InvalidValue):
        await c.admission.admit(w.request(), c.execution(c.intent()))
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert await (await unit.repository(Plan)).count() == 1


@pytest.mark.ac("WP12-A3")
@pytest.mark.case("intent-exact-binding-and-request-replay")
async def test_step_schema_scope_identity_and_request_id_fail_closed(world):
    w = world
    c = await validated(w)
    intent = c.intent()
    for values in (
        {"step": "other"},
        {"step": None},
        {"scope": None},
        {"data_classification": None},
        {"task": asdict(w.target("task", "tsk"))},
        {"capability": asdict(w.target("capability", "cap"))},
        {"target": asdict(intent.target) | {"tenant": "elsewhere"}},
        {"parameters": {"reading": "invalid"}},
    ):
        with pytest.raises((InvalidValue, MissingRecord)):
            await c.admission.admit(w.request(), c.execution(changed(intent, **values)))
    ctx = w.request()
    first = await c.admission.admit(ctx, c.execution(intent))
    alias = changed(intent, id=c.ex.ids.new("act"))
    assert await c.admission.admit(w.request(), c.execution(alias)) == first
    for record in (intent, alias):
        with pytest.raises(StorageConflict):
            await c.admission.admit(
                w.request(), c.execution(changed(record, idempotency_key="new action"))
            )
    with pytest.raises(StorageConflict):
        await c.admission.admit(ctx, c.execution(changed(intent, expected_effect=digest("other"))))
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert await (await unit.repository(ActionIntent)).count() == 1

    # A digest-valid index document with a malformed profile reference is a storage fault.
    from eaief.kernel.errors import StorageIntegrity
    from eaief.ports.action_storage import ActionLink, action_data

    owner = digest(asdict(intent.plan))
    async with transaction(w.database.store, w.ctx) as unit:
        links = await action_data(unit)
        prior = await links.latest("plan-validation", owner)
        await links.append(
            "plan-validation",
            owner,
            ActionLink(
                prior.sequence + 1,
                prior.target,
                JsonObject({"profile": {"kind": "other_registered"}}),
            ),
        )
    with pytest.raises(StorageIntegrity):
        await c.admission.admit(w.request(), c.execution(intent))


@pytest.mark.ac("WP12-A1")
@pytest.mark.case("unauthorised-capability-is-not-fetched")
async def test_access_precedes_loading_a_stored_descriptor(world, monkeypatch):
    from eaief.services.capabilities import registry
    from eaief.services.planning import intents
    from tests.policy.examples import permit

    c = await validated(world)
    calls = []
    original = registry.registered

    async def observe(unit, target):
        calls.append(target)
        return await original(unit, target)

    monkeypatch.setattr(registry, "registered", observe)
    monkeypatch.setattr(intents, "registered", observe)
    assert (await c.registry.resolve(world.request(), c.cap)).id == c.cap.id
    assert calls
    calls.clear()
    await world.install(
        permit("*"), {"id": "deny-use", "effect": "forbid", "action": "capability.use"}
    )
    with pytest.raises(MissingRecord):
        await c.admission.admit(world.request(), c.execution(c.intent()))
    assert calls == []
    await world.install(permit("*"))
    assert await c.admission.admit(world.request(), c.execution(c.intent()))
    assert calls
