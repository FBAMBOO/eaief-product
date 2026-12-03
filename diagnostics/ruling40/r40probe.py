"""Observe the unmodified subject in the outer pytest process only (CPython 3.13)."""

import asyncio
import json
import linecache
import os
import platform
import sqlite3
import subprocess
import sys
import threading
import traceback
import weakref
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from importlib.metadata import version
from itertools import count
from pathlib import Path
from time import get_clock_info, perf_counter

import aiosqlite
import anyio
import psutil
import pytest
from sqlalchemy import event
from sqlalchemy.pool import Pool

current = ContextVar("r40_change", default=None)
patch = pytest.MonkeyPatch()
connections = weakref.WeakKeyDictionary()
thread_origins = weakref.WeakKeyDictionary()
checkouts = {}
process_origins = {}
guard = threading.Condition()
writing = threading.Lock()
due = {}
labels = {}
last_catalogue_items = set()
first_source_items = set()
item = ""
sequence = count(1)
finished = False


def emit(kind, **fields):
    with writing:
        print(
            json.dumps({"event": kind, "clock_s": perf_counter(), **fields}),
            file=output,
            flush=True,
        )


def in_transaction(conn):
    try:
        return conn.in_transaction
    except (ValueError, sqlite3.ProgrammingError):
        return "closed during observation"


def process_snapshot():
    proc = psutil.Process()
    children = []
    for child in proc.children(recursive=True):
        try:
            children.append(
                {
                    "pid": child.pid,
                    "image": child.name(),
                    "started_by": process_origins.get(child.pid),
                }
            )
        except psutil.NoSuchProcess:
            pass
    return {
        "threads": [
            {"id": t.ident, "name": t.name, "started_by": thread_origins.get(t)}
            for t in threading.enumerate()
        ],
        "children": children,
        "driver_connections": [
            {
                "creator": origin,
                "thread": c._thread.ident,
                "alive": c._thread.is_alive(),
                "open": c._connection is not None,
                "in_transaction": in_transaction(c) if c._connection is not None else None,
            }
            for c, origin in list(connections.items())
            if c._connection is not None or c._thread.is_alive()
        ],
        "checked_out": list(checkouts.values()),
        "process_io": proc.io_counters()._asdict(),
    }


def frame_location(frame, line):
    return f"{frame.f_code.co_filename}:{line}:{frame.f_code.co_qualname}"


def stack_snapshot(call):
    frames = {
        str(tid): [frame_location(f, n) for f, n in traceback.walk_stack(stack)]
        for tid, stack in sys._current_frames().items()
    }
    tasks = []
    for task in asyncio.all_tasks(call["loop"]):
        coro = task.get_coro()
        stack = []
        while coro is not None:
            frame = (
                getattr(coro, "cr_frame", None)
                or getattr(coro, "gi_frame", None)
                or getattr(coro, "ag_frame", None)
            )
            if frame is None:
                break
            stack.append(frame_location(frame, frame.f_lineno))
            coro = (
                getattr(coro, "cr_await", None)
                or getattr(coro, "gi_yieldfrom", None)
                or getattr(coro, "ag_await", None)
            )
        tasks.append({"name": task.get_name(), "stack": stack})
    return {"thread_stacks": frames, "pending_tasks": tasks}


def summary(call):
    now = perf_counter()
    phases = dict(call["times"])
    key = call["phase"]
    phases[key] = phases.get(key, 0) + (now - call["last"])
    return {
        "id": call["id"],
        "nodeid": call["item"],
        "action": call["action"],
        "elapsed_s": now - call["start"],
        "last_phase": key,
        "phase_s": phases,
        "retries": dict(call["retries"]),
        "sqlite": {k: v.copy() for k, v in call["sql"].items()},
        "sqlite_in_flight": [dict(op) for op in call["inflight"].values()],
    }


def capture(label, call, target):
    # Freeze the clock, stacks and pending operations before doing OS inventory or file I/O.
    data = summary(call)
    data.update(stack_snapshot(call))
    data["capture_lag_s"] = perf_counter() - target
    data["resources"] = process_snapshot()
    emit(label, **data)


def capture_safely(label, call, target):
    try:
        capture(label, call, target)
    except Exception as exc:
        emit("probe-error", stage=label, kind_name=type(exc).__name__, detail=str(exc))


def cancellation_event(code, offset, exception):
    call = current.get()
    if call is None or not isinstance(exception, asyncio.CancelledError):
        return
    target = call.get("target")
    if target is not None and not call.get("cancel_observed") and perf_counter() >= target:
        call["cancel_observed"] = True
        capture_safely("deadline-cancellation", call, target)


