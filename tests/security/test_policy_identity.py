import hashlib
import json
from dataclasses import replace
from datetime import timedelta

import pytest
from pydantic import SecretStr

from eaief.adapters.storage.schema import audit_entries, outbox, revisions, security_state
from eaief.kernel.errors import (
    AuthenticationFailed,
    InvalidValue,
    PolicyDenied,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.model import JsonObject
from eaief.model.policy import epoch
from eaief.ports import transaction
from eaief.services.admin import generate_key
from eaief.services.policy import default_bundle
from tests.storage.examples import bind_admin

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.security,
    pytest.mark.ac("AC-11"),
    pytest.mark.case("T-AC11-N"),
]


async def test_bootstrap_is_idempotent_explicit_and_key_disclosed_once(world, caplog):
    before = await world.chain()
    assert before == 1
    key = world.key
    secret = key.take()
    with pytest.raises(InvalidValue):
        key.take()
    replay = await world.identity.bootstrap(
        world.ctx, "Workshop", "First curator", registration=key.registration
    )
    assert replay.key.identifier == key.identifier and await world.chain() == before
    with pytest.raises(InvalidValue):
        replay.key.take()
    with pytest.raises(StorageConflict):
        await world.identity.bootstrap(
            replace(world.ctx, principal=world.service.ids.new("pri")), "Workshop", "First curator"
        )
    ctx = await world.authenticate(secret)
    assert (ctx.tenant, ctx.principal, ctx.roles) == (
        world.ctx.tenant,
        world.ctx.principal,
        {"administrator"},
    )
    assert ctx.request_id and ctx.trace_id and ctx.purpose and ctx.control_mode
    raw = secret.get_secret_value()
    import base64

    suffix = raw.split(".")[1]
    assert raw.split(".")[0] == key.identifier and len(base64.urlsafe_b64decode(suffix + "=")) >= 32
    async with world.database.admin.begin() as con:
        await bind_admin(con, ctx)
        for table in (audit_entries, outbox, revisions, security_state):
            col = table.c.document if table is security_state else table.c.wire
            records = list(await con.scalars(table.select().with_only_columns(col)))
            assert all(
                raw.encode() not in record and suffix.encode() not in record for record in records
            )
        stored = json.loads(
            await con.scalar(
                security_state.select()
                .with_only_columns(security_state.c.document)
                .where(security_state.c.namespace == "key")
            )
        )
        assert stored["digest"] == hashlib.sha256(raw.encode()).hexdigest()
    assert raw not in repr(key) + repr(replay) + repr(secret) + caplog.text


@pytest.mark.parametrize(
    "case",
    [
        "revoked",
        "expired",
        "invalid-expiry",
        "disabled-principal",
        "disabled-tenant",
        "disabled-key",
        "foreign",
        "wrong-secret",
        "malformed",
    ],
)
async def test_uniform_key_refusal_and_valid_control(world, case):
    ctx = world.ctx
    issued = await world.issue_key(
        world.request(), world.admin, expires=world.database.clock.now() + timedelta(seconds=5)
    )
    token = issued.take()
    assert (await world.authenticate(token)).principal == ctx.principal
    target = Ref("other_registered", issued.identifier, 1, ctx.tenant)
    if case == "revoked":
        await world.identity.revoke_key(world.request(), target)
        with pytest.raises(StorageConflict):
            await world.identity.set_enabled(world.request(), target, True)
    elif case == "expired":
        world.database.clock.advance(timedelta(seconds=5))
    elif case == "invalid-expiry":
        async with transaction(world.database.store, ctx) as unit:
            state = await unit.security()
            values = (await state.get("key", issued.identifier)).unpack()
            await state.put("key", issued.identifier, JsonObject(values | {"expires": 0}))
    elif case.startswith("disabled"):
        await world.identity.set_enabled(
            world.request(),
            {
                "disabled-principal": world.admin,
                "disabled-tenant": world.tenant,
                "disabled-key": target,
            }[case],
            False,
            acknowledge_lockout=case in ("disabled-principal", "disabled-tenant"),
        )
    elif case == "wrong-secret":
        token = SecretStr(issued.identifier + ".different")
    elif case == "malformed":
        token = SecretStr("unrecognised")
    tenant = world.service.ids.new("ten") if case == "foreign" else ctx.tenant
    if case == "foreign":
        # An enabled principal with the same identifier also exists in the other tenant.
        other = generate_key()
        await world.identity.bootstrap(
            replace(ctx, tenant=tenant), "Studio", "Curator", registration=other.registration
        )
        assert (await world.authenticate(other.take(), tenant=tenant)).principal == ctx.principal
    with pytest.raises(AuthenticationFailed) as failure:
        await world.authenticate(token, tenant=tenant)
    assert failure.value.problem_details() == {
        "type": "urn:eaief:problem:authentication-failed",
        "title": "Authentication failed",
        "status": 401,
        "detail": "The credential could not be authenticated.",
    }
    assert token.get_secret_value() not in str(failure.value)


