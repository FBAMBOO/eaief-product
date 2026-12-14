import asyncio
import json
import sys
from dataclasses import replace

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.adapters.storage import SQLUnit, postgres, sqlite
from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.errors import InvalidValue, MissingRecord, OperationTimeout, PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model.policy import INACTIVE, epoch
from eaief.ports import storage_timing, transaction
from eaief.services.policy import default_bundle, enforcement
from tests.policy.examples import permit
from tests.resilience.test_admin_deadline_diagnostics import ScriptedLoopClock
from tests.resilience.test_enforcement_phase_times import FAILURE, TIMEOUT, signals
from tests.storage.examples import bind_admin, together

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-17"),
    pytest.mark.case("T-AC17-P"),
]


async def test_chained_decision_binds_raw_and_delivered_effects(world):
    address = await world.install(permit("read", obligations=["redact"]))
    ref = world.target()
    before = await world.chain()
    with pytest.raises(PolicyDenied) as denied:
        await world.service.enforce(world.ctx, "read", ref)
    details = denied.value.problem_details()
    assert details["status"] == 403 and details["decision"] == denied.value.decision
    assert all(x not in str(details) for x in ("permit-action", "Unsupported", "redact", address))
    negative, audit, bundle = await world.evidence(details["decision"])
    assert (negative.effect, audit.outcome, audit.details.unpack()["raw_effect"]) == (
        "deny",
        "deny",
        "permit_with_obligations",
    )
    assert audit.details.unpack()["rules"] == ["permit-action"] and audit.details.unpack()[
        "raw_obligations"
    ] == ["redact"]
    assert (
        address == negative.policy_epoch == epoch(bundle) == audit.details.unpack()["policy_epoch"]
    )
    assert await world.chain() == before + 1
    positive = await world.service.enforce(world.ctx, "read", ref, supported=frozenset({"redact"}))
    accepted, audited, _ = await world.evidence(positive.id)
    assert (
        accepted == positive
        and audited.details.unpack()["raw_effect"] == audited.outcome == "permit_with_obligations"
    )
    assert await world.chain() == before + 2
    notes = await world.service.explain(
        world.ctx, Ref("policy_decision", negative.id, 1, world.ctx.tenant)
    )
    assert "permit-action" in notes and any("obligations" in msg for msg in notes)


async def test_no_active_bundle_and_foreign_address_are_audited(world):
    other = replace(world.ctx, tenant=world.service.ids.new("ten"))
    local = Ref("operation", world.service.ids.new("opr"), 1, other.tenant)
    with pytest.raises(PolicyDenied) as missing:
        await world.service.enforce(other, "read", local)
    async with transaction(world.database.store, other, False) as unit:
        from eaief.model import PolicyAuditRecord, PolicyDecision

        decision = await (await unit.repository(PolicyDecision)).get(
            Ref("policy_decision", missing.value.decision, 1, other.tenant)
        )
        (audit,) = await (await unit.repository(PolicyAuditRecord)).list()
        assert decision.effect == "deny" and audit.details.unpack()["explanation"] == [
            "No active policy."
        ]
        assert await (await unit.security()).bundle(decision.policy_epoch) == INACTIVE
        assert await (await unit.audit()).verify() == 1
    with pytest.raises(PolicyDenied) as foreign:
        await world.service.enforce(world.ctx, "admin.inspect", local)
    record, audit, _ = await world.evidence(foreign.value.decision)
    assert record.resource.tenant == world.ctx.tenant and audit.outcome == "deny"
    assert (
        await world.service.enforce(world.ctx, "admin.inspect", world.tenant)
    ).effect == "permit"


