"""Keep the real failed-open worker at its final notification until shutdown begins."""

import asyncio
import json
import threading

import anyio
import pytest
from aiosqlite import core
from click.testing import CliRunner
from sqlalchemy.engine import URL

from eaief.adapters.storage import SQLStore
from eaief.adapters.storage.connection import database_engine
from eaief.adapters.storage.operations import operate
from eaief.cli import main
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import StorageError
from tests.storage.examples import context

pytestmark = [pytest.mark.integration, pytest.mark.ac("WP03-A6"), pytest.mark.case("sqlite-open")]


@pytest.mark.parametrize("entry", ["migrate", "audit", "direct", "store"])
def test_failed_open_finishes_its_worker_before_loop_close(tmp_path, monkeypatch, entry):
    parent = tmp_path / "private-synthetic-location"
    parent.write_bytes(b"This is a file.")
    database = str(parent / "store.sqlite")
    at_notification, release = threading.Event(), threading.Event()
    workers, loops, notified_after_close, unhandled = [], [], [], []
    stop = core.Connection.stop
    notify = asyncio.BaseEventLoop.call_soon_threadsafe
    close = asyncio.BaseEventLoop.close
    join = threading.Thread.join
    excepthook = threading.excepthook

    def stopping(connection):
        workers.append(connection._thread)
        loops.append(asyncio.get_running_loop())
        return stop(connection)

    def final_notification(loop, callback, *args, **kwargs):
        if args and args[-1] is core._STOP_RUNNING_SENTINEL and loop in loops:
            at_notification.set()
            assert release.wait(15)
            notified_after_close.append(loop.is_closed())
        return notify(loop, callback, *args, **kwargs)

    def joining(thread, *args, **kwargs):
        if thread in workers:
            assert at_notification.wait(15)
            release.set()
        return join(thread, *args, **kwargs)

    def closing(loop):
        if loop in loops:
            assert at_notification.wait(15)
        close(loop)
        if loop in loops:
            release.set()

    def crashed(args):
        if args.thread in workers:
            unhandled.append(str(args.exc_value))
        excepthook(args)

    async def open_store():
        engine = database_engine(URL.create("sqlite", database=database))
        try:
            unit = await SQLStore(engine, SystemClock()).begin(context())
            await unit.rollback()
        finally:
            await engine.dispose()

    with monkeypatch.context() as schedule:
        schedule.setattr(core.Connection, "stop", stopping)
        schedule.setattr(asyncio.BaseEventLoop, "call_soon_threadsafe", final_notification)
        schedule.setattr(threading.Thread, "join", joining)
        schedule.setattr(asyncio.BaseEventLoop, "close", closing)
        schedule.setattr(threading, "excepthook", crashed)
        try:
            if entry in {"direct", "store"}:
                with pytest.raises(StorageError) as refused:
                    if entry == "store":
                        anyio.run(open_store)
                    else:
                        anyio.run(operate, "upgrade", database, None)
                problem = refused.value.problem_details()
            else:
                command = (
                    ["migrate", "upgrade"]
                    if entry == "migrate"
                    else ["audit", "verify", "--tenant", "Library"]
                )
                result = CliRunner().invoke(main, [*command, "--database", database])
                assert result.exit_code == 1
                problem = json.loads(result.output)
        finally:
            release.set()
            for worker in workers:
                join(worker, 15)
    assert problem == StorageError("The database operation failed.").problem_details()
    assert len(workers) == 1 and not workers[0].is_alive()
    assert (notified_after_close, unhandled) == ([False], [])
    parent.unlink()
    parent.mkdir()
    assert "0001" in anyio.run(operate, "upgrade", database, None)
    assert "No new upgrade operations" in anyio.run(operate, "check", database, None)
