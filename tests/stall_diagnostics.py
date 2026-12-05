"""Supplement pytest's native thread dump and hard exit with suspended asyncio frames."""

import asyncio
import faulthandler
import gc
import os
import sys
from threading import Timer
from time import monotonic

import aiosqlite
import pytest

_deadline = pytest.StashKey()


def _field(connection, read):
    # Closing or partially initialized connections may change while the timer samples them.
    try:
        return read(connection)
    except Exception:
        return "unavailable"


def _dump_connections(objects, stream):
    found = False
    for connection in objects:
        if not issubclass(type(connection), aiosqlite.Connection):
            continue
        opened = _field(connection, lambda c: c._connection is not None)
        alive = _field(connection, lambda c: c._thread.is_alive())
        if opened is False and alive is False:
            continue
        depth = _field(connection, lambda c: c._tx.qsize())
        print(
            f"aiosqlite connection: work_queue={depth} thread_alive={alive} open={opened}",
            file=stream,
        )
        found = True
    if not found:
        print("aiosqlite connection: none found", file=stream)


def dump_tasks(nodeid, stream):
    print(f"Stalled pytest item: {nodeid}", file=stream, flush=True)
    # Inspect suspended coroutine frames without asking a potentially blocked loop
    # to run another callback or formatting the task's arguments and local data.
    objects = gc.get_objects()
    for obj in objects:
        if not issubclass(type(obj), asyncio.Task) or obj.done():
            continue
        print(f"Pending asyncio task: {obj.get_name()}", file=stream)
        coro = obj.get_coro()
        while (frame := getattr(coro, "cr_frame", None)) is not None:
            code = frame.f_code
            print(f"  {code.co_filename}:{frame.f_lineno} in {code.co_qualname}", file=stream)
            coro = coro.cr_await
    _dump_connections(objects, stream)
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
