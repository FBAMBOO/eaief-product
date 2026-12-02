"""File-backed WAL transactions on SQLite."""

import asyncio
import sqlite3
from threading import Thread, current_thread
from typing import Any

import anyio
from sqlalchemy.engine import Dialect
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.util import await_only

from eaief.kernel.errors import ConfigurationError

FAILED_OPEN_WAIT_SECONDS = 1.0


def connect(
    dialect: Dialect,
    _record: ConnectionPoolEntry,
    args: tuple[Any, ...],
    params: dict[str, Any],
) -> DBAPIConnection:
    """Give a failed connection's worker a bounded time to finish on its owner's loop."""
    loop = asyncio.get_running_loop()
    failure: tuple[Thread, Exception, float] | None = None
    factory = params.get("factory", sqlite3.Connection)

    def open_file(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        nonlocal failure
        try:
            connection: sqlite3.Connection = factory(*args, **kwargs)
        except Exception as error:
            deadline = loop.time() + FAILED_OPEN_WAIT_SECONDS
            failure = current_thread(), error, deadline
            # 0.22.0 can still be awaiting the stop notification inside dialect.connect().
            loop.call_soon_threadsafe(setattr, opening, "deadline", deadline)
            raise
        return connection

    with anyio.CancelScope() as opening:
        try:
            return dialect.connect(*args, **{**params, "factory": open_file})
        except Exception:
            if failure is None:
                raise

    # The scope's deadline can only be armed by a failed native open. Preserve that error
    # even if the driver's shutdown code raises another exception or its worker is stuck.
    assert failure is not None
    worker, original, deadline = failure

    def join_before_deadline() -> None:
        worker.join(max(0.0, deadline - loop.time()))

    try:
        with anyio.CancelScope(deadline=deadline, shield=True):
            await_only(asyncio.to_thread(join_before_deadline))
    except Exception as cleanup_error:
        raise original from cleanup_error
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
