"""Connection creation, SQL error translation and transaction lifetime."""

import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from math import inf
from typing import Any

import anyio
from sqlalchemy import event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import QueuePool

from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import (
    ConfigurationError,
    EAIEFError,
    StorageBusy,
    StorageConflict,
    StorageError,
)
from eaief.model import PayloadRegistry
from eaief.ports.storage_timing import StorageTiming, current_timing

from . import sqlite

# A cancelled statement can hold its worker for all of the writer wait, and SQLite ends it a few
# milliseconds late. A disposal without a bound of its own therefore waits this much longer.
DISPOSE_MARGIN_SECONDS = 1.0


def driver_module(address: URL) -> dict[str, Any]:
    """Return the engine option that selects the guarded SQLite driver, or none."""
    return {"module": sqlite.dbapi()} if address.drivername == "sqlite+aiosqlite" else {}


def database_engine(url: str | URL, timeout_ms: int = 5000) -> AsyncEngine:
    """Open a lazy async engine. Invalid URLs and missing extras raise a redacted problem."""
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 2_147_483_647:
        raise ConfigurationError("Choose a positive SQLite busy timeout in milliseconds.")
    try:
        address = make_url(url)
        if address.drivername in {"sqlite", "sqlite+aiosqlite"}:
            engine = create_async_engine(
                address.set(drivername="sqlite+aiosqlite"),
                module=sqlite.dbapi(timeout_ms / 1000),
                connect_args={"timeout": timeout_ms / 1000},
                hide_parameters=True,
            )
            # Every engine shares the process start turn. See sqlite.StartTurn.
            event.listen(
                engine.sync_engine, "do_connect", partial(sqlite.connect, sqlite.START_TURN)
            )
            return engine
        if address.drivername in {"postgresql", "postgresql+asyncpg"}:
            return create_async_engine(
                address.set(drivername="postgresql+asyncpg"), hide_parameters=True
            )
    except (ArgumentError, ValueError, ImportError) as error:
        raise ConfigurationError("Check the database URL and install its driver extra.") from error
    raise ConfigurationError("Select a SQLite or PostgreSQL database.")


def disposal_bound(seconds: float) -> float:
    """Return a positive finite number of seconds or raise ConfigurationError."""
    if type(seconds) not in (int, float) or not 0 < seconds < inf:
        raise ConfigurationError("Choose a positive finite number of seconds for disposal.")
    return seconds


def default_disposal(engine: AsyncEngine) -> float:
    """Return the engine's writer wait plus one second. Without a SQLite wait that is 6 seconds."""
    workers = sqlite.stopped_workers(engine)
    wait = sqlite.DEFAULT_WRITER_WAIT if workers is None else workers.writer_wait
    return wait + DISPOSE_MARGIN_SECONDS


async def dispose_engine(engine: AsyncEngine, seconds: float | None = None) -> None:
    """Close the pooled connections and wait until every stopped SQLite worker has ended.

    A connection that left the pool with a running statement is waited for as well. One bound,
    by default the engine's writer wait plus one second, covers all of it, and a cancelled caller still waits no longer than that. On expiry every
    pooled connection is told to stop, none returns to a pool, and StorageError is raised. The
    outcome of a statement that is still running is then unknown to the caller: SQLite commits
    or rolls back when it ends. A connection that is checked out stays with its holder.
    """
    bound = default_disposal(engine) if seconds is None else disposal_bound(seconds)
    workers = sqlite.stopped_workers(engine)
    with anyio.move_on_after(bound, shield=True):
        await engine.dispose()
        if workers is not None:
            await workers.idle()
        return
    # A cancelled close gives its connection up at once. Each pass takes one from the pool.
    while isinstance(engine.pool, QueuePool) and engine.pool.checkedin():
        with anyio.move_on_after(0, shield=True):
            await engine.dispose()
    await engine.dispose(close=False)
    raise StorageError("The database connections did not close within the configured time.")