def watch():
    while True:
        with guard:
            if finished:
                return
            if not due:
                guard.wait()
                continue
            key = min(due, key=lambda k: due[k][0])
            target, call = due[key]
            remaining = target - perf_counter()
            if remaining > 0:
                guard.wait(remaining)
                continue
            del due[key]
        try:
            capture("deadline-clock", call, target)
        except Exception as exc:
            emit(
                "probe-error", stage="deadline-clock", kind_name=type(exc).__name__, detail=str(exc)
            )


def line_event(code, number):
    call = current.get()
    if call is None:
        return
    info = labels[code].get(number)
    if info is None:
        return
    now = perf_counter()
    call["times"][call["phase"]] += now - call["last"]
    call["last"], call["phase"] = now, info
    if info.endswith(" continue"):
        call["retries"][info] += 1


def monitor_lines():
    global tool_id
    from eaief.adapters.storage import SQLStore
    from eaief.adapters.storage.connection import Scope
    from eaief.services.policy import enforcement as policy

    mon = sys.monitoring
    tool_id = next(i for i in (3, 4) if mon.get_tool(i) is None)
    mon.use_tool_id(tool_id, "ruling40-phase-observer")
    mon.register_callback(tool_id, mon.events.LINE, line_event)
    mon.register_callback(tool_id, mon.events.PY_THROW, cancellation_event)
    mon.set_events(tool_id, mon.events.PY_THROW)
    for fn in (
        policy.Enforcement.change,
        policy.Enforcement.enforce,
        policy.Enforcement.record,
        policy.Enforcement._evaluate,
        policy.Enforcement._evaluate_staged,
        policy.Enforcement.change_record,
        policy.authority,
        SQLStore.begin,
        Scope.finish,
    ):
        code = fn.__code__
        labels[code] = {
            n: f"{code.co_qualname}:{n} {linecache.getline(code.co_filename, n).strip()}"
            for _, _, n in code.co_lines()
            if n is not None
        }
        mon.set_local_events(tool_id, code, mon.events.LINE)


def install_observers():
    from eaief.kernel.errors import OperationTimeout
    from eaief.services.policy import enforcement as policy

    change = policy.Enforcement.change
    deadline = policy.operation_deadline
    driver_init = aiosqlite.Connection.__init__
    execute = aiosqlite.Connection._execute
    popen_init = subprocess.Popen.__init__
    start_thread = threading.Thread.start

    @wraps(change)
    async def observed_change(self, ctx, action, *args, **kwargs):
        now = perf_counter()
        call = {
            "id": next(sequence),
            "item": item,
            "action": action,
            "loop": asyncio.get_running_loop(),
            "start": now,
            "last": now,
            "phase": "entry",
            "times": Counter(),
            "retries": Counter(),
            "sql": {},
            "inflight": {},
        }
        token = current.set(call)
        error = None
        try:
            return await change(self, ctx, action, *args, **kwargs)
        except BaseException as exc:
            error = type(exc).__name__
            if isinstance(exc, OperationTimeout):
                capture_safely("delivered-timeout", call, call.get("target", perf_counter()))
            raise
        finally:
            current.reset(token)
            record = summary(call)
            if error is None and record["elapsed_s"] < 0.5:
                record.pop("phase_s")
            emit("change-return", error=error, **record)

    @contextmanager
    def observed_deadline(seconds):
        call = current.get()
        if call is None or "target" in call:
            with deadline(seconds) as scope:
                yield scope
            return
        try:
            with deadline(seconds) as scope:
                target = perf_counter() + scope.deadline - anyio.current_time()
                call["target"] = target
                with guard:
                    due[call["id"]] = (target, call)
                    guard.notify()
                yield scope
        finally:
            with guard:
                due.pop(call["id"], None)
                guard.notify()

    def observed_thread(thread, *args, **kwargs):
        thread_origins[thread] = item
        return start_thread(thread, *args, **kwargs)

    def observed_start(proc, *args, **kwargs):
        popen_init(proc, *args, **kwargs)
        process_origins[proc.pid] = item

    @wraps(driver_init)
    def observed_init(conn, connector, *args, **kwargs):
        call = current.get()
        if call is not None:
            original = connector

            # The connector runs on the driver's own SQLite thread.
            def connector():
                start = perf_counter()
                slot = {"operation": "open", "worker_started": start}
                token = id(slot)
                call["inflight"][token] = slot
                try:
                    return original()
                finally:
                    runtime = perf_counter() - start
                    add_io(call, "open", 0, runtime, 0)
                    call["inflight"].pop(token, None)

        driver_init(conn, connector, *args, **kwargs)
        connections[conn] = item

    @wraps(execute)
    async def observed_execute(conn, fn, *args, **kwargs):
        call = current.get()
        if call is None:
            return await execute(conn, fn, *args, **kwargs)
        name = getattr(fn, "__name__", type(fn).__name__)
        if name in ("execute", "executemany") and args and isinstance(args[0], str):
            words = args[0].lstrip().split(None, 2)
            if words:
                name = words[0].upper()
                if name in ("BEGIN", "PRAGMA") and len(words) > 1:
                    name += " " + words[1].upper()
        slot = {"operation": name, "queued": perf_counter()}
        token = id(slot)
        call["inflight"][token] = slot

        def timed(*args, **kwargs):
            slot["worker_started"] = perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                slot["worker_finished"] = perf_counter()

        try:
            return await execute(conn, timed, *args, **kwargs)
        finally:
            end = perf_counter()
            start = slot.get("worker_started", end)
            finish = slot.get("worker_finished", end)
            add_io(call, name, start - slot["queued"], finish - start, end - finish)
            call["inflight"].pop(token, None)

    patch.setattr(policy.Enforcement, "change", observed_change)
    patch.setattr(policy, "operation_deadline", observed_deadline)
    patch.setattr(aiosqlite.Connection, "__init__", observed_init)
    patch.setattr(aiosqlite.Connection, "_execute", observed_execute)
    patch.setattr(subprocess.Popen, "__init__", observed_start)
    patch.setattr(threading.Thread, "start", observed_thread)
    event.listen(Pool, "checkout", checkout)
    event.listen(Pool, "checkin", checkin)


