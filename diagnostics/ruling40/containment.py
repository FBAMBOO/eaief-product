"""Run separately after the default selection, on one synthetic SQLite store."""

import json
import os
import sqlite3
from pathlib import Path
from time import perf_counter

import anyio
import pytest
import yaml

from eaief.kernel.canonical import digest
from eaief.kernel.errors import OperationTimeout
from eaief.ports import transaction
from eaief.services.policy import default_bundle
from eaief.services.policy.enforcement import active_address
from tests.policy.examples import permit

pytestmark = pytest.mark.anyio


async def inspect_store(world, ctx, request_key):
    pool = world.database.store.engine.sync_engine.pool
    checked_out = pool.checkedout()
    # Another physical connection must be able to reserve the writer immediately.
    independent = sqlite3.connect(world.database.path, timeout=0)
    try:
        independent.execute("BEGIN IMMEDIATE")
        independent.rollback()
        native_transaction_after_rollback = independent.in_transaction
        audits = [
            {"action": doc["action"], "outcome": doc["outcome"]}
            for (wire,) in independent.execute("SELECT wire FROM audit_entries ORDER BY sequence")
            for doc in [json.loads(wire)]
        ]
    finally:
        independent.close()
    async with transaction(world.database.store, ctx, write=False) as unit:
        state = await unit.security()
        binding = await state.get("administrative-request", request_key)
        address = await active_address(state)
        chain = await (await unit.audit()).verify()
    return {
        "checked_out": checked_out,
        "native_writer_acquired": True,
        "native_transaction_after_rollback": native_transaction_after_rollback,
        "active": address,
        "request_recorded": binding is not None,
        "verified_chain": chain,
        "audits": audits,
    }


async def test_expired_activation_releases_writer_and_later_activation_commits_once(
    world, monkeypatch
):
    ctx = world.request()
    key = digest({"actor": ctx.principal, "request": ctx.request_id})
    bundle = default_bundle().unpack()
    bundle["rules"].append(permit("*"))
    target = await world.policies.install(world.request(), world.tenant, yaml.safe_dump(bundle))
    before = await inspect_store(world, ctx, key)
    assert before["active"] != target and not before["request_recorded"]
    assert world.service.timeout == 5
    staged = False
    record = world.service.change_record

    async def hold_after_staging(*args, **kwargs):
        nonlocal staged
        await record(*args, **kwargs)
        staged = True
        await anyio.sleep_forever()

    started = perf_counter()
    with monkeypatch.context() as isolate:
        isolate.setattr(world.service, "change_record", hold_after_staging)
        with pytest.raises(OperationTimeout) as refusal:
            await world.policies.activate(ctx, world.tenant, target)
    elapsed = perf_counter() - started
    after = await inspect_store(world, ctx, key)
    # The independent preflight permission decision has its own committed audit.
    # The staged administrative update and its committed-change audit roll back together.
    expected_permit = {"action": "admin.policy.activate", "outcome": "permit"}
    assert staged and after["active"] == before["active"]
    assert after["checked_out"] == 0 and not after["native_transaction_after_rollback"]
    assert not after["request_recorded"]
    assert after["audits"] == [*before["audits"], expected_permit]
    assert after["verified_chain"] == before["verified_chain"] + 1
    assert await world.policies.activate(ctx, world.tenant, target) == target
    positive = await inspect_store(world, ctx, key)
    assert positive["active"] == target and positive["request_recorded"]
    assert positive["checked_out"] == 0 and not positive["native_transaction_after_rollback"]
    assert positive["audits"] == [
        *after["audits"],
        expected_permit,
        {"action": "admin.policy.activate.committed", "outcome": "committed"},
    ]
    assert positive["verified_chain"] == after["verified_chain"] + 2
    folder = Path(os.environ["R40_OUT"])
    (folder / "containment-result.json").write_text(
        json.dumps(
            {
                "exception": type(refusal.value).__name__,
                "elapsed_s": elapsed,
                "all_writes_staged": staged,
                "same_store_and_request": True,
                "before": before,
                "after_expiry": after,
                "positive": positive,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