async def test_rejected_bundle_preserves_active_revision_and_rollback_is_audited(world):
    address = await world.install(permit("read"))
    ref = world.target()
    for invalid in ("rules: []\nrules: []", "lattice: {}"):
        with pytest.raises(InvalidValue):
            await world.policies.install(world.request(), world.tenant, invalid)
        assert (await world.service.enforce(world.ctx, "read", ref)).policy_epoch == address
    with pytest.raises(MissingRecord):
        await world.policies.activate(world.request(), world.tenant, "sha256:" + "0" * 64)
    await world.policies.activate(world.request(), world.tenant, epoch(default_bundle()))
    with pytest.raises(PolicyDenied) as denied:
        await world.service.enforce(world.ctx, "read", ref)
    assert (await world.evidence(denied.value.decision))[0].policy_epoch == epoch(default_bundle())
    await world.policies.activate(world.request(), world.tenant, address)
    assert (await world.service.enforce(world.ctx, "read", ref)).policy_epoch == address
    async with world.database.admin.begin() as con:
        await bind_admin(con, world.ctx)
        entries = [
            json.loads(v)
            for v in await con.scalars(
                audit_entries.select()
                .with_only_columns(audit_entries.c.wire)
                .order_by(audit_entries.c.sequence)
            )
        ]
    activations = [
        v["details"]["epoch"] for v in entries if v["action"] == "admin.policy.activate.committed"
    ]
    assert activations == [address, epoch(default_bundle()), address]


async def test_concurrent_enforcement_produces_one_record_per_call(world, concurrent_policy):
    service = concurrent_policy(world.service.engine)
    before = await world.chain()
    deliveries = {}

    async def run(i):
        try:
            result = await service.enforce(
                world.ctx, "admin.inspect" if i % 2 else "read", world.tenant
            )
            deliveries[result.id] = (i, "returned", result.effect)
        except PolicyDenied as problem:
            deliveries[problem.decision] = (i, "refused", "deny")

    await together(12, run)
    assert len(deliveries) == 12
    assert await world.chain() == before + 12
    async with world.database.admin.begin() as con:
        await bind_admin(con, world.ctx)
        entries = await con.scalars(
            audit_entries.select()
            .with_only_columns(audit_entries.c.wire)
            .where(audit_entries.c.tenant == world.ctx.tenant, audit_entries.c.sequence > before)
        )
        committed = {entry["decision"]["id"]: entry for entry in map(json.loads, entries)}
    assert committed.keys() == deliveries.keys()
    for identifier, (i, delivery, effect) in deliveries.items():
        assert (delivery, effect) == (("returned", "permit") if i % 2 else ("refused", "deny"))
        decision, audit, bundle = await world.evidence(identifier)
        assert committed[identifier]["digest"] == audit.digest
        assert decision.effect == audit.outcome == audit.details.unpack()["raw_effect"] == effect
        assert decision.policy_epoch == epoch(bundle)


async def test_second_process_reads_active_revision_on_every_decision(world):
    data = dict(
        dsn=world.database.store.engine.url.render_as_string(hide_password=False),
        tenant=world.ctx.tenant,
        principal=world.ctx.principal,
    )
    if world.database.name == "postgres":
        async with world.database.admin.connect() as con:
            data["schema"] = await con.scalar(text("SELECT current_schema()"))
    async with await anyio.open_process([sys.executable, "-m", "tests.policy.reader"]) as child:
        with anyio.fail_after(20):
            output = BufferedByteReceiveStream(child.stdout)
            await child.stdin.send(json.dumps(data).encode("utf-8") + b"\n")

            async def read():
                await child.stdin.send(b"read\n")
                return json.loads(await output.receive_until(b"\n", max_bytes=1024))

            assert await read() == ["deny", epoch(default_bundle())]
            address = await world.install(permit("read"))
            assert await read() == ["permit", address]
            await world.policies.activate(world.request(), world.tenant, epoch(default_bundle()))
            assert await read() == ["deny", epoch(default_bundle())]
            # Re-select the permitting address on the same long-lived adapter.
            await world.policies.activate(world.request(), world.tenant, address)
            assert await read() == ["permit", address]
            await child.stdin.aclose()
            assert await child.wait() == 0


STORAGE_INTERVALS = (
    "reader_checkout",
    "reader_begin",
    "reader_fetch",
    "reader_release",
    "commit_entry",
    "commit_driver",
    "commit_return",
)


