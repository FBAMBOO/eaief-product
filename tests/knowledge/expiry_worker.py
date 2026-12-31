"""One preservation worker in its own process and engine; an optional kill inside a page."""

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
from eaief.services.knowledge import Holds
from eaief.services.knowledge.preservation import ExpirySettings, HoldExpiry
from eaief.services.policy import Enforcement


async def main():
    data = json.loads(sys.stdin.buffer.readline())
    maintenance = RequestContext(**data["maintenance"])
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
        holds = Holds(policy, maintenance=maintenance.principal)
        if data["point"] == "inside-page":
            end, calls = holds._end, []

            async def stop(writer, hold, reason, expiry):
                calls.append(await end(writer, hold, reason, expiry))
                if len(calls) == 2:
                    print("killed", flush=True)
                    os.kill(os.getpid(), signal.SIGKILL)
                return calls[-1]

            holds._end = stop
        worker = HoldExpiry(holds, (maintenance,), ExpirySettings.model_validate(data["settings"]))
        print("ready", flush=True)
        if sys.stdin.buffer.readline() != b"go\n":
            raise ValueError("No start signal.")
        result = await worker.tick()
        print(json.dumps({"ended": result.ended, "failed": result.failed}), flush=True)
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
