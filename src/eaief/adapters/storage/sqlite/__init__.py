"""File-backed WAL transactions on SQLite."""

import asyncio
import sqlite3
from threading import Event, Lock, Thread, current_thread
from typing import Any

import anyio
from sqlalchemy.engine import Dialect
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.util import await_only, greenlet_spawn

from eaief.kernel.errors import ConfigurationError

FAILED_OPEN_WAIT_SECONDS = 1.0


def connect(
    dialect: Dialect,
    _record: ConnectionPoolEntry,
    args: tuple[Any, ...],
    params: dict[str, Any],
) -> DBAPIConnection:
    """Give the caller ownership only after a successful physical open."""
    return await_only(_open(dialect, args, params))


async def _open(dialect: Dialect, args: tuple[Any, ...], params: dict[str, Any]) -> DBAPIConnection:
    loop = asyncio.get_running_loop()
    worker: Thread | None = None
    started = Event()
    ownership = Lock()
    caller_released = False
    handle_in_transit = False
    native_error: Exception | None = None
    failed_at: float | None = None
    failed: asyncio.Future[None] = loop.create_future()
    factory = params.get("factory", sqlite3.Connection)

    def open_file(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        nonlocal worker, native_error, failed_at, handle_in_transit
        worker = current_thread()
        started.set()
        try:
            connection: sqlite3.Connection = factory(*args, **kwargs)
        except Exception as error:
            with ownership:
                if not caller_released:
                    native_error = error
                    failed_at = loop.time()
                    # The floor driver awaits its stop callback before connect() raises.
                    loop.call_soon_threadsafe(failed.set_result, None)
            raise
        with ownership:
            if not caller_released:
                handle_in_transit = True
                return connection
        connection.close()
        raise sqlite3.OperationalError("The SQLite open ended before the connection was ready.")

    # Own the physical open separately, so cancellation cannot discard a healthy native
    # handle still in transit. A successful result transfers ownership to SQLAlchemy.
    physical = asyncio.create_task(
        greenlet_spawn(dialect.connect, *args, **{**params, "factory": open_file})
    )
    try:
        await asyncio.wait((physical, failed), return_when=asyncio.FIRST_COMPLETED)
        if failed.done() and native_error is not None:
            raise native_error
        return physical.result()
    except BaseException as error:
        failure = error

    stop_by = (loop.time() if failed_at is None else failed_at) + FAILED_OPEN_WAIT_SECONDS
    physical_finished_without_worker = physical.done() and worker is None

    def finish_worker() -> None:
        if not physical_finished_without_worker:
            started.wait(max(0.0, stop_by - loop.time()))
        if worker is not None:
            worker.join(max(0.0, stop_by - loop.time()))

    async def close_unclaimed() -> None:
        try:
            db = await physical
        except (Exception, asyncio.CancelledError):
            return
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
            with ownership:
                caller_released = True
                cancel_owner = not handle_in_transit
            if cancel_owner:
                owner.cancel()
                # 0.22.0 queues its stop and then awaits the worker again. Release that
                # await on the next turn and dispatch cancellation without waiting for I/O.
                loop.call_soon(physical.cancel)
                try:
                    await asyncio.wait((owner,), timeout=0)
                except asyncio.CancelledError as error:
                    cancelled = error
    await anyio.lowlevel.checkpoint()  # Deliver level cancellation requested during cleanup.
    if cancelled is not None:
        raise cancelled
    original = native_error if native_error is not None else failure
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
