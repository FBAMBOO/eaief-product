"""One propagation pass in its own process and engine; an optional kill at a named point (229.35).

`move` kills after the given number of knowledge transitions were written, inside the
transaction that holds the last of them. `target` kills after the given number of targets were
committed, between two transactions.
"""

import asyncio
import json
import os
import signal
import sys
from datetime import datetime

from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.policy.builtin import BuiltinEngine
from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import ControllableClock
from eaief.kernel.context import RequestContext
from eaief.services.knowledge import KnowledgeRules, Propagation
from eaief.services.knowledge import propagation as module
from eaief.services.policy import Enforcement


def kill():
    print("killed", flush=True)
    os.kill(os.getpid(), signal.SIGKILL)


def arm(point, after):
    calls = []
    if point == "move":
        original = module.move

        async def move(*args, **kw):
            result = await original(*args, **kw)
            calls.append(None)
            if len(calls) == after:
                kill()
            return result

        module.move = move
    elif point == "target":
        original_target = Propagation._target

        async def target(self, *args, **kw):
            result = await original_target(self, *args, **kw)
            calls.append(result)
            if len(calls) == after:
                kill()
            return result

        Propagation._target = target
    elif point is not None:
        raise ValueError("Unknown kill point.")


async def main():
    data = json.loads(sys.stdin.buffer.readline())
    ctx = RequestContext(**data["context"])
    clock = ControllableClock(datetime.fromisoformat(data["now"]))
    db = (
        create_async_engine(
            data["url"],
            hide_parameters=True,
            connect_args={"server_settings": {"search_path": data["schema"]}},
        )
        if data["schema"]
        else database_engine(data["url"])
    )
    try:
        policy = Enforcement(SQLStore(db, clock), clock, lambda: BuiltinEngine(clock))
        rules = KnowledgeRules.model_validate_json(json.dumps(data["rules"]))
        worker = Propagation(policy, rules, (ctx,))
        arm(data["point"], data["after"])
        print("ready", flush=True)
        if sys.stdin.buffer.readline() != b"go\n":
            raise ValueError("No start signal.")
        result = await worker.tick()
        print(json.dumps({"quarantined": result.quarantined, "failed": result.failed}), flush=True)
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
