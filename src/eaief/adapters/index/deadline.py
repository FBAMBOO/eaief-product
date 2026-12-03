"""Cancel a native query at the enclosing retrieval deadline and release the connection."""

import sqlite3
from math import ceil, inf
from time import monotonic
from typing import Any

import anyio
from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import DBAPIError

from eaief.adapters.storage.connection import Scope
from eaief.kernel.errors import OperationTimeout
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


async def query_rows(
    scope: Scope, sql: str, params: dict[str, object], deadline: float | None
) -> list[RowMapping]:
    """Materialize the complete result or raise; a cancelled cursor never releases a prefix."""
    if deadline is None:
        return list((await scope.db.execute(text(sql), params)).mappings())
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise _expired()
    db = scope.db
    stmt = text(sql)
    if db.dialect.name == "postgresql":
        # A native cancellation aborts its transaction. A savepoint keeps the plan writer
        # usable for its unavailable outcome, audit and unaffected sources.
        try:
            async with db.begin_nested():
                old = await db.scalar(text("SELECT current_setting('statement_timeout')"))
                await db.execute(
                    text("""SELECT set_config('statement_timeout', CAST(
                      CASE WHEN setting::bigint = 0 THEN :ms
                           ELSE least(setting::bigint, :ms) END AS text), true)
                      FROM pg_settings WHERE name = 'statement_timeout'"""),
                    {"ms": max(1, min(2147483647, ceil((deadline - monotonic()) * 1000)))},
                )
                rows = list((await db.execute(stmt, params)).mappings())
                await db.execute(
                    text("SELECT set_config('statement_timeout', :prior, true)"), {"prior": old}
                )
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) == "57014":
                raise _expired() from error
            raise
    else:
        driver: Any = (await db.get_raw_connection()).driver_connection
        if driver is None:
            raise _expired()

        def over_budget() -> int:
            return int(monotonic() >= deadline)

        try:
            await driver.set_progress_handler(over_budget, 256)
            rows = list((await db.execute(stmt, params)).mappings())
        except DBAPIError as error:
            if getattr(error.orig, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                raise _expired() from error
            raise
        finally:
            with anyio.CancelScope(shield=True):
                await driver.set_progress_handler(None, 0)
    if monotonic() >= deadline:
        raise _expired()
    return rows