@asynccontextmanager
async def disposing(dispose: Callable[[], Awaitable[None]]) -> AsyncIterator[None]:
    """Dispose when the block ends, and never let a late disposal replace a cancellation.

    A StorageError of the disposal is raised only if the caller is not cancelled, neither when
    the block ended nor while the disposal ran. A cancelled caller receives its cancellation.
    """
    cancelled = False
    try:
        yield
    except anyio.get_cancelled_exc_class():
        cancelled = True
        raise
    finally:
        try:
            await dispose()
        except StorageError:
            if not cancelled:
                await anyio.lowlevel.checkpoint_if_cancelled()
                raise


def storage_problem(error: SQLAlchemyError | OSError) -> StorageError:
    """Translate a driver failure without returning SQL, parameters or connection details."""
    if isinstance(error, OSError):
        return StorageError("The database connection is unavailable.")
    original = getattr(error, "orig", None)
    code = getattr(original, "sqlite_errorcode", 0)
    if code and code & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return StorageBusy("The writer wait expired. Retry the transaction.")
    if isinstance(error, IntegrityError):
        return StorageConflict("A storage uniqueness or integrity precondition failed.")
    return StorageError("The database operation failed.")


class Scope:
    """A single explicit tenant, connection and lifecycle shared by transaction-local ports."""

    def __init__(
        self,
        db: AsyncConnection,
        context: RequestContext,
        clock: Clock,
        write: bool,
        registry: PayloadRegistry | None,
    ) -> None:
        self.db = db
        self.context = context
        self.clock = clock
        self.write = write
        self.registry = registry
        self.failed = False
        self.closed = False

    @property
    def tenant(self) -> str:
        return self.context.tenant

    @contextmanager
    def operation(self, *, write: bool = False) -> Iterator[None]:
        """Reject closed and read-only writes and prevent committing after a failed mutation."""
        if self.closed or self.failed:
            raise StorageError("The transaction is closed or requires rollback.")
        try:
            if write and not self.write:
                raise StorageError("A read transaction cannot mutate storage.")
            yield
        except (SQLAlchemyError, OSError) as error:
            self.failed = True
            raise storage_problem(error) from error
        except EAIEFError:
            self.failed |= write
            raise

    async def finish(self, commit: bool) -> None:
        """Release the physical connection on success, failure or cancellation."""
        if self.closed:
            raise StorageError("The transaction is already closed.")
        self.closed = True
        async with connection_errors():
            with anyio.CancelScope(shield=True):
                try:
                    timing = current_timing()
                    if not self.write and timing is not None and timing.phase == "reader_fetch":
                        timing.enter("reader_release")
                    if commit and not self.failed:
                        await self._commit(timing)
                    else:
                        await self.db.rollback()
                        if commit:
                            raise StorageConflict("A failed mutation required a rollback.")
                finally:
                    await self.db.close()

    async def _commit(self, timing: StorageTiming | None) -> None:
        if not self.write or timing is None or timing.phase != "commit_entry":
            await self.db.commit()
            return
        # Forget any previous transaction on a pooled connection. PostgreSQL
        # completes on the event loop, so it needs no worker timestamp.
        stamp = (
            self.db.info.get("eaief_commit")
            if self.db.dialect.name == "sqlite" and not self.db.invalidated
            else None
        )
        if isinstance(stamp, sqlite.CommitStamp):
            stamp.completed = None
        timing.enter("commit_driver")
        try:
            await self.db.commit()
        finally:
            timing.enter(
                "commit_return", stamp.completed if isinstance(stamp, sqlite.CommitStamp) else None
            )


@asynccontextmanager
async def connection_errors() -> AsyncIterator[None]:
    """Keep database errors inside the storage problem vocabulary."""
    try:
        yield
    except (SQLAlchemyError, OSError) as error:
        raise storage_problem(error) from error
