"""Tenant-scoped approval policy and request boundaries on both relational stores."""

from dataclasses import asdict, replace
from datetime import timedelta

import pytest

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import InvalidValue, MissingRecord, StorageConflict
from eaief.model import ApprovalBinding, ApprovalRequest, JsonObject, RequestApproval
from eaief.model.policy import reference
from eaief.ports import transaction
from eaief.services.approvals import ApprovalPolicies, ApprovalRequests
from eaief.services.planning import action_digest
from tests.governed_actions import validated
from tests.policy.examples import make_world, permit

pytestmark = [pytest.mark.integration, pytest.mark.anyio, pytest.mark.ac("WP12-A4")]


def policy(world):
    return {
        "eligible_principals": [
            world.ctx.principal,
            *(world.service.ids.new("pri") for _ in range(2)),
        ],
        "separation_of_duties": "exclude_requester",
        "quorum": 2,
        "lifetime_seconds": 60,
        "rejection_ends_request": True,
        "reapprove_on_resume": False,
    }


@pytest.mark.case("approval-policy-immutable-closed-and-tenant-scoped")
async def test_install_validates_before_publication_and_resolves_exact_version(world):
    await world.install(permit("*"), permit("admin.approval.policy.install", id="install"))
    store = ApprovalPolicies(world.service)
    document = policy(world)
    ctx = world.request()
    address = await store.install(ctx, JsonObject(document))
    assert address == digest(document) == await store.install(ctx, JsonObject(document))
    changed = document | {"rejection_ends_request": False}
    with pytest.raises(StorageConflict):
        await store.install(ctx, JsonObject(changed))
    newer = await store.install(world.request(), JsonObject(changed))
    assert newer != address
    assert (await store.resolve(world.request(), address)).rejection_ends_request is True
    assert (await store.resolve(world.request(), newer)).rejection_ends_request is False
    for key in ("rejection_ends_request", "reapprove_on_resume"):
        invalid = {k: v for k, v in document.items() if k != key}
        with pytest.raises(InvalidValue):
            await store.install(world.request(), JsonObject(invalid))
        with pytest.raises(MissingRecord):
            await store.resolve(world.request(), digest(invalid))
    tenant2 = await make_world(world.database)
    await tenant2.install(permit("*"))
    with pytest.raises(MissingRecord):
        await store.resolve(tenant2.request(), address)
    assert (await store.resolve(world.request(), address)).quorum == 2


@pytest.mark.case("request-built-from-admitted-intent-and-authenticated-decision")
async def test_authoritative_request_and_current_access(world):
    case = await validated(world)
    intent = case.intent()
    admitted = await case.admission.admit(world.request(), case.execution(intent))
    document = policy(world)
    address = digest(document)
    obligation = "approval." + address.removeprefix("sha256:")
    await world.install(
        permit("*"),
        permit("admin.approval.policy.install", id="install"),
        permit("tool.submit", id="submit", obligations=[obligation]),
    )
    policies, requests = ApprovalPolicies(world.service), ApprovalRequests(world.service)
    decision = await world.service.enforce(
        world.request(),
        "tool.submit",
        admitted,
        supported=frozenset({obligation}),
        bind_identity=True,
    )

    binding = ApprovalBinding(
        intent_digest=action_digest(intent), plan=intent.plan, policy_decision=reference(decision)
    )
    with pytest.raises(MissingRecord):
        await requests.request(
            world.request(),
            case.command(RequestApproval, binding=binding, reason="Missing policy"),
            admitted,
        )
    assert await policies.install(world.request(), JsonObject(document)) == address
    command = case.command(RequestApproval, binding=binding, reason="Check the reading")
    ctx = world.request()
    target = await requests.request(ctx, command, admitted)
    assert target == await requests.request(ctx, command, admitted)
    row = await requests.read(world.request(), target)
    assert row.requester == row.created_by == ctx.principal
    assert row.approvers == tuple(document["eligible_principals"][1:])
    assert row.approval_policy_digest == address and row.quorum == 2 and row.state == "pending"
    assert row.binding == binding and row.expires_at == world.database.clock.now() + timedelta(
        seconds=60
    )
    foreign = await make_world(world.database)
    with pytest.raises(MissingRecord):
        await requests.read(foreign.request(), target)
    for field, value in (
        ("intent_digest", digest("another action")),
        ("plan", asdict(replace(intent.plan, revision=2))),
    ):
        other = ApprovalBinding.model_validate_json(
            canonical_json(binding.model_dump(mode="json") | {field: value})
        )
        with pytest.raises(InvalidValue):
            await requests.request(
                world.request(),
                case.command(RequestApproval, binding=other, reason="Review"),
                admitted,
            )
    async with transaction(world.database.store, ctx, write=False) as unit:
        assert await (await unit.repository(ApprovalRequest)).count() == 1
    await world.install(
        permit("*"), {"id": "hide", "effect": "forbid", "action": "approval.request.read"}
    )
    with pytest.raises(MissingRecord):
        await requests.read(world.request(), target)
    await world.install(permit("*"))
    assert (await requests.read(world.request(), target)).binding == binding
