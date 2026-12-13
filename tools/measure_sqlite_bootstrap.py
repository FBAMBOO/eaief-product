"""Measure aiosqlite bootstrap in one disposable process per cell, from the project root.

Use python -m tools.measure_sqlite_bootstrap {on,off} {normal,paired,stress} STARTS.
The optional paired schedule holds the first trace audit event through a second
worker's installation. No exception is injected. Only stress changes scheduling.
"""

import argparse
import asyncio
import gc
import json
import sys
import threading
from collections import Counter
from functools import partial

import aiosqlite
import coverage
import greenlet

from tests.network_guard import NetworkGuard

BURST = 8


class Probe:
    """Observe pre-target exits independently of the connection future."""

    def __init__(self, schedule):
        self.schedule = schedule
        self.loop = asyncio.get_running_loop()
        self.first = self.second = None
        self.inside = asyncio.Event()
        self.release = threading.Event()
        self.waiters = {}
        self.entered = set()
        self.contexts = []
        self.errors = Counter()
        self.counts = Counter()

    def audit(self, event, args):
        if event == "sys.settrace" and threading.current_thread() is self.first:
            self.first = None
            self.loop.call_soon_threadsafe(self.inside.set)
            if not self.release.wait(5):
                raise AssertionError("Paired start timed out")

    def error(self, details):
        frames = []
        tb = details.exc_traceback
        while tb:
            frames.append(tb.tb_frame.f_code.co_name)
            tb = tb.tb_next
        self.errors[f"{details.exc_value} in {'/'.join(frames)}"] += 1
        # An unraisable from inside the C tracer need not kill the worker.
        # Cancel only a stranded wait after an exception escaping run or bootstrap.
        thread = getattr(details, "thread", None)
        if thread is None and frames[:2] == ["_bootstrap", "_bootstrap_inner"]:
            thread = getattr(details.object, "__self__", None)
        if thread in self.waiters:
            self.loop.call_soon_threadsafe(self.waiters[thread].cancel)
            if thread is self.second:
                self.release.set()

    def run(self, thread, target):
        self.entered.add(thread)
        # Retain each greenlet until collection stops so weak-key removal in the
        # tracer cannot interfere with a later burst.
        self.contexts.append(greenlet.getcurrent())
        if thread is self.second:
            self.release.set()
        target()

    async def connect(self, driver):
        async with driver:
            pass

    def launch(self, driver):
        thread = driver._thread
        thread.run = partial(self.run, thread, thread.run)
        self.waiters[thread] = self.loop.create_task(self.connect(driver))

    async def burst(self):
        drivers = [aiosqlite.connect(":memory:") for _ in range(BURST)]
        if self.schedule == "paired":
            self.inside.clear()
            self.release.clear()
            self.first, self.second = (d._thread for d in drivers[:2])
            self.launch(drivers.pop(0))
            if threading.gettrace():
                await asyncio.wait_for(self.inside.wait(), 5)
                self.counts["held"] += 1
            self.launch(drivers.pop(0))
            await asyncio.wait_for(asyncio.wait(self.waiters.values()), 5)
            self.counts["pairs"] += 1
        for driver in drivers:
            self.launch(driver)
        await asyncio.wait_for(asyncio.wait(self.waiters.values()), 5)
        for thread, task in self.waiters.items():
            thread.join(3)
            if thread.is_alive():
                raise RuntimeError("Worker failed to exit")
            if task.cancelled():
                self.counts["rescued"] += 1
            else:
                task.result()
                self.counts["completed"] += 1
            del thread.run
        self.counts["starts"] += len(self.waiters)
        self.counts["pre_target"] += len(self.waiters) - len(self.entered)
        self.waiters.clear()
        self.entered.clear()


async def measure(args):
    probe = Probe(args.schedule)
    sys.unraisablehook = threading.excepthook = probe.error
    sys.addaudithook(NetworkGuard().audit)
    if args.schedule == "paired":
        sys.addaudithook(probe.audit)
    if args.schedule == "stress":
        # Keep greenlets alive and defer cyclic collection during the accelerated
        # schedule. Weak-key cleanup can otherwise stall this separate experiment.
        gc.disable()
        sys.setswitchinterval(1e-6)
    cov = coverage.Coverage(data_file=None, config_file="pyproject.toml")
    if args.coverage == "on":
        cov.start()
    hook = threading.gettrace()
    if bool(hook) != (args.coverage == "on"):
        raise RuntimeError("Unexpected thread trace configuration")
    for _ in range(args.starts // BURST):
        await probe.burst()
    if hook:
        cov.stop()
    print(
        json.dumps(
            dict(
                python=sys.version.split()[0],
                coverage=coverage.__version__,
                driver=aiosqlite.__version__,
                hook=getattr(hook, "__qualname__", None),
                interval=sys.getswitchinterval(),
                schedule=args.schedule,
                counts=probe.counts,
                errors=probe.errors,
            )
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("coverage", choices=["on", "off"])
    parser.add_argument("schedule", choices=["normal", "paired", "stress"])
    parser.add_argument("starts", type=int)
    options = parser.parse_args()
    if options.starts < 1 or options.starts % BURST:
        parser.error(f"starts must be a positive multiple of {BURST}")
    asyncio.run(measure(options))