@pytest.mark.parametrize("interval", STORAGE_INTERVALS)
async def test_storage_delay_locates_only_the_stalled_interval(
    world, monkeypatch, caplog, interval
):
    """Advance time inside one real transaction operation, independent of the observer."""
    store = world.database.store
    service = world.service
    ctx = world.request()
    reader = interval.startswith("reader_")
    dialect = sqlite if store.engine.dialect.name == "sqlite" else postgres
    # The first transaction reads authority. The second records the audit.
    owner, method, occurrence = {
        "reader_checkout": (store, "_begin", 1),
        "reader_begin": (dialect, "bind_context", 1),
        "reader_fetch": (enforcement, "authority", 1),
        "reader_release": (AsyncConnection, "close", 1),
        "commit_entry": (SQLUnit, "commit", 2),
        "commit_driver": (AsyncConnection, "commit", 2),
        "commit_return": (AsyncConnection, "commit" if dialect is sqlite else "close", 2),
    }[interval]
    original = getattr(owner, method)
    calls = 0
    delay = service.timeout - int(reader)
    with monkeypatch.context() as patch:
        clock = ScriptedLoopClock(patch)
        patch.setattr(storage_timing, "monotonic", lambda: clock.now)
        if reader:
            enforce = service.enforce

            async def authorize(*args, **kwargs):
                # The outer administrative deadline must expire first.
                clock.now += 1
                return await enforce(*args, **kwargs)

            patch.setattr(service, "enforce", authorize)

        async def delayed(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == occurrence:
                if interval == "commit_return" and dialect is sqlite:
                    # The worker has committed. Delay the handoff before the SQL
                    # adapter regains control, rather than delaying connection close.
                    result = await original(*args, **kwargs)
                    clock.now += delay
                    return result
                clock.now += delay
                if reader and method != "close":
                    await asyncio.Future()
                # Release and commit are shielded. Let the real operation finish.
            return await original(*args, **kwargs)

        patch.setattr(owner, method, delayed)
        if reader:
            with pytest.raises(OperationTimeout) as refused:
                await world.identity.set_role(ctx, world.tenant, "archivist", True)
        else:
            with pytest.raises(PolicyDenied) as refused:
                await service.enforce(ctx, "admin.inspect", world.tenant)

    assert calls >= occurrence
    (raw,) = signals(caplog, TIMEOUT if reader else FAILURE)
    assert raw["request_id"] == ctx.request_id
    assert raw["exception_type"] == "TimeoutError"
    assert raw["phase"] == ("authorization" if reader else "commit")
    allowed = {
        "request_id",
        "exception_type",
        "phase",
        "elapsed_seconds",
        "storage_elapsed_seconds",
    }
    assert set(raw) == allowed | ({"retries", "authorization_elapsed_seconds"} if reader else set())
    times = raw["storage_elapsed_seconds"]
    assert set(times) <= set(STORAGE_INTERVALS)
    assert {name: value for name, value in times.items() if value} == {interval: delay}
    for private in (ctx.tenant, ctx.principal, "archivist", "admin.inspect", "SELECT "):
        assert private not in json.dumps(raw)

    if reader:
        assert (
            refused.value.problem_details()
            == OperationTimeout("The administrative deadline expired.").problem_details()
        )
        async with transaction(store, ctx, write=False) as unit:
            assert await (await unit.security()).get("role", "archivist") is None
    else:
        assert (
            refused.value.problem_details()
            == PolicyDenied(decision=refused.value.decision).problem_details()
        )
        decision, audit, _ = await world.evidence(refused.value.decision)
        assert decision.effect == audit.outcome == "permit"


async def test_timely_storage_delivers_permit_and_role_without_warning(world, caplog):
    decision = await world.service.enforce(world.request(), "admin.inspect", world.tenant)
    stored, audit, _ = await world.evidence(decision.id)
    assert stored == decision and decision.effect == audit.outcome == "permit"
    await world.identity.set_role(world.request(), world.tenant, "archivist", True)
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert (await (await unit.security()).get("role", "archivist")).unpack() == {
            "enabled": True
        }
    assert signals(caplog, FAILURE) == signals(caplog, TIMEOUT) == []
