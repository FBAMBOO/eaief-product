"""Normal administrative operations, explicit lock-out and direct-store recovery."""

import json
from dataclasses import replace

import pytest
import yaml
from sqlalchemy import select

from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.errors import EAIEFError, InvalidValue, PolicyDenied, StorageConflict
from eaief.model import PolicyAuditRecord
from eaief.model.policy import epoch
from eaief.ports import transaction
from eaief.services.policy import default_bundle
from tests.policy.examples import permit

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
    change = await change_that_removes_authority(world, path)
    await change(acknowledge_lockout=True)
    with pytest.raises(PolicyDenied):
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    from eaief.services.admin import OfflineRecovery

    recover = OfflineRecovery(world.service).recover
    target = world.admin if path == "principal" else world.target(prefix="pri")
    request = world.service.ids.new("req")
    args = (world.ctx.tenant, target.id, "Recovery curator", request)
    options = {"revision": chosen} if path in ("role", "policy") else {}
    before = await world.chain()
    key = await recover(*args, **options)
    replay = await recover(*args, **options)
    assert replay.identifier == key.identifier
    with pytest.raises(InvalidValue):
        replay.take()
    with pytest.raises(StorageConflict):
        await recover(*(*args[:2], "Different name", request), **options)
    assert await world.chain() == before + 1
    ctx = await world.authenticate(key.take())
    with pytest.raises(InvalidValue):
        key.take()
    inspection = await world.service.enforce(ctx, "admin.inspect", world.tenant)
    assert inspection.policy_epoch == options.get("revision", epoch(default_bundle()))
    await world.identity.set_role(world.request(ctx), world.tenant, "operator", True)
    async with transaction(world.database.store, ctx, False) as unit:
        records = await (await unit.repository(PolicyAuditRecord)).list()
        (audit,) = [a for a in records if a.action == "admin.recover"]
        assert audit.actor == target.id and audit.outcome == "permit"


async def test_offline_recovery_refuses_unknown_tenant_or_unusable_revision(world):
    from eaief.services.admin import OfflineRecovery

    recover = OfflineRecovery(world.service).recover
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
    token = (await world.identity.issue_key(world.request(), target)).take()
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
    issued = await world.identity.issue_key(world.request(ctx), target)
    assert (await world.authenticate(issued.take())).principal == target.id
    with pytest.raises(PolicyDenied):
        await world.identity.set_role(world.request(ctx), world.tenant, "operator", True)


async def test_bare_wildcard_and_role_name_do_not_grant_administration(world):
    data = default_bundle().unpack() | {"rules": [permit("*")]}
    epoch_ = await world.policies.install(world.request(), world.tenant, yaml.safe_dump(data))
    # An imported stored policy is also subject to the namespace rule.
    async with transaction(world.database.store, world.ctx) as unit:
        from eaief.model import JsonObject

        await (await unit.security()).put("policy", "active", JsonObject({"epoch": epoch_}))
    assert (
        await world.service.enforce(world.ctx, "document.read", world.tenant)
    ).effect == "permit"
    with pytest.raises(PolicyDenied):
        await world.identity.set_role(world.request(), world.tenant, "operator", True)


async def test_bootstrap_uses_operator_supplied_role_in_default_policy(world):
    ctx = replace(world.ctx, tenant=world.service.ids.new("ten"))
    result = await world.identity.bootstrap(ctx, "Annex", "Steward", role="steward")
    caller = await world.authenticate(result.key.take(), tenant=ctx.tenant)
    assert caller.roles == {"steward"}
    await world.identity.set_role(world.request(caller), result.tenant, "reader", True)
    with pytest.raises(StorageConflict):
        await world.identity.bootstrap(ctx, "Annex", "Steward", role="other")
