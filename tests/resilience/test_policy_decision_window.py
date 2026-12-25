"""Decision linearization, concurrent compilation and stable administrative deadlines."""

import asyncio
import json
from dataclasses import replace

import anyio
import pytest

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.kernel.errors import EAIEFError, PolicyDenied
from eaief.model import JsonObject
from eaief.ports import transaction
from eaief.services.admin import generate_key
from eaief.services.policy import Enforcement
from tests.policy.examples import permit
from tests.resilience.test_admin_deadline_diagnostics import ScriptedLoopClock

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.resilience,
    pytest.mark.ac("WP04-A2"),
    pytest.mark.case("decision-commit-window"),
]


async def test_six_slow_decisions_overlap_and_load_revision_once(world, request, concurrent_policy):
    await world.install(permit("read"))
    loads, raw = [], []
    cohort = 6
    in_flight = peak = 0
    all_inside = anyio.Event()

    class Measured(BuiltinEngine):
        async def load(self, ctx, document):
            loads.append(ctx.tenant)
            await anyio.lowlevel.checkpoint()
            await super().load(ctx, document)

        async def decide(self, ctx, req):
            nonlocal in_flight, peak
            in_flight += 1
            try:
                peak = max(peak, in_flight)
                if in_flight == cohort:
                    all_inside.set()
                await all_inside.wait()
                result = await super().decide(ctx, req)
                raw.append(result.effect)
                return result
            finally:
                in_flight -= 1

    service = concurrent_policy(lambda: Measured(world.database.clock))
    start = anyio.current_time()
    results = await asyncio.gather(
        *(service.enforce(world.ctx, "read", world.tenant) for _ in range(cohort)),
        return_exceptions=True,
    )
    elapsed = anyio.current_time() - start
    delivered = [getattr(result, "effect", type(result).__name__) for result in results]
    request.node.user_properties.extend(
        [
            ("seconds_for_six", elapsed),
            ("peak_evaluations", peak),
            ("loads", len(loads)),
            ("raw_permits", raw.count("permit")),
            ("delivered_permits", delivered.count("permit")),
        ]
    )
    assert peak == cohort
    assert len(loads) == 1
    assert raw == delivered == ["permit"] * cohort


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
    ctx = await world.authenticate((await world.issue_key(world.request(), reader)).take())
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

    async def concurrent_change():
        if mutation == "unrelated-write":
            async with transaction(world.database.store, world.ctx) as unit:
                await (await unit.security()).put("example", "status", JsonObject({"ready": True}))
        elif mutation == "activation":
            from eaief.model.policy import epoch
            from eaief.services.policy import default_bundle

            await world.policies.activate(world.request(), world.tenant, epoch(default_bundle()))
        elif mutation == "remove-role":
            await world.identity.assign_roles(world.request(), reader, ())
        else:
            await world.identity.set_enabled(world.request(), reader, False)

    with anyio.fail_after(3):
        await entered.wait()
    writer = asyncio.create_task(concurrent_change())
    try:
        finished, _ = await asyncio.wait({writer}, timeout=1.5)
    finally:
        resume.set()
        outcome, changed = await asyncio.gather(task, writer, return_exceptions=True)
    assert writer in finished and changed is None, (
        mutation,
        raw,
        getattr(outcome, "effect", None),
        changed,
    )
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
    candidate = generate_key()
    old_issue = world.identity._issue

    async def block(*_):
        # Expire the real outer scope only after the native transaction has staged its write.
        loop_clock.now += service.timeout
        await anyio.sleep_forever()

    async def stage(unit):
        await (await unit.security()).put("example", "staged", JsonObject({"ready": True}))
        return await block()

    service.timeout = 0.3
    if operation == "bootstrap":
        monkeypatch.setattr(world.identity, "_issue", block)
    with monkeypatch.context() as timing:
        loop_clock = ScriptedLoopClock(timing)
        with pytest.raises(EAIEFError) as found:
            if operation == "bootstrap":
                await world.identity.bootstrap(
                    ctx, "Annex", "Steward", registration=candidate.registration
                )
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
        await world.identity.bootstrap(ctx, "Annex", "Steward", registration=candidate.registration)
        assert (
            await world.authenticate(candidate.take(), tenant=ctx.tenant)
        ).principal == ctx.principal
    else:
        await world.identity.set_role(world.request(), world.tenant, "operator", True)


