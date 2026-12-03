"""Synthetic, authorized administrative updates on real stores. Diagnostic branch only."""

import asyncio
import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.adapters.storage.schema import audit_entries, security_state
from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, OperationTimeout
from eaief.ports import transaction
from eaief.services.policy import default_bundle, enforcement
from tests.policy.examples import permit

pytestmark = [pytest.mark.anyio]


async def snapshot(world, ctx, action):
    """Observe committed rows via a separate reader. Never return digests or secret material."""
    key = digest({"actor": ctx.principal, "request": ctx.request_id})
    async with transaction(world.database.store, ctx, write=False) as unit:
        state = await unit.security()
        active = (await state.get("policy", "active")).unpack()["epoch"]
        receipt = await state.get("administrative-request", key)
        record = receipt.unpack() if receipt is not None else None
        db = unit.scope.db
        audit = [
            json.loads(line)
            for line in await db.scalars(
                select(audit_entries.c.wire).where(audit_entries.c.tenant == ctx.tenant)
            )
        ]
        committed = [r for r in audit if r["action"] == action + ".committed"]
        key_rows = (
            await db.execute(
                select(security_state.c.key, security_state.c.document).where(
                    security_state.c.tenant == ctx.tenant, security_state.c.namespace == "key"
                )
            )
        ).all()
        return dict(
            active=active,
            receipt=record["result"] if record else None,
            audit_count=len(committed),
            audit_matches_receipt=bool(
                record
                and any(
                    r["decision"]["id"] == record["decision"] and r["details"] == record["result"]
                    for r in committed
                )
            ),
            verified_entries=await (await unit.audit()).verify(),
            enabled={ident: json.loads(doc)["enabled"] for ident, doc in key_rows},
        )


async def held_call(world, ctx, call, point, patch):
    """Advance the loop clock at a handshake inside Scope.finish's real shield."""
    loop = asyncio.get_running_loop()
    original_time = loop.time
    original_budget = enforcement._operation_budget
    original_enter = enforcement._ChangePhases.enter
    original_commit = AsyncConnection.commit
    reached, release = asyncio.Event(), asyncio.Event()
    target_scope = None
    admin_commit = False
    driver = None
    cancelled_inside = False
    offset = 0.0
    task = None

    @contextmanager
    def watch_budget(seconds):
        nonlocal target_scope
        with original_budget(seconds) as scope:
            if target_scope is None and asyncio.current_task() is task:
                assert seconds == world.service.timeout == 5
                target_scope = scope
            yield scope

    def watch_phase(phases, label):
        nonlocal admin_commit
        original_enter(phases, label)
        if asyncio.current_task() is task and label == "commit" and phases.phase == label:
            admin_commit = True

    async def hold(db):
        nonlocal driver
        if not admin_commit or asyncio.current_task() is not task or driver is not None:
            return await original_commit(db)
        driver = db.sync_connection.connection.driver_connection
        if point == "after-native":
            await original_commit(db)
        reached.set()
        await release.wait()
        if point == "before-native":
            await original_commit(db)

    def release_after_timer():
        nonlocal cancelled_inside
        cancelled_inside = target_scope.cancel_called
        release.set()

    with patch.context() as scoped:
        scoped.setattr(loop, "time", lambda: original_time() + offset)
        scoped.setattr(enforcement, "_operation_budget", watch_budget)
        scoped.setattr(enforcement._ChangePhases, "enter", watch_phase)
        scoped.setattr(AsyncConnection, "commit", hold)
        task = asyncio.create_task(call(ctx))
        gate_wait = asyncio.create_task(reached.wait())
        try:
            ready, _ = await asyncio.wait((task, gate_wait), return_when=asyncio.FIRST_COMPLETED)
            if task in ready:
                await task
                pytest.fail("The administrative transaction did not reach its commit gate")
            native_open = (
                driver.in_transaction
                if world.database.name == "sqlite"
                else driver.is_in_transaction()
            )
            assert native_open is (point == "before-native")
            loop.call_at(target_scope.deadline + 0.1, release_after_timer)
            offset = target_scope.deadline - original_time() + 1.0
            with pytest.raises(OperationTimeout) as refusal:
                await task
            assert cancelled_inside and target_scope.cancel_called
            assert str(refusal.value) == "The administrative deadline expired."
            notes = refusal.value.__notes__
            assert len(notes) == 1
            name, payload = notes[0].split(" ", 1)
            signal = json.loads(payload)
            assert name == "eaief.policy.change.timeout" and signal["phase"] == "commit"
        finally:
            release.set()
            gate_wait.cancel()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, gate_wait, return_exceptions=True)
    return native_open, driver, signal


