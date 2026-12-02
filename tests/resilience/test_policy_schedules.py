import asyncio

import anyio
import pytest

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore, SQLUnit
from eaief.adapters.storage.audit import AuditChain
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.errors import PolicyDenied, StorageError
from eaief.model import JsonObject
from eaief.model.policy import epoch
from eaief.ports import transaction
from eaief.services.policy import Enforcement, default_bundle
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.resilience,
    pytest.mark.ac("WP04-A2"),
    pytest.mark.case("enforcement-failure-schedules"),
]


async def test_audit_write_failure_withholds_raw_permit_and_recovers(world, monkeypatch):
    before = await world.chain()
    append = AuditChain.append
    raw = []

    async def fail(chain, audit):
        raw.append(audit.outcome)
        raise StorageError("Synthetic write failure")

    monkeypatch.setattr(AuditChain, "append", fail)
    with pytest.raises(PolicyDenied):
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    assert raw == ["permit"] and await world.chain() == before
    monkeypatch.setattr(AuditChain, "append", append)
    assert (
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ).effect == "permit"
    assert await world.chain() == before + 1


async def test_caller_holding_writer_gets_bounded_refusal_and_rollback_control(world):
    # Start the caller transaction on a different connection, in the same task. It
    # cannot release its writer until enforce returns. The SQLite driver has a busy budget.
    db = world.database
    other = database_engine(db.store.engine.url, timeout_ms=70) if db.name == "sqlite" else None
    store = SQLStore(other, db.clock, timeout_ms=70) if other is not None else db.store
    service = Enforcement(store, db.clock, lambda: BuiltinEngine(db.clock), timeout=0.3)
    before = await world.chain()
    caller = await db.store.begin(world.ctx)
    try:
        await (await caller.security()).put("caller", "pending", JsonObject({"pending": "change"}))
        with anyio.fail_after(3), pytest.raises(PolicyDenied):
            await service.enforce(world.ctx, "read", world.tenant)
    finally:
        await caller.rollback()
        if other is not None:
            await other.dispose()
    assert await world.chain() == before
    # When an audit writer can be acquired, the durable denial is independent of a later caller rollback.
    with pytest.raises(PolicyDenied) as denied:
        await world.service.enforce(world.ctx, "read", world.tenant)
    caller = await db.store.begin(world.ctx)
    await (await caller.security()).put("caller", "pending", JsonObject({"pending": "change"}))
    await caller.rollback()
    assert (await world.evidence(denied.value.decision))[1].outcome == "deny"
    assert (
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ).effect == "permit"
    assert await world.chain() == before + 2


@pytest.mark.parametrize(
    "stage",
    [
        "before-audit",
        "during-commit",
        "after-commit",
        "cancelled-engine-returns",
        "timeout",
        "audit-timeout",
        "engine-raises",
    ],
)
async def test_interrupted_enforcement_never_delivers_late_permit(world, monkeypatch, stage):
    before = await world.chain()
    entered = asyncio.Event()
    engine_raw = []

    class Engine(BuiltinEngine):
        async def decide(self, context, request):
            result = await super().decide(context, request)
            engine_raw.append(result.effect)
            if stage == "engine-raises":
                raise ValueError("Synthetic evaluation error")
            if stage == "timeout":
                # A bounded engine expires while a healthy audit store still has time.
                with anyio.fail_after(0.3):
                    await asyncio.Future()
            if stage == "cancelled-engine-returns":
                entered.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    return result
            return result

    service = Enforcement(
        world.database.store,
        world.database.clock,
        lambda: Engine(world.database.clock),
        timeout=1 if stage == "audit-timeout" else 4,
    )
    original_append = AuditChain.append
    original_commit = SQLUnit.commit
    if stage in ("before-audit", "audit-timeout"):

        async def append(chain, record):
            entered.set()
            await asyncio.Future()

        monkeypatch.setattr(AuditChain, "append", append)
    if stage in ("during-commit", "after-commit"):

        async def commit(unit):
            if not unit.scope.write:
                return await original_commit(unit)
            if stage == "after-commit":
                await original_commit(unit)
            entered.set()
            try:
                await asyncio.Future()
            finally:
                if not unit.scope.closed:
                    await unit.rollback()

        monkeypatch.setattr(SQLUnit, "commit", commit)
    delivered = []

    async def call():
        delivered.append((await service.enforce(world.ctx, "admin.inspect", world.tenant)).effect)

    task = asyncio.create_task(call())
    with anyio.fail_after(6):
        if stage not in ("timeout", "audit-timeout", "engine-raises"):
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(PolicyDenied):
                await task
    monkeypatch.setattr(AuditChain, "append", original_append)
    monkeypatch.setattr(SQLUnit, "commit", original_commit)
    assert engine_raw == ["permit"] and delivered == []
    assert await world.chain() == before + int(
        stage in ("after-commit", "engine-raises", "timeout")
    )
    assert (
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ).effect == "permit"


