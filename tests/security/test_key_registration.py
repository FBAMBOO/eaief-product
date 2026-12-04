"""Validate public-only registration, ownership and compatibility with existing receipts."""

import hashlib
from dataclasses import replace

import pytest
from sqlalchemy import select

from eaief.adapters.storage.schema import audit_entries, security_state
from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, PolicyDenied, StorageConflict
from eaief.model import JsonObject
from eaief.ports import transaction
from eaief.services.admin import KeyRegistration, OfflineRecovery, generate_key
from tests.resilience.admin_commit import observations

pytestmark = [pytest.mark.anyio, pytest.mark.security]


async def test_malformed_id_and_verifier_are_refused(world):
    candidate = generate_key()
    for identifier, verifier in (
        (world.ctx.principal, candidate.registration.verifier),
        (candidate.identifier, "f" * 63),
        (candidate.identifier, "F" * 64),
        (candidate.identifier, None),
    ):
        with pytest.raises(InvalidValue):
            KeyRegistration(identifier, verifier)
    with pytest.raises(InvalidValue):
        await world.identity.issue_key(world.request(), world.admin, registration=candidate)
    receipt = await world.identity.issue_key(
        world.request(), world.admin, registration=candidate.registration
    )
    assert receipt.identifier == candidate.identifier


async def test_other_actor_and_tenant_cannot_read_key_receipt(world):
    key = generate_key()
    ctx = world.request()
    await world.identity.issue_key(ctx, world.admin, registration=key.registration)
    for foreign in (
        replace(ctx, principal=world.service.ids.new("pri")),
        replace(ctx, tenant=world.service.ids.new("ten")),
    ):
        with pytest.raises(PolicyDenied) as denied:
            await world.identity.issue_key(foreign, world.admin, registration=key.registration)
        assert key.identifier not in str(denied.value)
    confirmed = await world.identity.issue_key(ctx, world.admin, registration=key.registration)
    assert confirmed.identifier == key.identifier


async def test_replay_with_same_verifier_and_different_identifier_conflicts(world, request):
    ctx = world.request()
    original = generate_key().registration
    changed = replace(original, identifier=world.service.ids.new("key"))
    assert changed.identifier != original.identifier
    request_key = digest({"actor": ctx.principal, "request": ctx.request_id})

    async def stored_registration():
        async with transaction(world.database.store, ctx, write=False) as unit:
            state = await unit.security()
            key = (await state.get("key", original.identifier)).unpack()
            receipt = (await state.get("administrative-request", request_key)).unpack()
            return {
                "original_key_digest": digest(key),
                "verifier_matches": key["digest"] == original.verifier,
                "changed_key_exists": await state.get("key", changed.identifier) is not None,
                "receipt_digest": digest(receipt),
                "receipt_result": receipt["result"],
            }

    first = await world.identity.issue_key(ctx, world.admin, registration=original)
    before = await stored_registration()
    try:
        returned = await world.identity.issue_key(ctx, world.admin, registration=changed)
    except StorageConflict as error:
        delivered = {"problem": error.problem_details()["type"]}
    else:
        delivered = {"identifier": returned.identifier}
    after = await stored_registration()
    replay = await world.identity.issue_key(ctx, world.admin, registration=original)
    observations(request, [before, after], {"changed": delivered, "repeat": replay.identifier})

    assert first.identifier == replay.identifier == original.identifier
    assert before["verifier_matches"] and not before["changed_key_exists"]
    assert before["receipt_result"] == {"identifier": original.identifier}
    assert after == before
    assert delivered == {"problem": "urn:eaief:problem:storage-conflict"}


