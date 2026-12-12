"""Read the durable result, validation audit and notices independently of the service return."""

from dataclasses import asdict

import pytest

from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, MissingRecord, PolicyDenied, StorageConflict
from eaief.model import (
    ActionIntent,
    Capability,
    Execution,
    JsonObject,
    PolicyAuditRecord,
    Validation,
)
from eaief.model.state_machines import ExecutionState
from eaief.ports import transaction
from eaief.ports.action_storage import ActionLink, action_data
from eaief.services.planning import action_digest
from tests.governed_actions import setup, validated
from tests.policy.examples import permit
from tests.storage.examples import changed
from tests.unit.test_governed_action_validation import descriptor

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio]


async def evidence(w):
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        attempts = await (await unit.repository(Validation)).list()
        audits = await (await unit.repository(PolicyAuditRecord)).list()
        chain = await (await unit.audit()).verify()
    return attempts, [a.details.unpack() for a in audits], chain


@pytest.mark.ac("WP12-A1")
@pytest.mark.case("durable-visible-revision")
async def test_only_registered_exact_revisions_are_visible_under_current_permissions(world):
    w = world
    c = await setup(w)
    first = await c.registry.resolve(w.request(), c.cap)
    assert first.adapter == c.ref("adapter", c.manifest)
    assert first.permissions == ("observations.record",)
    updated = changed(first, revision=2, supports_idempotency=True)
    command = c.registration(updated)
    new = await c.registry.register(w.request(), command)
    assert new == await c.registry.register(w.request(), command)
    assert (await c.registry.resolve(w.request(), new)).supports_idempotency
    assert not (await c.registry.resolve(w.request(), c.cap)).supports_idempotency
    unregistered = descriptor(c.ex)
    async with transaction(w.database.store, w.ctx) as unit:
        await (await unit.repository(Capability)).append(unregistered, 0)
    with pytest.raises(MissingRecord):
        await c.registry.resolve(w.request(), c.ref("capability", unregistered))
    await w.install(
        permit("*"), {"id": "deny-record", "effect": "forbid", "action": "observations.record"}
    )
    with pytest.raises(MissingRecord):
        await c.registry.resolve(w.request(), c.cap)
    with pytest.raises(MissingRecord):
        await c.planning.propose(w.request(), c.proposed())


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("explicit-validation-current-head-profile-and-notice")
async def test_success_failure_revalidation_and_replacement_are_exact(world):
    w = world
    c = await setup(w)
    proposed = c.proposed()
    assert await c.planning.propose(w.request(), proposed) == await c.planning.propose(
        w.request(), proposed
    )
    with pytest.raises(InvalidValue, match="successful validation"):
        await c.admission.admit(w.request(), c.execution(c.intent()))
    missing = c.validation()
    with pytest.raises(MissingRecord):
        await c.planning.validate(w.request(), missing)
    with pytest.raises(MissingRecord):
        await c.planning.validate(w.request(), missing)
    for bad in ({"checks": ["unknown"]}, {"checks": [], "expression": "sample.path"}):
        with pytest.raises(InvalidValue):
            await c.planning.install_profile(w.request(), c.profile, JsonObject(bad))
    await c.planning.install_profile(w.request(), c.profile, JsonObject({"checks": []}))
    valid = c.validation()
    proof = await c.planning.validate(w.request(), valid)
    assert await c.planning.validate(w.request(), valid) == proof
    assert (
        await c.admission.admit(w.request(), c.execution(c.intent()))
    ).kind == "other_registered"
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        row = await (await unit.repository(Validation)).get(proof)
        assert row.outcome == "passed" and row.target == valid.plan
    await w.install(
        permit("*"), {"id": "deny-profile", "action": "plan.profile.read", "effect": "forbid"}
    )
    with pytest.raises(MissingRecord):
        await c.planning.validate(w.request(), c.validation())
    await w.install(permit("*"))
    with pytest.raises(InvalidValue, match="successful validation"):
        await c.admission.admit(w.request(), c.execution(c.intent()))
    await c.planning.validate(w.request(), c.validation())
    successor = changed(c.plan, revision=2, previous=asdict(valid.plan))
    await c.planning.propose(w.request(), c.proposed(successor))
    with pytest.raises(StorageConflict):
        await c.admission.admit(w.request(), c.execution(c.intent()))
    with pytest.raises(InvalidValue, match="successful validation"):
        await c.admission.admit(w.request(), c.execution(c.intent(plan=c.ref("plan", successor))))
    attempts, audits, chain = await evidence(w)
    assert sum(v.target == valid.plan and v.outcome == "passed" for v in attempts) == 2
    assert sum(v.target == valid.plan and v.outcome == "failed" for v in attempts) == 2
    assert any(a.get("operation_outcome") == "refused" for a in audits) and chain > 0
    # The outbox is observed separately from the service and the immutable validation rows.
    from sqlalchemy import select

    from eaief.adapters.storage.schema import outbox
    from eaief.model import Event

    async with transaction(w.database.store, w.ctx, write=False) as unit:
        events = [
            Event.model_validate_json(raw)
            for raw in (
                await unit.scope.db.execute(
                    select(outbox.c.wire).where(outbox.c.tenant == w.ctx.tenant)
                )
            ).scalars()
        ]
    notices = [e for e in events if e.type == "eaief.plan.validated.v1"]
    assert len(notices) == 2
    assert {e.data.evidence[1].id for e in notices} == {
        v.id for v in attempts if v.outcome == "passed"
    }


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("present-capability-permission")
async def test_validation_checks_capability_access_again_after_proposal(world):
    w = world
    c = await validated(w)
    await w.install(
        permit("*"), {"id": "deny-capability", "action": "capability.use", "effect": "forbid"}
    )
    with pytest.raises(MissingRecord):
        await c.planning.validate(w.request(), c.validation())
    await w.install(permit("*"))
    with pytest.raises(InvalidValue, match="successful validation"):
        await c.admission.admit(w.request(), c.execution(c.intent()))
    await c.planning.validate(w.request(), c.validation())
    assert await c.admission.admit(w.request(), c.execution(c.intent()))