async def test_evaluation_share_expiry_commits_a_denial(world, monkeypatch, caplog):
    raw = []

    class Paused(BuiltinEngine):
        async def decide(self, ctx, request):
            raw.append((await super().decide(ctx, request)).effect)
            # Cross the evaluation share, leaving the outer budget available for the denial.
            clock.now += service.timeout / 2
            await anyio.sleep_forever()

    service = Enforcement(
        world.database.store, world.database.clock, lambda: Paused(world.database.clock)
    )
    before = await world.chain()
    with monkeypatch.context() as timing:
        clock = ScriptedLoopClock(timing)
        with pytest.raises(PolicyDenied) as refused:
            await service.enforce(world.request(), "admin.inspect", world.tenant)
    stored, audit, _ = await world.evidence(refused.value.decision)
    assert raw == ["permit"] and stored.effect == audit.outcome == "deny"
    assert await world.chain() == before + 1
    (failure,) = [
        json.loads(row.getMessage())["attributes"]
        for row in caplog.records
        if row.name == "eaief.telemetry" and "eaief.policy.enforcement.failure" in row.getMessage()
    ]
    assert (failure["phase"], failure["exception_type"]) == ("evaluation", "TimeoutError")
    assert failure["elapsed_seconds"]["evaluation"] == service.timeout / 2
    healthy = await world.service.enforce(world.request(), "admin.inspect", world.tenant)
    assert healthy.effect == (await world.evidence(healthy.id))[1].outcome == "permit"


async def test_engine_load_decide_and_explain_have_no_open_database_unit(world, monkeypatch):
    units, observed = [], []
    begin = world.database.store.begin

    async def opened(*args, **kwargs):
        unit = await begin(*args, **kwargs)
        units.append(unit)
        return unit

    class Observed(BuiltinEngine):
        async def load(self, ctx, document):
            observed.append(("load", sum(not u.scope.closed for u in units)))
            await super().load(ctx, document)

        async def decide(self, ctx, request):
            observed.append(("decide", sum(not u.scope.closed for u in units)))
            return await super().decide(ctx, request)

        async def explain(self, ctx, decision):
            observed.append(("explain", sum(not u.scope.closed for u in units)))
            return await super().explain(ctx, decision)

    before = await world.chain()
    monkeypatch.setattr(world.database.store, "begin", opened)
    service = Enforcement(
        world.database.store, world.database.clock, lambda: Observed(world.database.clock)
    )
    assert (await service.enforce(world.ctx, "admin.inspect", world.tenant)).effect == "permit"
    assert observed == [("load", 0), ("decide", 0), ("explain", 0)]
    assert [unit.scope.write for unit in units] == [False, True]
    assert await world.chain() == before + 1


async def test_engine_timeout_leaves_time_to_commit_a_slow_audit_denial(world, monkeypatch):
    from eaief.adapters.storage.audit import AuditChain

    raw, staged, shares = [], [], []

    class Unavailable(BuiltinEngine):
        async def decide(self, ctx, req):
            raw.append((await super().decide(ctx, req)).effect)
            # Let AnyIO cancel the stalled engine at the actual evaluation deadline.
            deadline = anyio.current_effective_deadline()
            shares.append(deadline - clock.now)
            clock.now = deadline
            await anyio.sleep_forever()

    append = AuditChain.append
    budget = 2.0

    async def slow_denial(chain, audit):
        staged.append(audit.outcome)
        if audit.outcome == "deny":
            # Model a reachable audit store whose write consumes 56% of the SLA.
            clock.now += budget * 0.56
            await anyio.lowlevel.checkpoint()
        await append(chain, audit)

    service = Enforcement(
        world.database.store,
        world.database.clock,
        lambda: Unavailable(world.database.clock),
        timeout=budget,
    )
    before = await world.chain()
    monkeypatch.setattr(AuditChain, "append", slow_denial)
    # Keep the loop's time origin so restoring it does not expire asyncpg cleanup.
    start = anyio.current_time()
    with monkeypatch.context() as timing:
        clock = ScriptedLoopClock(timing)
        clock.now = start
        with pytest.raises(PolicyDenied) as error:
            await service.enforce(world.ctx, "admin.inspect", world.tenant)
    assert shares == pytest.approx([budget / 3])
    assert raw == ["permit"] and staged == ["deny"]
    assert await world.chain() == before + 1
    stored, audit, _ = await world.evidence(error.value.decision)
    assert stored.effect == audit.outcome == "deny"
    assert (
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ).effect == "permit"
