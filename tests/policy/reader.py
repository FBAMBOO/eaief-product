"""Persistent synthetic caller for the cross-process revision test."""

import json
import sys

import anyio
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import PolicyDenied
from eaief.kernel.refs import Ref
from eaief.model import PolicyDecision
from eaief.ports import transaction
from eaief.services.policy import Enforcement
from tests.storage.examples import context


async def read():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    data = json.loads(sys.stdin.readline())
    db = (
        create_async_engine(
            data["dsn"], connect_args={"server_settings": {"search_path": data["schema"]}}
        )
        if "schema" in data
        else database_engine(data["dsn"])
    )
    clock = SystemClock()
    store = SQLStore(db, clock)
    engine = BuiltinEngine(clock)
    enforcement = Enforcement(store, clock, lambda: engine)
    ctx = context(data["tenant"], data["principal"])
    target = Ref("other_registered", ctx.tenant, 1, ctx.tenant)
    try:
        for _ in sys.stdin:
            try:
                result = await enforcement.enforce(ctx, "read", target)
            except PolicyDenied as problem:
                async with transaction(store, ctx, False) as unit:
                    result = await (await unit.repository(PolicyDecision)).get(
                        Ref("policy_decision", problem.decision, 1, ctx.tenant)
                    )
            print(json.dumps([result.effect, result.policy_epoch]), flush=True)
    finally:
        await db.dispose()


if __name__ == "__main__":
    anyio.run(read)
