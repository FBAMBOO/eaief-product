"""Supplement pytest's native thread dump and hard exit with suspended asyncio frames."""

import asyncio
import faulthandler
import gc
import os
import sys
from threading import Timer
from time import monotonic

import pytest

_deadline = pytest.StashKey()


def dump_tasks(nodeid, stream):
    print(f"Stalled pytest item: {nodeid}", file=stream, flush=True)
    connection_type = getattr(sys.modules.get("aiosqlite.core"), "Connection", None)
    # Inspect suspended coroutine frames without asking a potentially blocked loop
    # to run another callback or formatting the task's arguments and local data.
    for obj in gc.get_objects():
        if issubclass(type(obj), asyncio.BaseEventLoop) and getattr(obj, "_thread_id", None):
            # CPython's selector and proactor use monotonic timestamps for TimerHandle._when.
            # Copy the heap once: the owner may resume while the timer thread is reading it.
            timers = [timer._when for timer in tuple(obj._scheduled) if not timer._cancelled]
            nearest = f"{max(0.0, min(timers) - monotonic()):.6f}" if timers else "none"
            print(
                f"Running asyncio loop: {type(obj).__name__} ready={len(obj._ready)} "
                f"scheduled={len(timers)} nearest_timer_seconds={nearest}",
                file=stream,
            )
        if (
            connection_type is not None
            and issubclass(type(obj), connection_type)
            and getattr(obj, "_connection", None) is not None
        ):
            print(
                f"aiosqlite connection: work_queue={obj._tx.qsize()} thread_alive={obj._thread.is_alive()}",
                file=stream,
            )
        if not issubclass(type(obj), asyncio.Task) or obj.done():
            continue
        print(f"Pending asyncio task: {obj.get_name()}", file=stream)
        waiter = obj._fut_waiter
        if waiter is None:
            print("  Waiter: none", file=stream)
        else:
            state = {"PENDING": "pending", "FINISHED": "done", "CANCELLED": "cancelled"}.get(
                getattr(waiter, "_state", None), "unavailable"
            )
            print(
                f"  Waiter: {type(waiter).__module__}.{type(waiter).__qualname__} state={state}",
                file=stream,
            )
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