async def test_legacy_public_issuance_receipt_and_existing_verifier_remain_readable(world):
    ctx = world.request()
    action = "admin.key.issue"
    fingerprint = digest(
        {
            "action": action,
            "kind": world.admin.kind,
            "resource": world.admin.id,
            "revision": world.admin.revision,
            "arguments": {"expires": None},
        }
    )
    request = digest({"actor": ctx.principal, "request": ctx.request_id})
    async with transaction(world.database.store, ctx) as unit:
        state = await unit.security()
        await state.put(
            "administrative-request",
            request,
            JsonObject(
                {
                    "fingerprint": fingerprint,
                    "result": {"identifier": world.key.identifier},
                    "decision": "historical",
                }
            ),
        )
    public = await world.identity.issue_key(ctx, world.admin)
    assert public.identifier == world.key.identifier
    with pytest.raises(InvalidValue):
        public.take()
    assert (await world.authenticate(world.key.take())).principal == ctx.principal
    with pytest.raises(StorageConflict):
        await world.identity.issue_key(ctx, world.admin, registration=generate_key().registration)


async def test_no_new_issuance_path_accepts_a_missing_registration(world):
    ctx = world.request()
    target = world.target(prefix="key")
    target = replace(target, id=world.key.identifier)
    for call in (
        world.identity.issue_key(ctx, world.admin),
        world.identity.rotate_key(ctx, target),
        world.identity.bootstrap(
            replace(ctx, tenant=world.service.ids.new("ten")), "Archive", "Curator"
        ),
        OfflineRecovery(world.service).recover(
            ctx.tenant, ctx.principal, "Curator", ctx.request_id
        ),
    ):
        with pytest.raises(InvalidValue, match="caller-prepared"):
            await call
    assert (await world.authenticate(world.key.take())).principal == ctx.principal


async def test_bootstrap_binds_the_new_request_and_preserves_old_public_receipts(world):
    with pytest.raises(StorageConflict):
        await world.identity.bootstrap(
            world.request(), "Workshop", "First curator", registration=world.key.registration
        )
    async with transaction(world.database.store, world.ctx) as unit:
        state = await unit.security()
        row = (await state.get("tenant", "self")).unpack()
        row.pop("registration")
        row.pop("bootstrap_request")
        await state.put("tenant", "self", JsonObject(row))
    replay = await world.identity.bootstrap(world.ctx, "Workshop", "First curator")
    assert replay.key.identifier == world.key.identifier
    with pytest.raises(InvalidValue):
        replay.key.take()


async def test_only_verifier_and_public_receipt_reach_storage(world):
    candidate = generate_key()
    secret = candidate.take()
    ctx = world.request()
    public = await world.identity.issue_key(ctx, world.admin, registration=candidate.registration)
    expected_digest = hashlib.sha256(secret.get_secret_value().encode()).hexdigest()
    async with transaction(world.database.store, ctx, write=False) as unit:
        state = await unit.security()
        key = (await state.get("key", public.identifier)).unpack()
        assert key == {
            "digest": expected_digest,
            "enabled": True,
            "expires": None,
            "principal": ctx.principal,
        }
        request_key = digest({"actor": ctx.principal, "request": ctx.request_id})
        receipt = (await state.get("administrative-request", request_key)).unpack()
        assert receipt["result"] == {"identifier": candidate.identifier}
        for table, column in (
            (security_state, security_state.c.document),
            (audit_entries, audit_entries.c.wire),
        ):
            values = await unit.scope.db.scalars(select(column).where(table.c.tenant == ctx.tenant))
            contains_secret = any(secret.get_secret_value().encode() in value for value in values)
            assert not contains_secret
    assert (await world.authenticate(secret)).principal == ctx.principal


async def test_rotation_collision_preserves_both_existing_credentials(world):
    existing = generate_key()
    await world.identity.issue_key(world.request(), world.admin, registration=existing.registration)
    current = replace(world.target(prefix="key"), id=world.key.identifier)
    with pytest.raises(StorageConflict):
        await world.identity.rotate_key(
            world.request(), current, registration=existing.registration
        )
    assert (await world.authenticate(existing.take())).principal == world.ctx.principal
    assert (await world.authenticate(world.key.take())).principal == world.ctx.principal
