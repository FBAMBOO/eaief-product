"""Dispose a store whose worker never answers, then leave. The interpreter has to exit."""

import asyncio
import json
import tempfile
import threading
from pathlib import Path
from time import monotonic

import anyio
from sqlalchemy.engine import URL

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import StorageError

BOUND = 0.3


async def scene(folder):
    loop, never = asyncio.get_running_loop(), threading.Event()
    engine = database_engine(URL.create("sqlite", database=str(Path(folder) / "held.sqlite")))
    store = SQLStore(engine, SystemClock(), dispose_seconds=BOUND)
    connection = await engine.connect()
    driver = (await connection.get_raw_connection()).driver_connection
    with anyio.CancelScope() as caller:

        def held():
            loop.call_soon_threadsafe(caller.cancel)
            never.wait()

        await driver.create_function("held", 0, held)
        await connection.exec_driver_sql("SELECT held()")
    await connection.close()
    started, problem = monotonic(), None
    try:
        await store.dispose()
    except StorageError as error:
        problem = error.problem_details()
    return {
        "problem": problem,
        "bound": BOUND,
        "elapsed": monotonic() - started,
        "pooled": engine.pool.checkedin(),
        "worker_alive": driver._thread.is_alive(),
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(asyncio.run(scene(folder))))
