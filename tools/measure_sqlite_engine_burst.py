"""Measure SQLite worker losses when many engines open at once, from the project root.

Use python -m tools.measure_sqlite_engine_burst {off,threads,ci} ENGINES BURSTS [--observe]
[--times FILE] [--limit SECONDS].

Each burst creates ENGINES engines on one file database through the product's
``database_engine``, opens one connection on each at the same time, runs SELECT 1 and
disposes every engine. The project network audit hook stays installed, as in the test
suite. ``threads`` starts coverage first and follows threads only. ``ci`` starts it with
the repository's own configuration, which CI uses and which follows threads and greenlets.
The report records the setting and the concurrency that coverage applied.

A loss is a worker that died before entering its target. The tool counts losses from
the caller's side (``StorageWorkerUnavailable``) and from the interpreter's side (the
unraisable bootstrap error) separately. With ``--observe`` it also records, at each
loss, every thread that was between the start of its bootstrap and the entry into its
target, and the last trace installation audited by another thread. Observation adds
Python frames to thread bootstrap and one audit hook, so it can shift the rate.

The bursts run in a child process. If a burst does not finish within ``--limit`` seconds
(60 by default), the run ends as ``stalled``, which is neither a delivery nor a loss. The
report then holds the number of the burst, the counts up to it and the stack of every
thread, without the open times. The exit status is 1 after a stall and 0 otherwise.

This tool is outside test collection and CI, like ``tools.measure_sqlite_bootstrap``.
"""

import argparse
import asyncio
import contextvars
import faulthandler
import json
import os
import queue
import signal
import subprocess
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
    override = {"concurrency": ["thread"]} if options.coverage == "threads" else {}
    cov = coverage.Coverage(data_file=None, config_file="pyproject.toml", **override)
    traced = options.coverage != "off"
    if traced:
        cov.start()
    hook = threading.gettrace()
    if bool(hook) != traced:
        raise RuntimeError("Unexpected thread trace configuration")
    outcomes = Counter()
    times = []
    report = dict(
        python=sys.version.split()[0],
        coverage=coverage.__version__,
        setting=options.coverage,
        concurrency=cov.get_option("run:concurrency") if traced else None,
        hook=getattr(hook, "__qualname__", None),
        engines=options.engines,
        observe=options.observe,
    )

    def progress(done):
        report.update(
            bursts=done,
            outcomes=outcomes,
            bootstrap_errors=errors[BOOTSTRAP_ERROR],
            other_unraisable=sum(n for e, n in errors.items() if e != BOOTSTRAP_ERROR),
        )
        print(json.dumps(report), flush=True)

    progress(0)
    begin = time.perf_counter()
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as scratch:
        path = Path(scratch) / "burst.sqlite"
        for index in range(options.bursts):
            current[0] = index
            outcomes += await burst(path, options.engines, times)
            progress(index + 1)
    elapsed = time.perf_counter() - begin
    if hook:
        cov.stop()
    report.update(
        stalled=None,
        seconds=round(elapsed, 2),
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
    print(json.dumps(report), flush=True)


def supervise(options):
    """Run the bursts in a child process and end it when a burst exceeds the limit."""
    lines = queue.SimpleQueue()

    def read(stream):
        for line in stream:
            lines.put(line)
        lines.put(None)

    with tempfile.TemporaryFile("w+", encoding="utf-8") as stacks:
        command = [sys.executable, "-m", "tools.measure_sqlite_engine_burst", *sys.argv[1:]]
        child = subprocess.Popen(
            [*command, "--child", str(stacks.fileno())],
            stdout=subprocess.PIPE,
            encoding="utf-8",
            pass_fds=(stacks.fileno(),),
        )
        threading.Thread(target=read, args=(child.stdout,), daemon=True).start()
        report = {}
        try:
            while (line := lines.get(timeout=options.limit)) is not None:
                report = json.loads(line)
            status = child.wait()
        except queue.Empty:
            status = 1
            if report:  # The child registers the signal before its first line.
                child.send_signal(signal.SIGUSR1)
                time.sleep(2)  # The interpreter writes the stacks without the GIL.
            child.kill()
            child.wait()
            stacks.seek(0)
            report["stalled"] = dict(
                burst=report.get("bursts"), limit_seconds=options.limit, stacks=stacks.read()
            )
        finally:
            child.kill()
    print(json.dumps(report))
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("coverage", choices=["off", "threads", "ci"])
    parser.add_argument("engines", type=int)
    parser.add_argument("bursts", type=int)
    parser.add_argument("--observe", action="store_true")
    parser.add_argument("--times")
    parser.add_argument("--limit", type=float, default=60.0)
    parser.add_argument("--child", type=int, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.engines < 1 or options.bursts < 1 or options.limit <= 0:
        parser.error("engines, bursts and the limit must be positive")
    if options.child is None:
        sys.exit(supervise(options))
    faulthandler.register(signal.SIGUSR1, file=options.child, all_threads=True)
    asyncio.run(measure(options))
