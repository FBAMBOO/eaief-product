"""Measure the time a caller waits for a SQLite connection, from the project root.

Use python -m tools.measure_sqlite_open_cost {sequential,burst8,engines50} [--groups N].

Each sample measures one caller from requesting a connection to receiving it. Every
group starts from a fresh pool on an existing database file, so each caller opens a
physical connection. ``sequential`` opens one connection per group on one engine.
``burst8`` opens eight connections at once on one engine. ``engines50`` opens one
connection on each of fifty engines at once. In a burst, every connection stays open
until the last caller has received one. Pool disposal and ten warm-up groups are
excluded. The 99th percentile uses nearest rank.

This tool is outside test collection and CI, like ``tools.measure_sqlite_bootstrap``.
"""

import argparse
import asyncio
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from statistics import median

from sqlalchemy import URL

from eaief.adapters.storage.connection import database_engine

WARM_UP = 10
SHAPES = {"sequential": (1, 1), "burst8": (1, 8), "engines50": (50, 1)}


async def group(engines, per_engine, samples):
    ready = asyncio.Event()
    waiting = [len(engines) * per_engine]

    async def open_one(engine):
        began = time.perf_counter()
        async with engine.connect() as db:
            samples.append(time.perf_counter() - began)
            waiting[0] -= 1
            if waiting[0] == 0:
                ready.set()
            await ready.wait()
            await db.exec_driver_sql("SELECT 1")

    await asyncio.gather(*(open_one(e) for e in engines for _ in range(per_engine)))
    for engine in engines:
        await engine.dispose()


async def measure(options):
    count, per_engine = SHAPES[options.schedule]
    samples = []
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as scratch:
        url = URL.create("sqlite", database=str(Path(scratch) / "cost.sqlite"))
        engines = [database_engine(url) for _ in range(count)]
        async with engines[0].connect() as db:
            await db.exec_driver_sql("SELECT 1")
        await engines[0].dispose()
        for index in range(WARM_UP + options.groups):
            measured = [] if index < WARM_UP else samples
            await group(engines, per_engine, measured)
    ordered = sorted(samples)
    print(
        json.dumps(
            dict(
                python=sys.version.split()[0],
                schedule=options.schedule,
                groups=options.groups,
                samples=len(samples),
                median_ms=round(median(ordered) * 1000, 3),
                p99_ms=round(ordered[math.ceil(0.99 * len(ordered)) - 1] * 1000, 3),
            )
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schedule", choices=sorted(SHAPES))
    parser.add_argument("--groups", type=int, default=1000)
    asyncio.run(measure(parser.parse_args()))
