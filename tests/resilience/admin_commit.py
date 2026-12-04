"""Deterministically expire a synthetic call at a selected real database boundary."""

import asyncio
import json
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from eaief.adapters.storage.schema import audit_entries, security_state
from eaief.adapters.storage.security import SQLSecurity
from eaief.kernel.canonical import digest
from eaief.ports import transaction


@contextmanager
def expiry_at(monkeypatch, namespace, point, seconds):
    """Advance only the test clock when the transaction with this receipt reaches its gate."""
    loop = asyncio.get_running_loop()
    real_time = loop.time
    put = SQLSecurity.put
    commit = AsyncConnection.commit
    target = None
    advance = 0.0
    observed = []

    async def put_receipt(state, kind, key, value):
        nonlocal target, advance
        await put(state, kind, key, value)
        if kind == namespace:
            target = state.scope.db
            if point == "before-commit":
                observed.append("operation")
                advance = seconds + 1
                # Let the real AnyIO deadline interrupt the still-open transaction.
                await asyncio.Future()

    async def commit_receipt(db):
        nonlocal advance
        if db is not target:
            return await commit(db)
        driver = db.sync_connection.connection.driver_connection

        def native_open():
            return (
                driver.in_transaction
                if hasattr(driver, "in_transaction")
                else driver.is_in_transaction()
            )

        if point == "before-native":
            observed.append(native_open())
            advance = seconds + 1
        await commit(db)
        if point == "after-native":
            observed.append(native_open())
            advance = seconds + 1

    with monkeypatch.context() as patch:
        patch.setattr(loop, "time", lambda: real_time() + advance)
        patch.setattr(SQLSecurity, "put", put_receipt)
        patch.setattr(AsyncConnection, "commit", commit_receipt)
        yield observed


async def store_observation(world, ctx, action):
    """Read business state and matching committed audit independently of service delivery."""
    async with transaction(world.database.store, ctx, write=False) as unit:
        state = await unit.security()
        request = digest({"actor": ctx.principal, "request": ctx.request_id})
        receipt = await state.get("administrative-request", request)
        recovery = await state.get("offline-recovery", ctx.request_id)
        tenant = await state.get("tenant", "self")
        active = await state.get("policy", "active")
        db = unit.scope.db
        entries = await db.scalars(
            select(audit_entries.c.wire).where(audit_entries.c.tenant == ctx.tenant)
        )
        rows = (
            await db.execute(
                select(security_state.c.key, security_state.c.document).where(
                    security_state.c.tenant == ctx.tenant, security_state.c.namespace == "key"
                )
            )
        ).all()
        return {
            "epoch": active.unpack()["epoch"] if active else None,
            "receipt": receipt.unpack()["result"] if receipt else None,
            "bootstrap": tenant.unpack()["initial_key"] if tenant else None,
            "recovery": recovery.unpack()["key"] if recovery else None,
            "keys": {
                ident: {k: doc.get(k) for k in ("enabled", "revoked")}
                for ident, blob in rows
                for doc in [json.loads(blob)]
            },
            "committed": sum(json.loads(w)["action"] == action for w in entries),
            "chain": await (await unit.audit()).verify(),
        }


def observations(request, raw, delivered):
    """Keep store readbacks and caller observations distinct in the test report."""
    request.node.user_properties.extend(
        [("raw_store", json.dumps(raw)), ("delivered", json.dumps(delivered))]
    )