async def test_rotation_is_atomic_and_request_replay_does_not_disclose(world):
    old = world.key.take()
    request = world.request()
    target = Ref("other_registered", world.key.identifier, 1, request.tenant)
    rotated = generate_key()
    await world.identity.rotate_key(request, target, registration=rotated.registration)
    token = rotated.take()
    assert (await world.authenticate(token)).principal == request.principal
    with pytest.raises(AuthenticationFailed):
        await world.authenticate(old)
    replay = await world.identity.rotate_key(request, target, registration=rotated.registration)
    assert replay.identifier == rotated.identifier
    with pytest.raises(InvalidValue):
        replay.take()
    with pytest.raises(StorageConflict):
        await world.identity.rotate_key(
            world.request(), target, registration=generate_key().registration
        )
    with pytest.raises(StorageConflict):
        await world.issue_key(request, world.admin)


async def test_role_self_escalation_non_admin_activation_and_cross_tenant_admin(world):
    target = world.target(prefix="pri")
    await world.identity.set_role(world.request(), world.tenant, "reader", True)
    await world.identity.create_principal(
        world.request(), target, "Reader", ("reader",), JsonObject({"department": "records"})
    )
    key = (await world.issue_key(world.request(), target)).take()
    reader = await world.authenticate(key)
    assert reader.roles == {"reader"} and reader.attributes == {"department": "records"}
    forged = replace(reader, roles=frozenset({"administrator"}))
    with pytest.raises(PolicyDenied):
        await world.identity.assign_roles(world.request(forged), target, ("administrator",))
    with pytest.raises(PolicyDenied):
        await world.policies.activate(world.request(forged), world.tenant, epoch(default_bundle()))
    foreign = replace(target, tenant=world.service.ids.new("ten"))
    with pytest.raises(PolicyDenied):
        await world.identity.set_enabled(world.request(), foreign, False)
    assert (await world.authenticate(key)).roles == {"reader"}
    await world.identity.set_role(world.request(), world.tenant, "reader", False)
    assert not (await world.authenticate(key)).roles
    await world.identity.assign_roles(world.request(), target, ("administrator",))
    promoted = await world.authenticate(key)
    assert promoted.roles == {"administrator"}
    assert await world.policies.activate(
        world.request(promoted), world.tenant, epoch(default_bundle())
    ) == epoch(default_bundle())
    await world.identity.set_enabled(world.request(), target, False)
    with pytest.raises(AuthenticationFailed):
        await world.authenticate(key)


async def test_admin_actions_bind_actual_resource_and_audit_explanation_is_protected(world):
    unrelated = world.target(prefix="dst")
    with pytest.raises(PolicyDenied):
        await world.policies.activate(world.request(), unrelated, epoch(default_bundle()))
    assert await world.policies.activate(
        world.request(), world.tenant, epoch(default_bundle())
    ) == epoch(default_bundle())
    reader = world.target(prefix="pri")
    await world.identity.create_principal(world.request(), reader, "Observer")
    permit = await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ref = Ref("policy_decision", permit.id, 1, world.ctx.tenant)
    with pytest.raises(PolicyDenied):
        await world.service.explain(replace(world.ctx, principal=reader.id), ref)
    assert 'principal.roles = ["administrator"]' in await world.service.explain(world.ctx, ref)


async def test_missing_identity_bindings_and_unknown_roles_refuse_with_valid_controls(world):
    from eaief.kernel.errors import MissingRecord

    ref = world.target(prefix="pri")
    with pytest.raises(MissingRecord):
        await world.issue_key(world.request(), ref)
    with pytest.raises(MissingRecord):
        await world.identity.create_principal(world.request(), ref, "Reader", ("unregistered",))
    await world.identity.set_role(world.request(), world.tenant, "reader", True)
    await world.identity.create_principal(world.request(), ref, "Reader", ("reader",))
    with pytest.raises(StorageConflict, match="Principal already exists"):
        await world.identity.create_principal(world.request(), ref, "Duplicate")
    token = (await world.issue_key(world.request(), ref)).take()
    assert (await world.authenticate(token)).roles == {"reader"}
    with pytest.raises(MissingRecord):
        await world.identity.revoke_key(world.request(), world.target(prefix="key"))
    await world.identity.assign_roles(world.request(), ref, ())
    with pytest.raises(StorageConflict, match="Principal revision changed"):
        await world.identity.assign_roles(world.request(), ref, ("reader",))
    assert not (await world.authenticate(token)).roles


async def test_permissive_bundle_cannot_authorise_role_self_escalation(world):
    from tests.policy.examples import permit

    ref = world.target(prefix="pri")
    await world.identity.create_principal(world.request(), ref, "Reader")
    key = (await world.issue_key(world.request(), ref)).take()
    reader = await world.authenticate(key)
    await world.install(permit("*", id="broad-rule"))
    with pytest.raises(PolicyDenied):
        await world.identity.assign_roles(world.request(reader), ref, ("administrator",))
    assert not (await world.authenticate(key)).roles
    await world.identity.assign_roles(world.request(), ref, ("administrator",))
    assert (await world.authenticate(key)).roles == {"administrator"}