@pytest.mark.ac("WP12-A3")
@pytest.mark.case("action-key-keeps-security-context")
@pytest.mark.parametrize(
    ("field", "new_value"), [("data_classification", "public"), ("scope", "all instruments")]
)
async def test_same_key_and_action_digest_with_changed_policy_input_refuses_and_records(
    world, field, new_value
):
    w = world
    c = await validated(w)
    first = c.intent()
    ctx = w.request()
    command = c.execution(first)
    ref = await c.admission.admit(ctx, command)
    async with transaction(w.database.store, w.ctx) as unit:
        stored = await (await unit.repository(ActionIntent)).get(ref)
        assert (
            stored.action_digest == action_digest(first) and stored.digest != stored.action_digest
        )
        execution = Execution(
            **c.ex.envelope("exe"),
            intent=ref,
            plan=first.plan,
            decision=w.target("policy_decision", "pol"),
            approvals=(),
            state=ExecutionState.QUEUED,
            idempotency_key=first.idempotency_key,
            fence=1,
        )
        await (await unit.repository(Execution)).append(execution, 0)
        exe = c.ref("execution", execution)
        await (await action_data(unit)).append(
            "intent-execution", ref.id, ActionLink(ref.revision, exe, JsonObject({}))
        )
    assert await c.admission.admit(ctx, command) == exe
    changed_intent = changed(first, **{field: new_value})
    assert action_digest(first) == action_digest(changed_intent)
    for modified in (changed_intent, changed(first, expected_effect=digest("changed"))):
        with pytest.raises(StorageConflict):
            await c.admission.admit(w.request(), c.execution(modified))
    with pytest.raises(InvalidValue, match="supplied action digest"):
        await c.admission.admit(
            w.request(), c.execution(changed(first, action_digest=digest("untrusted")))
        )
    assert (
        await c.admission.admit(
            w.request(), c.execution(changed(first, action_digest=stored.action_digest))
        )
        == exe
    )
    attempts, audits, chain = await evidence(w)
    assert sum(v.outcome == "failed" for v in attempts) == 3 and chain > 0
    assert sum(a.get("operation_outcome") == "refused" for a in audits) == 3
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert await (await unit.repository(ActionIntent)).count() == 1


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("notice-atomicity")
async def test_uncommitted_validation_never_authorizes_an_intent(world, monkeypatch):
    from eaief.adapters.storage.outbox import EventQueue

    w = world
    c = await setup(w)
    await c.planning.install_profile(w.request(), c.profile, JsonObject({"checks": []}))
    await c.planning.propose(w.request(), c.proposed())
    original = EventQueue.append

    async def fault(queue, event):
        if event.type == "eaief.plan.validated.v1":
            raise RuntimeError("Injected notice failure")
        await original(queue, event)

    with monkeypatch.context() as patch:
        patch.setattr(EventQueue, "append", fault)
        with pytest.raises(PolicyDenied):
            await c.planning.validate(w.request(), c.validation())
    with pytest.raises(InvalidValue):
        await c.admission.admit(w.request(), c.execution(c.intent()))
    proof = await c.planning.validate(w.request(), c.validation())
    assert proof.kind == "validation"
