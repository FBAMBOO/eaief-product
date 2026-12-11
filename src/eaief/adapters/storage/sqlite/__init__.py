"""File-backed WAL transactions on SQLite."""

import asyncio
import sqlite3
from collections.abc import Callable
from threading import Event, Lock, Thread, current_thread
from types import ModuleType
from typing import Any

import aiosqlite
import anyio
from sqlalchemy.dialects.sqlite.aiosqlite import AsyncAdapt_aiosqlite_dbapi
from sqlalchemy.engine import Dialect
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.util import await_only, greenlet_spawn

from eaief.kernel.errors import ConfigurationError

FAILED_OPEN_WAIT_SECONDS = 1.0
_OPEN_TIMEOUT = "The SQLite connection open timed out."


class _OpenFile:
    """Own the native handle until SQLAlchemy accepts it or the opening worker exits."""

    def __init__(self, factory: Callable[..., sqlite3.Connection], open_by: float) -> None:
        self.factory = factory
        self.open_by = open_by
        self.loop = asyncio.get_running_loop()
        self.failed: asyncio.Future[None] = self.loop.create_future()
        self.error: Exception | None = None
        self.failed_at: float | None = None
        self.worker: Thread | None = None
        self.started = Event()
        self.lock = Lock()
        self.handle: sqlite3.Connection | None = None
        self.released = False

    def __call__(self, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        self.worker = current_thread()
        self.started.set()
        try:
            handle = self.factory(*args, **kwargs)
        except Exception as error:
            with self.lock:
                now = self.loop.time()
                if not self.released and now <= self.open_by:
                    self.error = error
                    self.failed_at = now
                    # The floor driver awaits its stop callback before connect() raises.
                    self.loop.call_soon_threadsafe(self.failed.set_result, None)
                    raise
            raise TimeoutError(_OPEN_TIMEOUT) from None
        with self.lock:
            if not self.released and self.loop.time() <= self.open_by:
                self.handle = handle
                return handle
        handle.close()
        raise TimeoutError(_OPEN_TIMEOUT)

    def run_worker(self, run: Callable[[], None]) -> None:
        # The connect notification may never reach the loop, or the loop may already
        # be closed. The native thread still owns any handle that was never claimed.
        try:
            run()
        finally:
            with self.lock:
                handle, self.handle = self.handle, None
            if handle is not None:
                handle.close()

    def transfer(self) -> None:
        with self.lock:
            self.handle = None


class _Driver(ModuleType):
    """Keep SQLAlchemy's SQLite adaptation and guard the lifetime of each opening worker."""

    def __getattr__(self, name: str) -> Any:
        return getattr(aiosqlite, name)

    def connect(self, *args: Any, **kwargs: Any) -> aiosqlite.Connection:
        driver = aiosqlite.connect(*args, **kwargs)
        factory = kwargs.get("factory")
        if isinstance(factory, _OpenFile):
            # Both supported driver versions construct the thread here and start it
            # only on await. Decorate this one instance before a queue item can run.
            thread = driver._thread
            run = thread.run

            def guarded_run() -> None:
                # Drop the per-instance override, and its bound thread reference, on entry.
                del thread.run
                factory.run_worker(run)

            thread.run = guarded_run  # type: ignore[method-assign]
        return driver


def dbapi() -> AsyncAdapt_aiosqlite_dbapi:
    """Use SQLAlchemy's DB-API adapter with per-connection native ownership."""
    return AsyncAdapt_aiosqlite_dbapi(_Driver("aiosqlite"), sqlite3)


def connect(
    dialect: Dialect,
    _record: ConnectionPoolEntry,
    args: tuple[Any, ...],
    params: dict[str, Any],
) -> DBAPIConnection:
    """Give the caller ownership only after a successful physical open."""
    return await_only(_open(dialect, args, params))


async def _open(dialect: Dialect, args: tuple[Any, ...], params: dict[str, Any]) -> DBAPIConnection:
    """Bound delivery and cleanup. A native call that never returns cannot be interrupted."""
    loop = asyncio.get_running_loop()
    open_by = loop.time() + params["timeout"]
    hard_stop = open_by + FAILED_OPEN_WAIT_SECONDS
    opening = _OpenFile(params.get("factory", sqlite3.Connection), open_by)

    async def connect_physical() -> tuple[DBAPIConnection, float]:
        db = await greenlet_spawn(dialect.connect, *args, **{**params, "factory": opening})
        return db, loop.time()

    physical = asyncio.create_task(connect_physical())
    waiters = (physical, opening.failed)
    try:
        done, _ = await asyncio.wait(
            waiters, timeout=max(0.0, open_by - loop.time()), return_when=asyncio.FIRST_COMPLETED
        )
        if not done:
            with opening.lock:
                in_transit = opening.handle is not None
                if not in_transit:
                    opening.released = True
            if in_transit:
                await asyncio.wait(
                    waiters,
                    timeout=max(0.0, hard_stop - loop.time()),
                    return_when=asyncio.FIRST_COMPLETED,
                )
        if opening.error is not None:
            raise opening.error
        if not physical.done():
            raise TimeoutError(_OPEN_TIMEOUT)
        db, ready_at = physical.result()
        if ready_at > hard_stop:
            raise TimeoutError(_OPEN_TIMEOUT)
        opening.transfer()
        return db
    except BaseException as error:
        failure = error

    stop_by = min(
        hard_stop,
        (loop.time() if opening.failed_at is None else opening.failed_at)
        + FAILED_OPEN_WAIT_SECONDS,
    )
    physical_finished_without_worker = physical.done() and opening.worker is None

    def finish_worker() -> None:
        if not physical_finished_without_worker:
            opening.started.wait(max(0.0, stop_by - loop.time()))
        if opening.worker is not None:
            opening.worker.join(max(0.0, stop_by - loop.time()))

    async def close_unclaimed() -> None:
        try:
            db, _ = await physical
        except (Exception, asyncio.CancelledError):
            return
        opening.transfer()
        await greenlet_spawn(db.close)

    # Joining the native worker and letting the driver shut down must progress in parallel.
    # Waiting on the group via asyncio.wait leaves it intact when a caller cancels its wait.
    owner = asyncio.create_task(close_unclaimed())
    cleanup = asyncio.gather(
        owner, loop.run_in_executor(None, finish_worker), return_exceptions=True
    )
    cancelled = failure if isinstance(failure, asyncio.CancelledError) else None
    with anyio.CancelScope(shield=True):
        while not cleanup.done():
            remaining = stop_by - loop.time()
            if remaining <= 0:
                break
            try:
                await asyncio.wait((cleanup,), timeout=remaining)
            except asyncio.CancelledError as error:
                # Direct Task.cancel() is independent of AnyIO's enclosing shield.
                cancelled = error

        if not cleanup.done():
            with opening.lock:
                opening.released = True
            if not physical.done():
                # Cancel the connect wait, then release 0.22.0's second await for
                # its stop acknowledgement, even if the worker has already exited.
                physical.cancel()
                loop.call_soon(physical.cancel)
            try:
                # Give a ready result's owner a turn to queue the real native close.
                await asyncio.wait((owner,), timeout=0)
                if not owner.done():
                    # A missing close/stop acknowledgement cannot keep an abandoned
                    # task attached to the caller's loop. Its worker retains the close.
                    owner.cancel()
                    loop.call_soon(owner.cancel)
                    await asyncio.wait((owner,), timeout=0)
            except asyncio.CancelledError as error:
                cancelled = error
    await anyio.lowlevel.checkpoint()  # Deliver level cancellation requested during cleanup.
    if cancelled is not None:
        raise cancelled
    original = opening.error if opening.error is not None else failure
    if cleanup.done():
        for detail in cleanup.result():
            if isinstance(detail, Exception):
                raise original from detail
    raise original


async def bind_context(connection: AsyncConnection, write: bool, timeout_ms: int) -> None:
    """Configure each physical connection before beginning a read snapshot or bounded writer."""
    # PRAGMA does not accept bind placeholders. SQLAlchemy passes the validated timeout to sqlite3
    # at connect time. Verify the effective value without interpolating any configuration into SQL.
    if (await connection.exec_driver_sql("PRAGMA busy_timeout")).scalar_one() != timeout_ms:
        raise ConfigurationError("The SQLite busy timeout differs from the configured value.")
    await connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    if (await connection.exec_driver_sql("PRAGMA journal_mode")).scalar_one() != "wal":
        raise ConfigurationError("Migrate a file-backed SQLite database with WAL before use.")
    await connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
