"""Public outcomes for real, independently observed administrative commits."""

import json
from dataclasses import replace

import pytest
import yaml

from eaief.kernel.errors import (
    AuthenticationFailed,
    EAIEFError,
    InvalidValue,
    OperationTimeout,
    StorageConflict,
)
from eaief.kernel.refs import Ref
from eaief.services.admin import OfflineRecovery
from eaief.services.policy import default_bundle
from tests.policy.examples import permit
from tests.resilience.admin_commit import expiry_at, observations, store_observation

pytestmark = [pytest.mark.anyio, pytest.mark.resilience]
UNKNOWN = "urn:eaief:problem:commit-outcome-unknown"
PLAIN = "urn:eaief:problem:operation-timeout"
SCHEDULES = ["ordinary", "before-native", "after-native"]


def prepare():
    # The activation controls also run unchanged on the original service.
    from eaief.services.admin import generate_key

    return generate_key()


async def call_at(world, monkeypatch, namespace, point, call):
    if point == "ordinary":
        return await call(), {"outcome": "success"}
    with expiry_at(monkeypatch, namespace, point, world.service.timeout) as gate:
        with pytest.raises(EAIEFError) as caught:
            await call()
    assert gate == [point == "before-native"]
    error = caught.value
    note = getattr(error, "__notes__", ())
    signal = json.loads(note[0].split(" ", 1)[1]) if note else {}
    return None, {
        "outcome": error.problem_details()["type"],
        "detail": str(error),
        "phase": signal.get("phase"),
    }


def assert_result(delivered, point):
    if point == "ordinary":
        assert delivered["outcome"] == "success"
    else:
        assert delivered["outcome"] == UNKNOWN
        assert delivered["detail"] == "The outcome is unknown. Repeat the same request."
        assert delivered["phase"] == "commit"


@pytest.mark.parametrize("point", SCHEDULES)
async def test_policy_activation_commit_and_replay(world, monkeypatch, request, point):
    ctx = world.request()
    document = default_bundle().unpack()
    document["rules"].append(permit("read"))
    target = await world.policies.install(world.request(), world.tenant, yaml.safe_dump(document))
    action = "admin.policy.activate.committed"

    async def activate():
        return await world.policies.activate(ctx, world.tenant, target)

    before = await store_observation(world, ctx, action)
    first, delivered = await call_at(world, monkeypatch, "administrative-request", point, activate)
    after = await store_observation(world, ctx, action)
    confirmed = await activate()
    repeated = await store_observation(world, ctx, action)
    observations(request, [before, after, repeated], {**delivered, "repeat": confirmed})
    assert before["receipt"] is None and before["epoch"] != target
    assert after["receipt"] == repeated["receipt"] == {"epoch": target} and after["epoch"] == target
    assert after["committed"] == repeated["committed"] == before["committed"] + 1
    assert repeated["chain"] == after["chain"] + 1
    assert confirmed == target and (point != "ordinary" or first == target)
    assert_result(delivered, point)


@pytest.mark.parametrize("point", SCHEDULES)
async def test_key_issuance_commit_and_replay(world, monkeypatch, request, point):
    key = prepare()
    ctx = world.request()
    action = "admin.key.issue.committed"

    async def issue():
        return await world.identity.issue_key(ctx, world.admin, registration=key.registration)

    before = await store_observation(world, ctx, action)
    first, delivered = await call_at(world, monkeypatch, "administrative-request", point, issue)
    after = await store_observation(world, ctx, action)
    credential = key.take()
    with pytest.raises(InvalidValue):
        key.take()
    actor = await world.authenticate(credential)
    replay = await issue()
    with pytest.raises(InvalidValue):
        replay.take()
    repeated = await store_observation(world, ctx, action)
    observations(
        request,
        [before, after, repeated],
        {
            **delivered,
            "repeat": replay.identifier,
            "authenticated": actor.principal == ctx.principal,
        },
    )
    assert key.identifier not in before["keys"] and after["keys"][key.identifier]["enabled"]
    assert set(after["keys"]) == set(before["keys"]) | {key.identifier}
    assert after["receipt"] == repeated["receipt"] == {"identifier": key.identifier}
    assert after["committed"] == repeated["committed"] == before["committed"] + 1
    assert repeated["keys"] == after["keys"] and repeated["chain"] == after["chain"] + 1
    assert actor.principal == ctx.principal and replay.identifier == key.identifier
    if first is not None:
        assert first.identifier == key.identifier
        with pytest.raises(InvalidValue):
            first.take()
    assert_result(delivered, point)


