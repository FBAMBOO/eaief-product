"""Normal administrative operations, explicit lock-out and direct-store recovery."""

import json
from dataclasses import replace
from datetime import timedelta
from functools import partial

import pytest
import yaml
from sqlalchemy import delete, select

from eaief.adapters.storage.schema import audit_entries, security_state
from eaief.kernel.canonical import digest
from eaief.kernel.errors import (
    AuthenticationFailed,
    EAIEFError,
    InvalidValue,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import JsonObject, PolicyAuditRecord
from eaief.model.policy import epoch
from eaief.ports import transaction
from eaief.services.admin import OfflineRecovery, generate_key
from eaief.services.policy import default_bundle
from tests.policy.examples import permit
from tests.storage.examples import bind_admin

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.security,
    pytest.mark.ac("WP04-A5"),
    pytest.mark.case("administration-continuity"),
]


async def change_that_removes_authority(world, path):
    if path == "policy":
        data = default_bundle().unpack() | {"rules": []}
        address = await world.policies.install(world.request(), world.tenant, yaml.safe_dump(data))
        return lambda **options: world.policies.activate(
            world.request(), world.tenant, address, **options
        )
    if path == "role":
        return lambda **options: world.identity.set_role(
            world.request(), world.tenant, "administrator", False, **options
        )
    target = world.admin if path == "principal" else world.tenant
    return lambda **options: world.identity.set_enabled(world.request(), target, False, **options)


async def current_bindings(world):
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        state = await unit.security()
        keys = [
            ("tenant", "self"),
            ("principal", world.admin.id),
            ("role", "administrator"),
            ("policy", "active"),
        ]
        return [await state.get(namespace, key) for namespace, key in keys]


@pytest.mark.parametrize("path", ["role", "principal", "tenant", "policy"])
async def test_loss_of_authority_rolls_back_and_audits_refusal(world, path):
    await world.identity.set_role(world.request(), world.tenant, "operator", True)
    change = await change_that_removes_authority(world, path)
    before = await world.chain()
    originally = await current_bindings(world)
    try:
        await change()
    except StorageConflict as error:
        status = error.status
    else:
        status = 200
    try:
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    except PolicyDenied:
        usable = False
    else:
        usable = True
    assert (status, usable) == (409, True)
    assert await current_bindings(world) == originally
    # Pre-change permission, staged-state refusal and the successful inspection.
    assert await world.chain() == before + 3
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        refusals = [a for a in records if a.outcome == "deny"]
        assert len(refusals) == 1
        rows = await unit.scope.db.scalars(
            select(audit_entries.c.wire)
            .where(audit_entries.c.tenant == world.ctx.tenant, audit_entries.c.sequence > before)
            .order_by(audit_entries.c.sequence)
        )
        actions = [json.loads(wire)["action"] for wire in rows]
        assert actions == [refusals[0].action, refusals[0].action, "admin.inspect"]
        assert "post-change" in " ".join(refusals[0].details.unpack()["explanation"]).lower()
    await world.identity.set_role(world.request(), world.tenant, "operator", False)


