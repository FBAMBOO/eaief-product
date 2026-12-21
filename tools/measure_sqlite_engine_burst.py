"""Measure SQLite worker losses when many engines open at once, from the project root.

Use python -m tools.measure_sqlite_engine_burst {on,off} ENGINES BURSTS [--observe] [--times FILE].

Each burst creates ENGINES engines on one file database through the product's
``database_engine``, opens one connection on each at the same time, runs SELECT 1 and
disposes every engine. The project network audit hook stays installed, as in the test
suite; ``on`` starts coverage with the repository's configuration first.

A loss is a worker that died before entering its target. The tool counts losses from
the caller's side (``StorageWorkerUnavailable``) and from the interpreter's side (the
unraisable bootstrap error) separately. With ``--observe`` it also records, at each
loss, every thread that was between the start of its bootstrap and the entry into its
target, and the last trace installation audited by another thread. Observation adds
Python frames to thread bootstrap and one audit hook, so it can shift the rate.

This tool is outside test collection and CI, like ``tools.measure_sqlite_bootstrap``.
"""

import argparse
import asyncio
import contextvars
import json
import os
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from statistics import median, quantiles

import coverage
from sqlalchemy import URL

from eaief.adapters.storage.connection import database_engine
from eaief.kernel.errors import StorageWorkerUnavailable
from tests.network_guard import NetworkGuard

ENGINE = contextvars.ContextVar("engine", default=None)
BOOTSTRAP_ERROR = "Cannot install a trace function while another trace function is being installed"


def kind(thread, started):
    name = thread.name
    if name.endswith("(_connection_worker_thread)"):
        engine = started.get(thread)
        return f"sqlite-worker engine={engine}"
    if name.startswith("asyncio_"):
        return "executor"
    return f"other:{name}"


class Observer:
    """Record bootstrap membership and trace installations without changing outcomes."""

    def __init__(self, burst_id):
        self.burst_id = burst_id
        self.lock = threading.Lock()
        self.started = {}
        self.booting = {}
        self.installs = []
        self.losses = []

    def install(self):
        observer = self
        start = threading.Thread.start
        inner = threading.Thread._bootstrap_inner

        def observed_start(thread):
            engine = ENGINE.get()
            with observer.lock:
                observer.started[thread] = None if engine is None else (observer.burst_id(), engine)
            return start(thread)

        def observed_inner(thread):
            run = thread.run
            own = vars(thread).get("run")
            entered = False

            def entry(*args, **kwargs):
                nonlocal entered
                entered = True
                with observer.lock:
                    observer.booting.pop(thread, None)
                # Put back what the instance held, so the adapter's own override can remove itself.
                if own is None:
                    del vars(thread)["run"]
                else:
                    vars(thread)["run"] = own
                return run(*args, **kwargs)

            with observer.lock:
                observer.booting[thread] = time.perf_counter_ns()
            thread.run = entry
            try:
                inner(thread)
            except BaseException as error:
                if not entered:
                    observer.lost(thread, error)
                raise
            finally:
                with observer.lock:
                    observer.booting.pop(thread, None)

        threading.Thread.start = observed_start
        threading.Thread._bootstrap_inner = observed_inner
        sys.addaudithook(self.audit)

    def audit(self, event, args):
        if event == "sys.settrace":
            self.installs.append((threading.current_thread(), time.perf_counter_ns()))
            if len(self.installs) > 4096:
                del self.installs[:2048]

    def lost(self, thread, error):
        now = time.perf_counter_ns()
        with self.lock:
            others = [
                dict(thread=kind(other, self.started), since_us=(now - at) // 1000)
                for other, at in self.booting.items()
                if other is not thread
            ]
            holder = next(
                (
                    dict(thread=kind(other, self.started), before_us=(now - at) // 1000)
                    for other, at in reversed(self.installs)
                    if other is not thread
                ),
                None,
            )
            self.losses.append(
                dict(
                    lost=kind(thread, self.started),
                    error=str(error),
                    in_bootstrap=others,
                    last_install_by_other=holder,
                )
            )


async def burst(path, engines, times):
    made = [
        database_engine(URL.create("sqlite", database=str(path)), timeout_ms=35000)
        for _ in range(engines)
    ]

    async def open_one(index):
        ENGINE.set(index)
        began = time.perf_counter()
        try:
            async with made[index].connect() as db:
                assert (await db.exec_driver_sql("SELECT 1")).scalar_one() == 1
            return "delivered", time.perf_counter() - began
        except StorageWorkerUnavailable:
            return "unavailable", None
        except Exception as error:  # Every other outcome is counted by type.
            return type(error).__name__, None

    try:
        results = await asyncio.gather(*(open_one(index) for index in range(engines)))
    finally:
        for engine in made:
            await engine.dispose()
    times.extend(seconds for _, seconds in results if seconds is not None)
    return Counter(outcome for outcome, _ in results)


async def measure(options):
    errors = Counter()
    unraisable = []

    def capture(details):
        unraisable.append(str(details.exc_value))
        errors[str(details.exc_value)] += 1

    sys.unraisablehook = capture
    threading.excepthook = capture
    sys.addaudithook(NetworkGuard().audit)
    current = [0]
    observer = Observer(lambda: current[0]) if options.observe else None
    if observer:
        observer.install()
    cov = coverage.Coverage(data_file=None, config_file="pyproject.toml")
    if options.coverage == "on":
        cov.start()
    hook = threading.gettrace()
    if bool(hook) != (options.coverage == "on"):
        raise RuntimeError("Unexpected thread trace configuration")
    outcomes = Counter()
    times = []
    begin = time.perf_counter()
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as scratch:
        path = Path(scratch) / "burst.sqlite"
        for index in range(options.bursts):
            current[0] = index
            outcomes += await burst(path, options.engines, times)
    elapsed = time.perf_counter() - begin
    if hook:
        cov.stop()
    report = dict(
        python=sys.version.split()[0],
        coverage=coverage.__version__,
        hook=getattr(hook, "__qualname__", None),
        engines=options.engines,
        bursts=options.bursts,
        observe=options.observe,
        seconds=round(elapsed, 2),
        outcomes=outcomes,
        bootstrap_errors=errors[BOOTSTRAP_ERROR],
        other_unraisable=sum(n for e, n in errors.items() if e != BOOTSTRAP_ERROR),
        open_seconds=dict(
            median=median(times),
            p99=quantiles(times, n=100)[98] if len(times) > 1 else times[0],
        )
        if times
        else None,
    )
    if observer:
        report["losses"] = observer.losses
    if options.times:
        Path(options.times).write_text(json.dumps(times), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("coverage", choices=["on", "off"])
    parser.add_argument("engines", type=int)
    parser.add_argument("bursts", type=int)
    parser.add_argument("--observe", action="store_true")
    parser.add_argument("--times")
    options = parser.parse_args()
    if options.engines < 1 or options.bursts < 1:
        parser.error("engines and bursts must be positive")
    asyncio.run(measure(options))