async def test_activation_serializes_with_inflight_evaluation(world):
    previous = await world.install(permit("read"))
    entered, release = asyncio.Event(), asyncio.Event()
    observed = []

    class Paused(BuiltinEngine):
        async def decide(self, ctx, request):
            result = await super().decide(ctx, request)
            observed.append((result.effect, result.policy_epoch))
            entered.set()
            await release.wait()
            return result

    service = Enforcement(
        world.database.store, world.database.clock, lambda: Paused(world.database.clock)
    )
    inflight = asyncio.create_task(service.enforce(world.ctx, "read", world.tenant))
    await entered.wait()
    current = epoch(default_bundle())
    try:
        with anyio.fail_after(3):
            await world.policies.activate(world.request(), world.tenant, current)
    finally:
        release.set()
        (outcome,) = await asyncio.gather(inflight, return_exceptions=True)
    assert observed == [("permit", previous), ("deny", current)]
    assert isinstance(outcome, PolicyDenied)
    decision, audit, _ = await world.evidence(outcome.decision)
    assert decision.policy_epoch == current and audit.outcome == "deny"


@pytest.mark.parametrize(
    "case", ["wrong-epoch", "wrong-target", "inconsistent-obligations", "unguarded-egress"]
)
async def test_service_revalidates_engine_result_before_delivery(world, case):
    from eaief.adapters.policy.builtin import BuiltinEngine
    from eaief.model import JsonObject, PolicyRequest
    from eaief.model.policy import policy_decision
    from tests.policy.examples import permit

    dest = world.target(prefix="dst")
    epoch = await world.install(permit("egress.*"), destinations={dest.id: "public"})

    class Unchecked(BuiltinEngine):
        async def decide(self, ctx, req):
            request = PolicyRequest(
                action=req.action,
                resource=world.tenant if case == "wrong-target" else req.resource,
                attributes=req.attributes,
            )
            return policy_decision(
                self.clock,
                self.ids,
                ctx,
                request,
                epoch + "x" if case == "wrong-epoch" else epoch,
                "permit_with_obligations" if case == "inconsistent-obligations" else "permit",
            )

        async def explain(self, ctx, decision):
            return ("Synthetic raw permit.",)

    service = Enforcement(
        world.database.store, world.database.clock, lambda: Unchecked(world.database.clock)
    )
    with pytest.raises(PolicyDenied) as denied:
        await service.enforce(
            world.ctx,
            "egress.model",
            dest,
            attributes=JsonObject(
                {"classification": "internal" if case == "unguarded-egress" else "public"}
            ),
        )
    decision, audit, _ = await world.evidence(denied.value.decision)
    assert decision.effect == "deny" and audit.details.unpack()["raw_effect"] in (
        "permit",
        "permit_with_obligations",
    )
    assert (
        await world.service.enforce(
            world.ctx, "egress.model", dest, attributes=JsonObject({"classification": "public"})
        )
    ).effect == "permit"


async def test_cancel_consumed_while_confirming_real_commit_still_withholds_permit(
    world, monkeypatch
):
    original = SQLUnit.commit
    committed = asyncio.Event()

    async def late_ack(unit):
        await original(unit)
        if not unit.scope.write:
            return
        committed.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            # Model a driver finishing successfully after consuming direct Task.cancel().
            return

    before = await world.chain()
    monkeypatch.setattr(SQLUnit, "commit", late_ack)
    call = asyncio.create_task(world.service.enforce(world.ctx, "admin.inspect", world.tenant))
    with anyio.fail_after(4):
        await committed.wait()
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
    monkeypatch.setattr(SQLUnit, "commit", original)
    assert await world.chain() == before + 1
    assert (
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ).effect == "permit"


@pytest.mark.parametrize("change", ["identity", "policy"])
async def test_administrative_write_rechecks_authorisation_under_its_own_lock(
    world, monkeypatch, change
):
    import yaml

    # A second administrator can act in the interval between authorisation and effect.
    other = world.target(prefix="pri")
    await world.identity.create_principal(
        world.request(), other, "Second curator", ("administrator",)
    )
    ctx = await world.authenticate((await world.identity.issue_key(world.request(), other)).take())
    bundle = default_bundle().unpack()
    bundle["rules"].append({"id": "closed", "action": "admin.role.set", "effect": "forbid"})
    address = await world.policies.install(world.request(ctx), world.tenant, yaml.safe_dump(bundle))
    original = world.service.enforce
    first = True

    async def race(caller, action, resource, **kwargs):
        nonlocal first
        result = await original(caller, action, resource, **kwargs)
        if first and action == "admin.role.set":
            first = False
            if change == "identity":
                await world.identity.assign_roles(world.request(ctx), world.admin, ())
            else:
                await world.policies.activate(world.request(ctx), world.tenant, address)
        return result

    monkeypatch.setattr(world.service, "enforce", race)
    with pytest.raises(PolicyDenied):
        await world.identity.set_role(world.request(), world.tenant, "blocked", True)
    async with transaction(world.database.store, ctx, False) as unit:
        assert await (await unit.security()).get("role", "blocked") is None
    if change == "policy":
        await world.policies.activate(world.request(ctx), world.tenant, epoch(default_bundle()))
    await world.identity.set_role(world.request(ctx), world.tenant, "allowed", True)