@pytest.mark.parametrize("path", ["role", "principal", "tenant", "policy"])
async def test_acknowledged_change_and_offline_recovery_restore_admin(world, path):
    chosen = await world.install(permit("document.read"))
    assert (
        await world.service.enforce(world.ctx, "document.read", world.tenant)
    ).effect == "permit"
    change = await change_that_removes_authority(world, path)
    await change(acknowledge_lockout=True)
    with pytest.raises(PolicyDenied):
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    candidate = generate_key()
    recover = partial(OfflineRecovery(world.service).recover, registration=candidate.registration)
    target = world.admin if path == "principal" else world.target(prefix="pri")
    request = world.service.ids.new("req")
    args = (world.ctx.tenant, target.id, "Recovery curator", request)
    options = {"revision": chosen} if path == "policy" else {}
    original = (await current_bindings(world))[-1].unpack()["epoch"]
    before = await world.chain()
    key = await recover(*args, **options)
    replay = await recover(*args, **options)
    assert replay.identifier == key.identifier
    with pytest.raises(InvalidValue):
        replay.take()
    with pytest.raises(StorageConflict):
        await recover(*(*args[:2], "Different name", request), **options)
    assert await world.chain() == before + 1
    ctx = await world.authenticate(candidate.take())
    with pytest.raises(InvalidValue):
        candidate.take()
    inspection = await world.service.enforce(ctx, "admin.inspect", world.tenant)
    reading = await world.service.enforce(ctx, "document.read", world.tenant)
    assert inspection.policy_epoch == reading.policy_epoch == chosen
    assert (await current_bindings(world))[-1].unpack()["epoch"] == chosen
    await world.identity.set_role(world.request(ctx), world.tenant, "operator", True)
    async with transaction(world.database.store, ctx, False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        (audit,) = [a for a in records if a.action == "admin.recover"]
        assert audit.actor == target.id and audit.outcome == "permit"
        assert audit.details.unpack()["revision_before"] == original
        assert audit.details.unpack()["revision_after"] == chosen


async def test_offline_recovery_refuses_unknown_tenant_or_unusable_revision(world):
    candidate = generate_key()
    recover = partial(OfflineRecovery(world.service).recover, registration=candidate.registration)
    before = await world.chain()
    with pytest.raises(EAIEFError):
        await recover(
            world.service.ids.new("ten"), world.admin.id, "Curator", world.service.ids.new("req")
        )
    data = default_bundle().unpack() | {"rules": []}
    unusable = await world.policies.install(world.request(), world.tenant, yaml.safe_dump(data))
    with pytest.raises(EAIEFError):
        await recover(
            world.ctx.tenant,
            world.admin.id,
            "Curator",
            world.service.ids.new("req"),
            revision=unusable,
        )
    assert await world.chain() == before + 2
    assert (
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ).effect == "permit"


async def test_bundle_can_delegate_one_administrative_action(world):
    await world.identity.set_role(world.request(), world.tenant, "keymaster", True)
    target = world.target(prefix="pri")
    await world.identity.create_principal(world.request(), target, "Key curator", ("keymaster",))
    token = (await world.issue_key(world.request(), target)).take()
    ctx = await world.authenticate(token)
    await world.install(
        permit("*"),
        permit(
            "admin.key.issue",
            id="issue-delegated",
            when=[{"attribute": "principal.roles", "op": "contains", "value": "keymaster"}],
        ),
    )
    assert (await world.service.enforce(ctx, "document.read", world.tenant)).effect == "permit"
    issued = await world.issue_key(world.request(ctx), target)
    assert (await world.authenticate(issued.take())).principal == target.id
    with pytest.raises(PolicyDenied):
        await world.identity.set_role(world.request(ctx), world.tenant, "operator", True)


async def test_bare_wildcard_and_role_name_do_not_grant_administration(world):
    data = default_bundle().unpack() | {"rules": [permit("*")]}
    epoch_ = await world.policies.install(world.request(), world.tenant, yaml.safe_dump(data))
    # An imported stored policy is also subject to the namespace rule.
    async with transaction(world.database.store, world.ctx) as unit:
        await (await unit.security()).put("policy", "active", JsonObject({"epoch": epoch_}))
    assert (
        await world.service.enforce(world.ctx, "document.read", world.tenant)
    ).effect == "permit"
    with pytest.raises(PolicyDenied):
        await world.identity.set_role(world.request(), world.tenant, "operator", True)


async def test_bootstrap_uses_operator_supplied_role_in_default_policy(world):
    ctx = replace(world.ctx, tenant=world.service.ids.new("ten"))
    candidate = generate_key()
    result = await world.identity.bootstrap(
        ctx, "Annex", "Steward", role="steward", registration=candidate.registration
    )
    caller = await world.authenticate(candidate.take(), tenant=ctx.tenant)
    assert caller.roles == {"steward"}
    await world.identity.set_role(world.request(caller), result.tenant, "reader", True)
    with pytest.raises(StorageConflict):
        await world.identity.bootstrap(ctx, "Annex", "Steward", role="other")


@pytest.mark.parametrize("selection", ["stored", "packaged"])
async def test_unusable_active_revision_requires_explicit_recovery_choice(world, selection):
    chosen = await world.install(permit("read"))
    assert (await world.service.enforce(world.ctx, "read", world.tenant)).effect == "permit"
    change = await change_that_removes_authority(world, "policy")
    await change(acknowledge_lockout=True)
    bindings = await current_bindings(world)
    before = bindings[-1].unpack()["epoch"]
    assert before != chosen
    head = await world.chain()
    target = world.target(prefix="pri")
    args = (world.ctx.tenant, target.id, "Recovery curator", world.service.ids.new("req"))
    candidate = generate_key()
    recover = partial(OfflineRecovery(world.service).recover, registration=candidate.registration)
    with pytest.raises(StorageConflict) as refusal:
        await recover(*args)
    assert "--policy-revision" in str(refusal.value) and "--packaged-policy" in str(refusal.value)
    assert await current_bindings(world) == bindings and await world.chain() == head
    async with transaction(world.database.store, world.ctx, False) as unit:
        state = await unit.security()
        assert await state.get("principal", target.id) is None
        assert await state.get("offline-recovery", args[3]) is None

    after = chosen if selection == "stored" else epoch(default_bundle())
    options = {"revision": chosen} if selection == "stored" else {"packaged_policy": True}
    with pytest.raises(InvalidValue):
        await recover(*args, revision=chosen, packaged_policy=True)
    key = await recover(*args, **options)
    replay = await recover(*args, **options)
    assert replay.identifier == key.identifier
    with pytest.raises(InvalidValue):
        replay.take()
    for other in ({}, {"packaged_policy": True} if selection == "stored" else {"revision": after}):
        with pytest.raises(StorageConflict):
            await recover(*args, **other)
    assert await world.chain() == head + 1
    async with transaction(world.database.store, world.ctx, False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        (record,) = [a for a in records if a.action == "admin.recover"]
        assert (
            record.details.unpack()["revision_before"],
            record.details.unpack()["revision_after"],
        ) == (before, after)
    ctx = await world.authenticate(candidate.take())
    assert (await world.service.enforce(ctx, "admin.inspect", world.tenant)).policy_epoch == after
    if selection == "stored":
        assert (await world.service.enforce(ctx, "read", world.tenant)).policy_epoch == chosen
    else:
        with pytest.raises(PolicyDenied):
            await world.service.enforce(ctx, "read", world.tenant)


async def test_global_forbid_covers_delegated_key_issuance(world):
    await world.identity.set_role(world.request(), world.tenant, "keymaster", True)
    target = world.target(prefix="pri")
    await world.identity.create_principal(world.request(), target, "Key curator", ("keymaster",))
    ctx = await world.authenticate((await world.issue_key(world.request(), target)).take())
    condition = [{"attribute": "principal.roles", "op": "contains", "value": "keymaster"}]
    await world.install(
        permit("*"),
        permit("*", id="stop", effect="forbid", when=condition),
        permit("admin.key.issue", id="delegated", when=condition),
    )
    with pytest.raises(PolicyDenied):
        await world.service.enforce(ctx, "document.read", world.tenant)
    control = await world.issue_key(world.request(), target)
    assert (await world.authenticate(control.take())).principal == target.id
    with pytest.raises(PolicyDenied) as denied:
        await world.issue_key(world.request(ctx), target)
    decision, audit, _ = await world.evidence(denied.value.decision)
    assert "stop" in decision.rules and audit.outcome == "deny"


async def test_global_forbid_activation_is_audited_and_requires_acknowledgement(world):
    original = await world.install(permit("read"))
    data = default_bundle().unpack()
    data["rules"].append(permit("*", id="freeze", effect="forbid"))
    address = await world.policies.install(world.request(), world.tenant, yaml.safe_dump(data))
    head = await world.chain()
    with pytest.raises(StorageConflict):
        await world.policies.activate(world.request(), world.tenant, address)
    assert (await current_bindings(world))[-1].unpack()["epoch"] == original
    async with transaction(world.database.store, world.ctx, False) as unit:
        rows = await unit.scope.db.scalars(
            select(audit_entries.c.wire)
            .where(audit_entries.c.tenant == world.ctx.tenant, audit_entries.c.sequence > head)
            .order_by(audit_entries.c.sequence)
        )
        events = [json.loads(wire) for wire in rows]
        assert [(e["action"], e["outcome"]) for e in events] == [
            ("admin.policy.activate", "permit"),
            ("admin.policy.activate", "deny"),
        ]
        assert events[-1]["details"]["raw_effect"] == "deny"
    assert (await world.service.enforce(world.ctx, "read", world.tenant)).policy_epoch == original
    assert (
        await world.policies.activate(
            world.request(), world.tenant, address, acknowledge_lockout=True
        )
        == address
    )
    assert (await current_bindings(world))[-1].unpack()["epoch"] == address
    with pytest.raises(PolicyDenied):
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)


@pytest.mark.parametrize("loss", ["revoke", "rotate", "expire"])
async def test_last_administrator_key_loss_and_offline_recovery(world, loss):
    key = world.key
    credential = key.take()
    ctx = await world.authenticate(credential)
    ref = Ref("other_registered", key.identifier, 1, ctx.tenant)
    if loss == "revoke":
        await world.identity.revoke_key(world.request(ctx), ref)
    else:
        lifetime = timedelta(seconds=3)
        expires = world.database.clock.now() + lifetime if loss == "expire" else None
        replacement = generate_key()
        await world.identity.rotate_key(
            world.request(ctx), ref, expires=expires, registration=replacement.registration
        )
        rotated = replacement.take()
        assert (await world.authenticate(rotated)).principal == ctx.principal
        if loss == "expire":
            credential = rotated
            world.database.clock.advance(lifetime)
    with pytest.raises(AuthenticationFailed):
        await world.authenticate(credential)
    recovered = generate_key()
    await OfflineRecovery(world.service).recover(
        ctx.tenant,
        ctx.principal,
        "First curator",
        world.service.ids.new("req"),
        registration=recovered.registration,
    )
    restored = await world.authenticate(recovered.take())
    assert (await world.service.enforce(restored, "admin.inspect", world.tenant)).effect == "permit"


@pytest.mark.parametrize("binding", ["absent", "malformed", "unavailable"])
async def test_recovery_requires_a_choice_without_a_usable_active_address(world, binding):
    before = digest("uninstalled revision") if binding == "unavailable" else None
    if binding == "absent":
        async with world.database.admin.begin() as connection:
            await bind_admin(connection, world.ctx)
            await connection.execute(
                delete(security_state).where(
                    security_state.c.tenant == world.ctx.tenant,
                    security_state.c.namespace == "policy",
                    security_state.c.key == "active",
                )
            )
    else:
        async with transaction(world.database.store, world.ctx) as unit:
            await (await unit.security()).put(
                "policy", "active", JsonObject({"epoch": before or "invalid reference"})
            )
    args = (world.ctx.tenant, world.admin.id, "First curator", world.service.ids.new("req"))
    candidate = generate_key()
    recover = partial(OfflineRecovery(world.service).recover, registration=candidate.registration)
    head = await world.chain()
    with pytest.raises(StorageConflict, match=r"--policy-revision.*--packaged-policy"):
        await recover(*args)
    assert await world.chain() == head
    await recover(*args, packaged_policy=True)
    caller = await world.authenticate(candidate.take())
    after = epoch(default_bundle())
    assert (
        await world.service.enforce(caller, "admin.inspect", world.tenant)
    ).policy_epoch == after
    async with transaction(world.database.store, caller, False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        (row,) = [a for a in records if a.action == "admin.recover"]
        assert (
            row.details.unpack()["revision_before"],
            row.details.unpack()["revision_after"],
        ) == (before, after)
        assert "invalid reference" not in row.model_dump_json()


@pytest.mark.parametrize("explicit", [False, True])
async def test_recovery_replays_a_receipt_from_before_policy_choices(world, explicit):
    tenant, operator = world.ctx.tenant, world.admin.id
    request = world.service.ids.new("req")
    address = epoch(default_bundle()) if explicit else None
    fingerprint = digest(
        {"principal": operator, "name": "First curator", "revision": address, "role": None}
    )
    async with transaction(world.database.store, world.ctx) as unit:
        await (await unit.security()).put(
            "offline-recovery",
            request,
            JsonObject(
                {
                    "fingerprint": fingerprint,
                    "key": world.key.identifier,
                }
            ),
        )
    recover = OfflineRecovery(world.service).recover
    head = await world.chain()
    args = (tenant, operator, "First curator", request)
    replay = await recover(*args, revision=address)
    assert replay.identifier == world.key.identifier
    with pytest.raises(InvalidValue):
        replay.take()
    with pytest.raises(StorageConflict):
        await recover(*args, packaged_policy=True)
    with pytest.raises(InvalidValue):
        await recover(*args, revision={"packaged": True})
    assert await world.chain() == head