async def test_precommit_expiry_rolls_back_and_repeat_executes_once(world, monkeypatch, request):
    ctx = world.request()
    key = prepare()
    action = "admin.key.issue.committed"

    async def issue():
        return await world.identity.issue_key(ctx, world.admin, registration=key.registration)

    before = await store_observation(world, ctx, action)
    with expiry_at(
        monkeypatch, "administrative-request", "before-commit", world.service.timeout
    ) as reached:
        with pytest.raises(OperationTimeout) as caught:
            await issue()
    assert reached == ["operation"] and caught.value.problem_details()["type"] == PLAIN
    failed = await store_observation(world, ctx, action)
    assert (
        failed["receipt"] is None
        and failed["keys"] == before["keys"]
        and failed["committed"] == before["committed"]
    )
    assert (await issue()).identifier == (await issue()).identifier == key.identifier
    after = await store_observation(world, ctx, action)
    assert after["committed"] == before["committed"] + 1
    assert (await world.authenticate(key.take())).principal == ctx.principal
    observations(request, [before, failed, after], {"outcome": PLAIN, "repeat": key.identifier})


async def test_lost_response_and_mismatched_replays(world, request):
    from eaief.services.admin import KeyRegistration

    ctx = world.request()
    key = prepare()
    action = "admin.key.issue.committed"
    await world.identity.issue_key(ctx, world.admin, registration=key.registration)
    committed = await store_observation(world, ctx, action)
    confirmed = await world.identity.issue_key(ctx, world.admin, registration=key.registration)
    other = prepare()
    for changed, expires in [
        (KeyRegistration(key.identifier, other.registration.verifier), None),
        (other.registration, None),
        (key.registration, world.database.clock.now()),
    ]:
        with pytest.raises(StorageConflict):
            await world.identity.issue_key(ctx, world.admin, registration=changed, expires=expires)
    with pytest.raises(StorageConflict):
        await world.identity.issue_key(world.request(), world.admin, registration=key.registration)
    after = await store_observation(world, ctx, action)
    assert confirmed.identifier == key.identifier
    assert (
        committed["receipt"] == after["receipt"]
        and committed["keys"] == after["keys"]
        and committed["committed"] == after["committed"]
    )
    assert (await world.authenticate(key.take())).principal == ctx.principal
    observations(
        request,
        [committed, after],
        {
            "lost_response": True,
            "repeat": confirmed.identifier,
            "mismatch": "storage-conflict",
            "collision": "storage-conflict",
        },
    )


async def test_late_self_rotation_can_authenticate_and_confirm(world, monkeypatch, request):
    old = world.key.take()
    ctx = world.request(await world.authenticate(old))
    ref = Ref("other_registered", world.key.identifier, 1, ctx.tenant)
    key = prepare()
    action = "admin.key.rotate.committed"
    before = await store_observation(world, ctx, action)

    async def rotate():
        return await world.identity.rotate_key(ctx, ref, registration=key.registration)

    _, delivered = await call_at(
        world, monkeypatch, "administrative-request", "after-native", rotate
    )
    after = await store_observation(world, ctx, action)
    assert after["keys"][ref.id]["revoked"] and after["keys"][key.identifier]["enabled"]
    with pytest.raises(AuthenticationFailed):
        await world.authenticate(old)
    caller = await world.authenticate(key.take())
    replay = await world.identity.rotate_key(
        replace(caller, request_id=ctx.request_id), ref, registration=key.registration
    )
    repeated = await store_observation(world, ctx, action)
    assert repeated["committed"] == after["committed"] == before["committed"] + 1
    assert replay.identifier == key.identifier and caller.principal == ctx.principal
    observations(
        request,
        [before, after, repeated],
        {
            **delivered,
            "old_authenticated": False,
            "new_authenticated": True,
            "repeat": replay.identifier,
        },
    )
    assert_result(delivered, "after-native")


@pytest.mark.parametrize("path", ["bootstrap", "offline-recovery"])
async def test_offline_issuance_late_commit_and_bound_request(world, monkeypatch, request, path):
    key = prepare()
    ctx = world.request()
    if path == "bootstrap":
        ctx = replace(ctx, tenant=world.service.ids.new("ten"))
        action, namespace = "admin.bootstrap", "tenant"

        async def register(registration):
            return (
                await world.identity.bootstrap(
                    ctx, "New archive", "Curator", registration=registration
                )
            ).key
    else:
        action, namespace = "admin.recover", "offline-recovery"

        async def register(registration):
            return await OfflineRecovery(world.service).recover(
                ctx.tenant, ctx.principal, "Curator", ctx.request_id, registration=registration
            )

    before = await store_observation(world, ctx, action)
    _, delivered = await call_at(
        world, monkeypatch, namespace, "after-native", lambda: register(key.registration)
    )
    after = await store_observation(world, ctx, action)
    replay = await register(key.registration)
    with pytest.raises(StorageConflict):
        await register(prepare().registration)
    last = await store_observation(world, ctx, action)
    assert key.identifier not in before["keys"] and after["keys"][key.identifier]["enabled"]
    assert last["committed"] == after["committed"] == before["committed"] + 1
    assert (await world.authenticate(key.take(), tenant=ctx.tenant)).principal == ctx.principal
    assert replay.identifier == key.identifier and last["keys"] == after["keys"]
    observations(
        request,
        [before, after, last],
        {**delivered, "repeat": replay.identifier, "authenticated": True},
    )
    assert_result(delivered, "after-native")