def add_io(call, name, queue, worker, resume):
    stats = call["sql"].setdefault(
        name, {"count": 0, "queue_s": 0, "worker_s": 0, "resume_s": 0, "max_worker_s": 0}
    )
    stats["count"] += 1
    stats["queue_s"] += queue
    stats["worker_s"] += worker
    stats["resume_s"] += resume
    stats["max_worker_s"] = max(stats["max_worker_s"], worker)


def checkout(_conn, record, _proxy):
    checkouts[id(record)] = item


def checkin(_conn, record):
    checkouts.pop(id(record), None)


def pytest_sessionstart(session):
    global output, sampler
    folder = Path(os.environ["R40_OUT"])
    folder.mkdir(parents=True, exist_ok=True)
    output = (folder / "events.jsonl").open("w", encoding="utf-8")
    emit(
        "environment",
        python=sys.version,
        platform=platform.platform(),
        sqlite=sqlite3.sqlite_version,
        packages={p: version(p) for p in ("pytest", "aiosqlite", "sqlalchemy", "anyio", "psutil")},
        clock=str(get_clock_info("perf_counter")),
        subject=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    )
    # Explicit -p plugins import before pytest-cov starts. Import the subject only
    # from this hook, which runs after the initial conftests and coverage startup.
    from coverage import Coverage

    measuring = Coverage.current() is not None
    emit("coverage-at-observer-install", active=measuring)
    if not session.config.getoption("no_cov") and not measuring:
        raise pytest.UsageError("The default suite has no active coverage collector")
    monitor_lines()
    install_observers()
    sampler = threading.Thread(target=watch, name="ruling40-deadline-observer", daemon=True)
    sampler.start()


def pytest_collection_finish(session):
    selected = [test.nodeid for test in session.items]
    emit("selected", nodeids=selected)
    modules = {}
    for node in selected:
        modules.setdefault(node.split("::", 1)[0], []).append(node)
    for name, nodes in modules.items():
        if "catalog" in name:
            last_catalogue_items.add(nodes[-1])
        if name.endswith(("test_source_hardlinks.py", "test_source_registry.py")):
            first_source_items.add(nodes[0])


def pytest_runtest_logstart(nodeid, location):
    global item
    item = nodeid
    if nodeid in first_source_items or "test_link_added_then_removed_withdraws" in nodeid:
        emit("before-source", nodeid=nodeid, resources=process_snapshot())


def pytest_runtest_logfinish(nodeid, location):
    if nodeid in last_catalogue_items:
        emit("after-catalogue", nodeid=nodeid, resources=process_snapshot())


def pytest_sessionfinish(session, exitstatus):
    global finished
    with guard:
        finished = True
        guard.notify()
    sampler.join()
    patch.undo()
    event.remove(Pool, "checkout", checkout)
    event.remove(Pool, "checkin", checkin)
    for code in labels:
        sys.monitoring.set_local_events(tool_id, code, 0)
    sys.monitoring.register_callback(tool_id, sys.monitoring.events.LINE, None)
    sys.monitoring.set_events(tool_id, 0)
    sys.monitoring.register_callback(tool_id, sys.monitoring.events.PY_THROW, None)
    sys.monitoring.free_tool_id(tool_id)
    emit("session-end", exitstatus=int(exitstatus), resources=process_snapshot())
    output.close()
