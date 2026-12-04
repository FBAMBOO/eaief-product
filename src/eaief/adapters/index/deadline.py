"""Cancel a native query at the enclosing retrieval deadline and release the connection."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from math import ceil, inf
from time import monotonic
from typing import Any

import anyio
from sqlalchemy import event, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import DBAPIError

from eaief.adapters.storage.connection import Scope
from eaief.kernel.errors import OperationTimeout, StorageError
from eaief.ports.index_storage import plan_deadline


def statement_deadline() -> float | None:
    """Apply the tighter of the declared budget and the runtime's active cancel scope."""
    deadline = plan_deadline()
    outer = anyio.current_effective_deadline()
    if outer == inf:
        return deadline
    caller_deadline = monotonic() + (outer - anyio.current_time())
    return caller_deadline if deadline is None else min(caller_deadline, deadline)


def _expired() -> OperationTimeout:
    return OperationTimeout("The retrieval statement exceeded its deadline.")


def _native_cancel(error: BaseException) -> bool:
    while True:
        original = getattr(error, "orig", None)
        if (
            getattr(original, "sqlstate", None) == "57014"
            or getattr(original, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT
        ):
            return True
        if error.__cause__ is None:
            return False
        error = error.__cause__


@asynccontextmanager
async def bounded_read(scope: Scope, deadline: float | None) -> AsyncIterator[None]:
    """Bound all statements in one read-only method while retaining its writer after cancellation."""
    if deadline is None:
        yield
        return
    if monotonic() >= deadline:
        raise _expired()
    db = scope.db
    prior_failure = scope.failed
    try:
        if db.dialect.name == "postgresql":
            async with db.begin_nested():
                previous = int(
                    await db.scalar(
                        text("SELECT setting FROM pg_settings WHERE name = 'statement_timeout'")
                    )
                )

                def install(
                    conn: Any,
                    cursor: Any,
                    statement: str,
                    parameters: Any,
                    execution: Any,
                    many: bool,
                ) -> None:
                    remaining = ceil((deadline - monotonic()) * 1000)
                    if remaining <= 0:
                        raise _expired()
                    ms = min(remaining, previous or 2147483647)
                    cursor.execute(f"SET LOCAL statement_timeout = {ms}")

                connection = db.sync_connection
                assert connection is not None
                event.listen(connection, "before_cursor_execute", install)
                try:
                    yield
                    if monotonic() >= deadline:
                        raise _expired()
                finally:
                    event.remove(connection, "before_cursor_execute", install)
                await db.execute(
                    text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(previous)}
                )
        else:
            driver: Any = (await db.get_raw_connection()).driver_connection
            if driver is None:
                raise _expired()
            try:
                await driver.set_progress_handler(lambda: int(monotonic() >= deadline), 256)
                yield
                if monotonic() >= deadline:
                    raise _expired()
            finally:
                with anyio.CancelScope(shield=True):
                    await driver.set_progress_handler(None, 0)
    except (DBAPIError, StorageError) as error:
        if _native_cancel(error):
            # A repository may translate the driver exception before it leaves the read.
            # The PostgreSQL savepoint has rolled back and no method writes ran in this scope.
            scope.failed = prior_failure
            raise _expired() from error
        raise


async def query_rows(
    scope: Scope, sql: str, params: dict[str, object], deadline: float | None
) -> list[RowMapping]:
    """Materialize the complete result; a cancelled cursor never releases a prefix."""
    async with bounded_read(scope, deadline):
        return list((await scope.db.execute(text(sql), params)).mappings())
