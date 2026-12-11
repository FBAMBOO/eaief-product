"""Supplement pytest's native thread dump and hard exit with suspended asyncio frames."""

import asyncio
import faulthandler
import gc
import os
import sys
from threading import Timer
from time import monotonic
from types import CoroutineType

import pytest

_deadline = pytest.StashKey()


def _read_field(read, *args, default="unavailable"):
    # A private field can disappear or change during a snapshot. Its exception may contain data.
    try:
        return read(*args)
    except Exception:
        return default


def _waiter_field(task):
    waiter = task._fut_waiter
    if waiter is None:
        return "none"
    name = _read_field(lambda: f"{type(waiter).__module__}.{type(waiter).__qualname__}")
    states = {"PENDING": "pending", "FINISHED": "done", "CANCELLED": "cancelled"}
    state = _read_field(lambda: states.get(waiter._state, "unavailable"))
    return f"{name} state={state} id={id(waiter):#x}"


def _dump_loop(loop, stream):
    running = _read_field(lambda: loop._thread_id is not None)
    if running is False:
        return
    # A snapshot from the timer thread must never schedule work or inspect callback arguments.
    # Copy the timer heap once because the owner can resume while it is being sampled.
    timers = _read_field(
        lambda: [t for t in tuple(loop._scheduled) if not t._cancelled], default=None
    )
    scheduled = "unavailable" if timers is None else len(timers)
    nearest = "unavailable"
    if timers is not None:
        nearest = _read_field(
            lambda: (
                f"{max(0.0, min(t._when for t in timers) - monotonic()):.6f}" if timers else "none"
            )
        )
    ready = _read_field(lambda: len(loop._ready))
    label = "Running asyncio loop" if running is True else "Asyncio loop (running unavailable)"
    print(
        f"{label}: {type(loop).__name__} ready={ready} scheduled={scheduled} nearest_timer_seconds={nearest}",
        file=stream,
    )


def _connect_waiters(objects, connection_type):
    # __await__ hides the driver's coroutine behind an iterator in greenlet_spawn.
    # Inspect the suspended _connect frame without touching the queue or its arguments.
    code = _read_field(lambda: connection_type._connect.__code__, default=None)
    waiters = {}
    for obj in objects:
        if type(obj) is CoroutineType and obj.cr_code is code:
            fields = _read_field(lambda coroutine: coroutine.cr_frame.f_locals, obj, default={})
            proxy, future = fields.get("self"), fields.get("future")
            if proxy is not None and future is not None:
                waiters[id(proxy)] = f"{id(future):#x}"
    return waiters


def _dump_connection(connection, waiters, stream):
    opened = _read_field(lambda: connection._connection is not None)
    queued = _read_field(lambda: connection._tx.qsize())
    alive = _read_field(lambda: connection._thread.is_alive())
    started = _read_field(lambda: connection._thread.ident is not None)
    print(
        f"aiosqlite connection: work_queue={queued} thread_alive={alive} "
        f"native_assigned={opened} thread_started={started} proxy={id(connection):#x} "
        f"connect_future={waiters.get(id(connection), 'none')}",
        file=stream,
    )


def dump_tasks(nodeid, stream):
    print(f"Stalled pytest item: {nodeid}", file=stream, flush=True)
    connection_type = _read_field(lambda: sys.modules["aiosqlite.core"].Connection, default=None)
    objects = gc.get_objects()
    waiters = _connect_waiters(objects, connection_type)
    for obj in objects:
        if issubclass(type(obj), asyncio.BaseEventLoop):
            _dump_loop(obj, stream)
        if connection_type is not None and issubclass(type(obj), connection_type):
            _dump_connection(obj, waiters, stream)
        if not issubclass(type(obj), asyncio.Task) or obj.done():
            continue
        print(f"Pending asyncio task: {obj.get_name()}", file=stream)
        print(f"  Waiter: {_read_field(_waiter_field, obj)}", file=stream)
        coro = obj.get_coro()
        while (frame := getattr(coro, "cr_frame", None)) is not None:
            code = frame.f_code
            print(f"  {code.co_filename}:{frame.f_lineno} in {code.co_qualname}", file=stream)
            coro = coro.cr_await
    stream.flush()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item):
    seconds = float(item.config.getini("faulthandler_timeout"))
    if seconds <= 0 or not item.config.getini("faulthandler_exit_on_timeout"):
        return (yield)
    # The protocol starts before pytest redirects output for setup, call and teardown.
    with os.fdopen(os.dup(sys.stderr.fileno()), "w", encoding="utf-8") as stream:
        item.stash[_deadline] = (monotonic() + seconds, stream)
        timer = Timer(seconds * 0.8, dump_tasks, args=(item.nodeid, stream))
        timer.daemon = True
        timer.start()
        try:
            return (yield)
        finally:
            timer.cancel()
            timer.join()
            del item.stash[_deadline]


@pytest.hookimpl(wrapper=True)
def pytest_exception_interact(node):
    yield
    # pytest cancels its native timer on an ordinary assertion failure, even without
    # a debugger. Keep fixture teardown inside the same original wall-clock budget.
    if _deadline in node.stash:
        deadline, stream = node.stash[_deadline]
        faulthandler.dump_traceback_later(
            max(0.001, deadline - monotonic()), file=stream, exit=True
        )
