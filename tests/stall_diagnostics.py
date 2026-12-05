"""Supplement pytest's native thread dump and hard exit with suspended asyncio frames."""

import asyncio
import faulthandler
import gc
import os
import sys
from functools import wraps
from threading import Timer, active_count
from time import monotonic, process_time
from weakref import WeakValueDictionary

import aiosqlite
import pytest

_deadline = pytest.StashKey()
_connections = WeakValueDictionary()


def pytest_configure(config):
    if float(config.getini("faulthandler_timeout")) <= 0 or not config.getini(
        "faulthandler_exit_on_timeout"
    ):
        return
    # Observe construction once. A timer can then find live handles without a heap walk.
    original = aiosqlite.Connection.__init__

    @wraps(original)
    def register(connection, *args, **kwargs):
        original(connection, *args, **kwargs)
        _connections[id(connection)] = connection

    patch = pytest.MonkeyPatch()
    patch.setattr(aiosqlite.Connection, "__init__", register)
    config.add_cleanup(patch.undo)
    # A plugin may already own a connection when pytest configures this plugin.
    for obj in gc.get_objects():
        if issubclass(type(obj), aiosqlite.Connection):
            _connections[id(obj)] = obj


def _line(fd, text):
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    os.write(fd, (text + "\n").encode("utf-8", errors="backslashreplace"))


def _field(connection, read):
    # Closing or partially initialized connections may change while the timer samples them.
    try:
        return read(connection)
    except Exception:
        return "unavailable"


def _dump_connections(fd):
    found = False
    for ref in _connections.valuerefs():
        connection = ref()
        if connection is None:
            continue
        opened = _field(connection, lambda c: c._connection is not None)
        alive = _field(connection, lambda c: c._thread.is_alive())
        if opened is False and alive is False:
            continue
        depth = _field(connection, lambda c: c._tx.qsize())
        _line(
            fd,
            f"aiosqlite connection: work_queue={depth} thread_alive={alive} open={opened}",
        )
        found = True
    if not found:
        _line(fd, "aiosqlite connection: none found")


def dump_tasks(nodeid, fd, started_wall, started_cpu, percent):
    _line(
        fd,
        f"Stalled pytest item: {nodeid} sample={percent}% wall_seconds={monotonic() - started_wall:.6f} "
        f"process_cpu_seconds={process_time() - started_cpu:.6f} live_threads={active_count()}",
    )
    _dump_connections(fd)
    # Inspect suspended coroutine frames without asking a potentially blocked loop
    # to run another callback or formatting the task's arguments and local data.
    for obj in gc.get_objects():
        if not issubclass(type(obj), asyncio.Task) or obj.done():
            continue
        _line(fd, f"Pending asyncio task: {obj.get_name()}")
        coro = obj.get_coro()
        while (frame := getattr(coro, "cr_frame", None)) is not None:
            code = frame.f_code
            _line(fd, f"  {code.co_filename}:{frame.f_lineno} in {code.co_qualname}")
            coro = coro.cr_await


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item):
    started_wall, started_cpu = monotonic(), process_time()
    seconds = float(item.config.getini("faulthandler_timeout"))
    if seconds <= 0 or not item.config.getini("faulthandler_exit_on_timeout"):
        return (yield)
    # The protocol starts before pytest redirects output for setup, call and teardown.
    with os.fdopen(os.dup(sys.stderr.fileno()), "wb", buffering=0) as stream:
        fd = stream.fileno()
        item.stash[_deadline] = (started_wall + seconds, fd)
        timers = []
        try:
            for percent in (50, 80):
                due = started_wall + seconds * percent / 100
                timer = Timer(
                    max(0, due - monotonic()),
                    dump_tasks,
                    args=(item.nodeid, fd, started_wall, started_cpu, percent),
                )
                timer.daemon = True
                timer.start()
                timers.append(timer)
            return (yield)
        finally:
            for timer in timers:
                timer.cancel()
            for timer in timers:
                timer.join()
            del item.stash[_deadline]


@pytest.hookimpl(wrapper=True)
def pytest_exception_interact(node):
    yield
    # pytest cancels its native timer on an ordinary assertion failure, even without
    # a debugger. Keep fixture teardown inside the same original wall-clock budget.
    if _deadline in node.stash:
        deadline, fd = node.stash[_deadline]
        faulthandler.dump_traceback_later(max(0.001, deadline - monotonic()), file=fd, exit=True)
