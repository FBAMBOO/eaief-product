"""Cancel one running SQLite statement, close its connection and end the event loop at once.

Run as a process, because the original failure is a loop that never ends. The arguments are the
engine, the moment the statement may end, whether the engine is disposed, and the repetitions.
"""

import asyncio
import json
import sqlite3
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path

import anyio
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from eaief.adapters.storage import sqlite
from eaief.adapters.storage.connection import database_engine, dispose_engine


def create(kind, path):
    url = URL.create("sqlite+aiosqlite", database=str(path))
    return (
        database_engine(url) if kind == "store" else create_async_engine(url, module=sqlite.dbapi())
    )


async def cancelled_statement(engine, gate, workers, *, release, dispose):
    loop = asyncio.get_running_loop()
    connection = await engine.connect()
    driver = (await connection.get_raw_connection()).driver_connection
    workers.append(driver._thread)
    with anyio.CancelScope() as caller:

        def held():
            loop.call_soon_threadsafe(caller.cancel)
            gate.wait()
            return 2

        await driver.create_function("held", 0, held)
        await connection.exec_driver_sql("INSERT INTO counter VALUES (held())")
    assert caller.cancelled_caught and connection.invalidated
    if release == "before-close":
        gate.set()
    await connection.close()
    if dispose and release == "before-close":
        # The statement can end, so nothing of the close may be left. Raw: the tasks by name.
        await dispose_engine(engine, 30)
        left = [t.get_coro().__qualname__ for t in asyncio.all_tasks() - {asyncio.current_task()}]
        assert not left, left
    elif dispose:
        await engine.dispose()


def main(kind, release, dispose, repetitions):
    ended, workers = 0, []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "counter.sqlite"
        with closing(sqlite3.connect(path)) as setup, setup:
            setup.execute("CREATE TABLE counter (n)")
            setup.execute("INSERT INTO counter VALUES (1)")
        for _ in range(int(repetitions)):
            gate = threading.Event()
            # Asyncio's debug mode would report every loop step over 0.1 s, which measures the host.
            asyncio.run(
                cancelled_statement(
                    create(kind, path), gate, workers, release=release, dispose=dispose == "yes"
                ),
                debug=False,
            )
            ended += 1
            gate.set()
            workers[-1].join(5)
        with closing(sqlite3.connect(path)) as check:
            rows = [n for (n,) in check.execute("SELECT n FROM counter")]
    left = sum(worker.is_alive() for worker in workers)
    print(json.dumps({"ended": ended, "workers_left": left, "rows": rows}))


if __name__ == "__main__":
    main(*sys.argv[1:])