@pytest.mark.parametrize("point", ["before-native", "after-native", "ordinary"])
@pytest.mark.parametrize("operation", ["activate", "issue-key"])
async def test_observed_commit_outcome_and_replay(world, monkeypatch, request, operation, point):
    ctx = world.request()
    pool = world.database.store.engine.sync_engine.pool
    drivers = set()

    def track_driver(dbapi, record, proxy):
        drivers.add(dbapi.driver_connection)

    event.listen(pool, "checkout", track_driver)
    request.addfinalizer(lambda: event.remove(pool, "checkout", track_driver))
    target = None
    if operation == "activate":
        document = default_bundle().unpack()
        document["rules"].append(permit("read"))
        target = await world.policies.install(
            world.request(), world.tenant, yaml.safe_dump(document)
        )
        action = "admin.policy.activate"

        async def call(req):
            return await world.policies.activate(req, world.tenant, target)
    else:
        action = "admin.key.issue"

        async def call(req):
            return await world.identity.issue_key(req, world.admin)

    before = await snapshot(world, ctx, action)
    assert before["receipt"] is None and (target is None or before["active"] != target)
    pending = set(asyncio.all_tasks())
    baseline_threads = set(threading.enumerate())
    output = {"backend": world.database.name, "operation": operation, "schedule": point}
    driver = None
    if point == "ordinary":
        result = await call(ctx)
        output["caller"] = "success"
        output["first_result"] = result if operation == "activate" else result.identifier
        if operation == "activate":
            assert result == target
        else:
            assert (await world.authenticate(result.take())).principal == ctx.principal
            with pytest.raises(InvalidValue):
                result.take()
            output["initial_secret_delivered"] = True
    else:
        native_open, driver, signal = await held_call(world, ctx, call, point, monkeypatch)
        output.update(
            caller="OperationTimeout",
            signal=signal,
            native_transaction_open_at_gate=native_open,
            initial_secret_delivered=False if operation == "issue-key" else None,
        )
        assert not (
            driver.in_transaction if world.database.name == "sqlite" else driver.is_in_transaction()
        )
    checked_out_after = pool.checkedout()
    assert checked_out_after == 0
    pending_after = set(asyncio.all_tasks()) - pending
    assert not pending_after
    after = await snapshot(world, ctx, action)
    assert after["audit_count"] == before["audit_count"] + 1 and after["audit_matches_receipt"]
    # One preflight decision and the committed change. An ordinary key usability check is read-only.
    assert after["verified_entries"] == before["verified_entries"] + 2
    other = world.request()
    replay = await call(ctx)
    same = await snapshot(world, ctx, action)
    assert same["audit_count"] == after["audit_count"] and same["receipt"] == after["receipt"]
    assert same["verified_entries"] == after["verified_entries"] + 1
    fresh = await call(other)
    distinct = await snapshot(world, other, action)
    assert distinct["audit_count"] == after["audit_count"] + 1 and distinct["audit_matches_receipt"]
    if operation == "activate":
        assert (
            after["receipt"] == {"epoch": target} and replay == target == fresh == after["active"]
        )
        assert (
            await world.service.enforce(world.request(), "admin.inspect", world.tenant)
        ).policy_epoch == target
        output.update(
            replay="same epoch", different_request="same epoch, own receipt and committed audit"
        )
    else:
        ident = after["receipt"]["identifier"]
        assert after["receipt"] == {"identifier": ident} and after["enabled"][ident] is True
        assert set(after["enabled"]) - set(before["enabled"]) == {ident}
        assert replay.identifier == ident
        with pytest.raises(InvalidValue, match="already been disclosed"):
            replay.take()
        assert (
            fresh.identifier != ident
            and distinct["enabled"][ident]
            and distinct["enabled"][fresh.identifier]
        )
        assert (await world.authenticate(fresh.take())).principal == ctx.principal
        if point == "ordinary":
            assert result.identifier == ident
        output.update(
            replay="same identifier, secret unavailable",
            different_request="different usable key, original still enabled",
        )
    output["same_result"] = replay if operation == "activate" else replay.identifier
    output["different_result"] = fresh if operation == "activate" else fresh.identifier
    assert pool.checkedout() == 0 and drivers
    await world.database.store.engine.dispose()
    pending_disposed = set(asyncio.all_tasks()) - pending
    assert not pending_disposed
    open_drivers = [
        db
        for db in drivers
        if (db._thread.is_alive() if world.database.name == "sqlite" else not db.is_closed())
    ]
    assert not open_drivers
    new_workers = [
        t
        for t in set(threading.enumerate()) - baseline_threads
        if "_connection_worker_thread" in t.name
    ]
    assert not new_workers
    physical = dict(
        before=before,
        after_first_call=after,
        after_same_request=same,
        after_different_request=distinct,
        request_id=ctx.request_id,
        different_request_id=other.request_id,
        checked_out_after_call=checked_out_after,
        pending_after_call=len(pending_after),
        drivers_observed=len(drivers),
        drivers_open_after_dispose=len(open_drivers),
        pending_after_dispose=len(pending_disposed),
        new_workers_after_dispose=len(new_workers),
    )
    name = f"{world.database.name}-{operation}-{point}.json"
    for folder, observation in (("raw-store", physical), ("delivered", output)):
        dest = Path(os.environ["R42_CONTAINMENT"]) / folder
        dest.mkdir(parents=True, exist_ok=True)
        (dest / name).write_text(json.dumps(observation, indent=2), encoding="utf-8")
