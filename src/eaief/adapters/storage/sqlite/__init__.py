"""File-backed WAL transactions on SQLite."""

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


def connect(
    dialect: Dialect,
    _record: ConnectionPoolEntry,
    args: tuple[Any, ...],
    params: dict[str, Any],
) -> DBAPIConnection:
    """Finish the failed physical open before returning its error to a possibly one-shot loop."""
    failed_worker: Thread | None = None
    factory = params.get("factory", sqlite3.Connection)

    def open_file(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        nonlocal failed_worker
        try:
            connection: sqlite3.Connection = factory(*args, **kwargs)
        except Exception:
            failed_worker = current_thread()
            raise
        return connection

    try:
        return dialect.connect(*args, **{**params, "factory": open_file})
    except Exception:
        # aiosqlite has enqueued its stop but may still need this loop for its last callback.
        # Only the failed connection's worker is joined. Yield the loop while it finishes.
        if failed_worker is not None:
            with anyio.CancelScope(shield=True):
                await_only(anyio.to_thread.run_sync(failed_worker.join))
        raise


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
