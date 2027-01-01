"""File-backed WAL transactions on SQLite.

The adapter requires a replaceable worker run method, a writable native slot and a
synchronous stop method and an awaitable statement queue, or raises ConfigurationError
before starting the worker.
"""

import asyncio
import sqlite3
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import lru_cache, partial
from inspect import iscoroutinefunction
from threading import Event, Lock, Thread, current_thread
from time import monotonic
from types import ModuleType
from typing import TYPE_CHECKING, Any, cast
from weakref import WeakSet

import aiosqlite
import anyio
from sqlalchemy.dialects.sqlite.aiosqlite import AsyncAdapt_aiosqlite_dbapi
from sqlalchemy.engine import AdaptedConnection, CursorResult, Dialect
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.pool import ConnectionPoolEntry
from sqlalchemy.util import await_only, greenlet_spawn

from eaief.kernel.errors import ConfigurationError, StorageWorkerUnavailable
from eaief.ports import storage_timing

FAILED_OPEN_WAIT_SECONDS = 1.0
DEFAULT_WRITER_WAIT = 5.0  # The timeout of sqlite3 when a connection names none.
_OPEN_TIMEOUT = "The SQLite connection open timed out."
_DRIVER_LAYOUT = "The SQLite driver connection layout is unsupported."


def _wake(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)


class _Waiter:
    def __init__(self, open_by: float) -> None:
        self.loop = asyncio.get_running_loop()
        self.granted: asyncio.Future[None] = self.loop.create_future()
        # Loops need not share a clock, so compare deadlines on the monotonic one.
        self.lease_until = monotonic() + open_by - self.loop.time()
        self.ended = False


class StartTurn:
    """Admit one SQLite worker bootstrap at a time across engines, event loops and threads.

    CPython 3.11 lets only one thread install a trace function at a time, and a thread that
    loses that race dies before its target. Waiters queue in arrival order and suspend on
    their own loop. The worker releases the turn from its own thread when it enters its
    target, so that release does not need the holder's loop. A release passes the turn to
    the next waiter through that waiter's loop. A waiter that is cancelled or expires
    passes on a turn it was granted.

    A holder's claim lapses at its own open deadline, even if its loop never runs again.
    Every waiter looks again at the first deadline among the holder and the waiters ahead
    of it, so the queue moves on then without a release or another caller. A caller
    whose claim lapsed must not start a worker: check holds() directly before the start.

    Two limits remain, each bounded by a claim. A worker that never reaches its target and
    a granted caller whose loop does not run to start one both hold the turn until that
    claim's deadline. A worker still in bootstrap when its claim lapses can overlap the next.

    The garbage collector can close an abandoned acquire() or _open() at any allocation,
    also while the same thread is inside the lock. release() therefore never waits for
    the lock. It records the token, and a thread that is inside applies it on leaving.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._holder: _Waiter | None = None
        self._queue: deque[_Waiter] = deque()
        self._ended: deque[_Waiter] = deque()

    async def acquire(self, open_by: float) -> _Waiter:
        """Return a token for release, or raise TimeoutError at the caller's open deadline."""
        waiter = _Waiter(open_by)
        with self._state():
            self._lapse()
            if self._holder is None and not self._queue:
                self._holder = waiter
                return waiter
            self._queue.append(waiter)
        try:
            while not waiter.granted.done():
                with self._state():
                    pause = self._until_next_look(waiter)
                if pause <= 0:
                    raise TimeoutError
                await asyncio.wait((waiter.granted,), timeout=pause)
            # A granted claim can lapse before this waiter runs again.
            if not self.holds(waiter):
                raise TimeoutError
        except BaseException:
            self.release(waiter)
            raise
        return waiter

    def holds(self, token: _Waiter) -> bool:
        """Report whether the token still has the turn and its claim has not lapsed."""
        with self._state():
            holder = self._holder
            return holder is not None and holder is token and monotonic() < holder.lease_until

    @property
    def held(self) -> bool:
        with self._state():
            return self._holder is not None

    @property
    def waiting(self) -> int:
        with self._state():
            return len(self._queue)

    def release(self, token: _Waiter) -> None:
        """End the token's claim or its place in the queue, from any thread or finaliser.

        A token that has neither changes nothing.
        """
        token.ended = True  # From here on no hand-over can choose it.
        self._ended.append(token)
        self._settle()

    @contextmanager
    def _state(self) -> Iterator[None]:
        # Only callers that run on their own wait for the lock, never a finaliser or a worker.
        try:
            with self._lock:
                self._apply_ended()
                yield
        finally:
            self._settle()

    def _settle(self) -> None:
        # If the lock is taken, its owner comes here after leaving it and finds the token.
        while self._ended and self._lock.acquire(blocking=False):
            try:
                self._apply_ended()
            finally:
                self._lock.release()

    def _apply_ended(self) -> None:
        while self._ended:
            token = self._ended.popleft()
            if self._holder is token:
                self._pass_on()
            elif token in self._queue:
                self._queue.remove(token)

    def _lapse(self) -> None:
        if self._holder is not None and monotonic() >= self._holder.lease_until:
            self._pass_on()

    def _until_next_look(self, waiter: _Waiter) -> float:
        """Return the seconds to the first deadline that can end this waiter's wait."""
        self._lapse()
        now = monotonic()
        until = waiter.lease_until
        # The turn can reach any waiter ahead, and that waiter's loop can stall as well.
        for other in (self._holder, *self._queue):
            if other is waiter:
                break
            if other is not None and other.lease_until > now:
                until = min(until, other.lease_until)
        return until - now

    def _pass_on(self) -> None:
        self._holder = None
        while self._queue:
            waiter = self._queue.popleft()
            if waiter.ended or monotonic() >= waiter.lease_until:  # It waits no longer.
                continue
            try:
                waiter.loop.call_soon_threadsafe(_wake, waiter.granted)
            except RuntimeError:  # A closed loop never resumes its waiter.
                continue
            self._holder = waiter
            return


START_TURN = StartTurn()


def _stop_method(driver: aiosqlite.Connection) -> Callable[[], object]:
    stop: object = getattr(driver, "stop", None)
    if stop is None:  # aiosqlite 0.22.0
        stop = getattr(driver, "_stop_running", None)
    if not callable(stop) or iscoroutinefunction(stop):
        raise ConfigurationError(_DRIVER_LAYOUT)
    return stop


if TYPE_CHECKING:
    _NativeMethods = sqlite3.Connection
else:
    _NativeMethods = object


class _ClosesCursors(_NativeMethods):
    """Make the close of a native connection end its open statements as well.

    SQLite keeps a closed connection, its transaction and its locks for as long as a statement
    is open, and Python closes none of them. A cancelled statement leaves its cursor to the
    garbage collector, so another writer found the database locked until a collection ran.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._cursors: WeakSet[sqlite3.Cursor] = WeakSet()
        super().__init__(*args, **kwargs)

    def cursor(self, *args: Any, **kwargs: Any) -> Any:
        cursor = super().cursor(*args, **kwargs)
        self._cursors.add(cursor)
        return cursor

    def close(self) -> None:
        for cursor in tuple(self._cursors):
            cursor.close()
        super().close()


def _native() -> type[sqlite3.Connection]:
    """Build the default handle on the class that sqlite3 provides at the open."""

    class Native(_ClosesCursors, sqlite3.Connection):
        pass

    return Native


class Workers:
    """The workers of one engine's opened connections that were told to stop and still run.

    A cancelled statement keeps running on its worker, and its connection has already left the
    pool. Only this record lets a disposal wait for it. There is no lock, because the garbage
    collector can stop a driver at any allocation. Every change is one atomic operation, and
    a waiter looks again after it has registered.
    """

    def __init__(self, writer_wait: float) -> None:
        self.writer_wait = writer_wait
        self._stopping: set[_Worker] = set()
        self._watchers: deque[asyncio.Future[None]] = deque()

    def stopping(self, worker: "_Worker") -> None:
        self._stopping.add(worker)
        self.settle(worker)

    def settle(self, worker: "_Worker") -> None:
        """Drop a finished worker and wake every waiter. Any thread may call this."""
        if worker.finished:
            self._stopping.discard(worker)
        with suppress(IndexError):
            while True:
                watcher = self._watchers.popleft()
                with suppress(RuntimeError):  # A closed loop has no waiter left.
                    watcher.get_loop().call_soon_threadsafe(_wake, watcher)

    async def until(self, done: Callable[[], bool]) -> None:
        while not done():
            watcher: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._watchers.append(watcher)
            if done():
                return
            await watcher

    async def idle(self) -> None:
        """Wait until no stopped worker runs and no close of a connection is in progress."""
        # A set copies itself in one step. Any other read can allocate between two elements, and a
        # collection or another thread that changes the set there makes it raise RuntimeError.
        await self.until(lambda: all(worker.finished for worker in self._stopping.copy()))


class _Worker:
    """One driver thread: the native handle it owns, its only stop and its end."""

    def __init__(self, workers: Workers) -> None:
        self.workers = workers
        self.loop = asyncio.get_running_loop()
        self.thread: Thread | None = None
        self.native: sqlite3.Connection | None = None
        self.stop_requested = False
        self.reply: object = None
        self.closes = 0
        self.ended = False

    @property
    def gone(self) -> bool:
        # A thread that died in bootstrap never reports its end.
        return self.ended or self.thread is None or not self.thread.is_alive()

    @property
    def finished(self) -> bool:
        return self.gone and not self.closes

    def opening(
        self, factory: Callable[..., sqlite3.Connection]
    ) -> Callable[..., sqlite3.Connection]:
        def opened(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            self.native = factory(*args, **kwargs)
            return self.native

        return opened

    def close_native(self) -> None:
        """Close the handle once, on the thread that created it. SQLite rolls back open work."""
        native, self.native = self.native, None
        if native is not None:
            native.close()

    def run(self, target: Callable[[], None]) -> None:
        try:
            target()
        except RuntimeError:
            # Only a delivery to the caller's loop raises here. The caller of a closed loop
            # stopped waiting, so no result is lost. The handle is closed below.
            if not self.loop.is_closed():
                raise
        finally:
            try:
                self.close_native()
            finally:
                self.ended = True
                self.workers.settle(self)


@lru_cache
def _single_stop(layout: type[Any]) -> type[Any]:
    """Extend a driver connection so that closing it never waits for a stopped worker (#23).

    The driver queues a stop each time it is asked and its worker leaves at the first. SQLAlchemy
    closes a connection whose statement was cancelled and, cancelled again, also stops it. The
    close then queued a second stop and waited for an answer that no thread was left to give.
    """

    class SingleStop(layout):  # type: ignore[misc]
        _worker: _Worker
        _connection: sqlite3.Connection | None

        def stop(self) -> object:
            """Ask the worker to leave after the work already queued. A repeat adds nothing."""
            worker = self._worker
            if worker.stop_requested:
                return worker.reply
            opened = self._connection is not None
            self._connection = None  # The worker alone owns the native close from here.
            # aiosqlite 0.22.0 has only the private method, and awaits what it returns.
            request = getattr(super(), "stop", None) or super()._stop_running
            worker.reply = request()
            worker.stop_requested = True
            if opened:  # A failed open has had its own bounded wait for this worker.
                worker.workers.stopping(worker)
            return worker.reply

        _stop_running = stop

        async def close(self) -> None:
            """Return when the worker has ended. Cancelled, leave the end to the worker."""
            worker = self._worker
            worker.closes += 1
            try:
                if self._connection is not None:
                    try:
                        await self._execute(worker.close_native)
                    finally:
                        self.stop()
                if worker.stop_requested:
                    await worker.workers.until(lambda: worker.gone)
            finally:
                worker.closes -= 1
                worker.workers.settle(worker)

    return SingleStop


class _OpenFile:
    """Own the native handle until SQLAlchemy accepts it or the opening worker exits."""

    def __init__(
        self,
        factory: Callable[..., sqlite3.Connection],
        open_by: float,
        pass_on: Callable[[], None] = lambda: None,
    ) -> None:
        self.factory = factory
        self.open_by = open_by
        self.pass_on = pass_on
        self.loop = asyncio.get_running_loop()
        self.failed: asyncio.Future[None] = self.loop.create_future()
        self.error: Exception | None = None
        self.failed_at: float | None = None
        self.driver_thread: Thread | None = None
        self.run_entered = Event()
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

    def exited_before_run(self) -> bool:
        # Read entry after liveness so a fast run and exit cannot look like
        # a bootstrap failure, even when the factory itself was never called.
        thread = self.driver_thread
        return (
            thread is not None
            and thread.ident is not None
            and not thread.is_alive()
            and not self.run_entered.is_set()
        )

    def cannot_enter(self, physical: asyncio.Task[tuple[DBAPIConnection, float]]) -> bool:
        """Report a worker that died in bootstrap or that nothing will start any more."""
        thread = self.driver_thread
        if thread is None or thread.ident is None:
            return physical.done()
        return self.exited_before_run()

    async def wait_for_bootstrap(
        self, physical: asyncio.Task[tuple[DBAPIConnection, float]]
    ) -> None:
        # Let the physical task start the driver. Thread.start() can return before
        # tracing is installed. A dead thread with no run entry cannot own a handle.
        await asyncio.wait((physical,), timeout=0)
        while not physical.done() and not self.run_entered.is_set():
            if self.exited_before_run():
                raise StorageWorkerUnavailable()
            remaining = self.open_by - self.loop.time()
            if remaining <= 0:
                return
            await asyncio.wait((physical,), timeout=min(0.005, remaining))

    def enter(self) -> None:
        # The interpreter has installed this thread's trace function. Pass the start turn
        # on from here, because the caller's loop can be blocked or closed.
        self.run_entered.set()
        self.pass_on()

    def run_worker(self, run: Callable[[], None]) -> None:
        # The connect notification may never reach the loop, or the loop may already
        # be closed. Refuse a late handoff before the worker closes the handle it owns.
        try:
            run()
        finally:
            with self.lock:
                self.handle = None

    def handoff(self) -> bool:
        with self.lock:
            # The worker's finally block takes this same handle before closing it.
            if self.handle is None:
                return False
            self.handle = None
            return True

    def discard_unclaimed(self, physical: asyncio.Task[tuple[DBAPIConnection, float]]) -> None:
        if not physical.cancelled() and physical.exception() is None:
            self.discard(physical.result()[0])

    def discard(self, db: DBAPIConnection) -> None:
        driver: aiosqlite.Connection = cast(AdaptedConnection, db).driver_connection
        with self.lock:
            # _connect can install its retained result even after the worker exited.
            # Detach it before requesting stop. The worker alone owns the native close.
            driver._connection = None
            if self.handle is not None:
                _stop_method(driver)()


class _Driver(ModuleType):
    """Keep SQLAlchemy's SQLite adaptation and guard the lifetime of each worker."""

    def __init__(self, writer_wait: float) -> None:
        super().__init__("aiosqlite")
        self.workers = Workers(writer_wait)

    @property
    def Connection(self) -> type[Any]:
        # SQLAlchemy looks here for a stop before it relies on one.
        return _single_stop(aiosqlite.Connection)

    def __getattr__(self, name: str) -> Any:
        return getattr(aiosqlite, name)

    def connect(self, *args: Any, **kwargs: Any) -> aiosqlite.Connection:
        factory = kwargs.get("factory") or _native()
        worker = _Worker(self.workers)
        driver = aiosqlite.connect(*args, **{**kwargs, "factory": worker.opening(factory)})
        # Both supported driver versions construct the thread here and start it
        # only on await. Decorate this one instance before a queue item can run.
        try:
            thread = driver._thread
            if (
                not isinstance(thread, Thread)
                or thread.ident is not None
                or not callable(thread.run)
                or driver._connection is not None
                or not iscoroutinefunction(driver._execute)
            ):
                raise ConfigurationError(_DRIVER_LAYOUT)
            driver._connection = None  # Discard needs a writable native slot.
            _stop_method(driver)
            run = thread.run
            overrides = vars(thread)

            def guarded_run() -> None:
                target = run
                if isinstance(factory, _OpenFile):
                    factory.enter()
                    target = partial(factory.run_worker, run)
                # Release the per-instance override and its bound thread reference.
                del overrides["run"]
                worker.run(target)

            thread.run = guarded_run  # type: ignore[method-assign]
            if overrides.get("run") is not guarded_run or thread.run is not guarded_run:
                raise ConfigurationError(_DRIVER_LAYOUT)
            worker.thread = thread
            if isinstance(factory, _OpenFile):
                factory.driver_thread = thread
            layout: Any = type(driver)
            driver.__class__ = _single_stop(layout)
            driver._worker = worker  # type: ignore[attr-defined]
        except (AttributeError, TypeError):
            raise ConfigurationError(_DRIVER_LAYOUT) from None
        return driver


def dbapi(writer_wait: float = DEFAULT_WRITER_WAIT) -> AsyncAdapt_aiosqlite_dbapi:
    """Use SQLAlchemy's DB-API adapter with per-connection native ownership.

    Pass the timeout of the engine's connections in seconds. Its disposal has to outlast it.
    """
    return AsyncAdapt_aiosqlite_dbapi(_Driver(writer_wait), sqlite3)


def stopped_workers(engine: AsyncEngine) -> Workers | None:
    """Return the record of an engine that was created with dbapi()."""
    driver = getattr(engine.dialect.dbapi, "aiosqlite", None)
    return driver.workers if isinstance(driver, _Driver) else None


class CommitStamp:
    """A native return timestamp for one physical connection, without request state."""

    completed: float | None = None


def connect(
    startup: StartTurn,
    dialect: Dialect,
    record: ConnectionPoolEntry,
    args: tuple[Any, ...],
    params: dict[str, Any],
) -> DBAPIConnection:
    """Transfer an opened handle or report a worker failure, driver error or timeout."""
    if "factory" not in params:
        stamp = CommitStamp()
        record.info["eaief_commit"] = stamp

        class TimedConnection(_ClosesCursors, sqlite3.Connection):
            def commit(self) -> None:
                try:
                    super().commit()
                finally:
                    # Native commit finishes on the worker before aiosqlite wakes the loop.
                    stamp.completed = storage_timing.monotonic()

        params = {**params, "factory": TimedConnection}
    return await_only(_open(startup, dialect, args, params))


async def _open(
    startup: StartTurn, dialect: Dialect, args: tuple[Any, ...], params: dict[str, Any]
) -> DBAPIConnection:
    """Bound delivery and cleanup. A native call that never returns cannot be interrupted."""
    loop = asyncio.get_running_loop()
    open_by = loop.time() + params["timeout"]
    hard_stop = open_by + FAILED_OPEN_WAIT_SECONDS

    async def connect_physical() -> tuple[DBAPIConnection, float]:
        # The loop can stall between the admission and this first step. The driver
        # starts its thread below without yielding to the loop again.
        if not startup.holds(turn):
            raise TimeoutError(_OPEN_TIMEOUT)
        db = await greenlet_spawn(dialect.connect, *args, **{**params, "factory": opening})
        return db, loop.time()

    # Only one bootstrap in the process at a time, whichever engine or loop opens.
    # Native opens and all database operations can overlap. Queueing consumes the
    # existing open budget. The worker ends the turn when it enters its target. A caller
    # that stops waiting ends it only for a worker that can no longer do so.
    try:
        turn = await startup.acquire(open_by)
    except TimeoutError:
        raise TimeoutError(_OPEN_TIMEOUT) from None
    opening = _OpenFile(params["factory"], open_by, partial(startup.release, turn))
    try:
        if not startup.holds(turn):
            raise TimeoutError(_OPEN_TIMEOUT)
        physical = asyncio.create_task(connect_physical())
    except BaseException:
        startup.release(turn)
        raise

    waiters = (physical, opening.failed)
    try:
        await opening.wait_for_bootstrap(physical)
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
        if not opening.handoff():
            raise TimeoutError(_OPEN_TIMEOUT)
        return db
    except GeneratorExit:
        # A closed coroutine cannot wait. The collector can close it inside any lock of
        # this thread, so leave the turn to the worker and the claim's deadline, and a
        # late connection to the loop.
        with suppress(RuntimeError):  # The caller's loop has closed.
            physical.add_done_callback(opening.discard_unclaimed)
        raise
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

    def abandon() -> None:
        # No worker can end the turn, call the factory or acknowledge the queued connect
        # and 0.22.0's awaited stop.
        startup.release(turn)
        opening.started.set()
        physical.cancel()
        loop.call_soon(physical.cancel)

    async def close_unclaimed() -> None:
        try:
            db, _ = await physical
        except (Exception, asyncio.CancelledError):
            return
        opening.discard(db)

    # Joining the native worker and letting the driver shut down must progress in parallel.
    # Waiting on the group via asyncio.wait leaves it intact when a caller cancels its wait.
    owner = asyncio.create_task(close_unclaimed())
    tasks: list[asyncio.Future[None]] = [owner]
    lost = opening.cannot_enter(physical)
    if lost:
        abandon()
    else:
        tasks.append(loop.run_in_executor(None, finish_worker))
    cleanup = asyncio.gather(*tasks, return_exceptions=True)
    cancelled = failure if isinstance(failure, asyncio.CancelledError) else None
    with anyio.CancelScope(shield=True):
        while not cleanup.done():
            remaining = stop_by - loop.time()
            if remaining <= 0:
                break
            starting = not lost and not opening.run_entered.is_set()
            if starting and opening.cannot_enter(physical):
                # The worker died after its caller had stopped waiting for its entry.
                lost, starting = True, False
                abandon()
            try:
                await asyncio.wait(
                    (cleanup,), timeout=min(0.005, remaining) if starting else remaining
                )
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
                # Give a ready proxy's owner a turn to detach it and request worker exit.
                await asyncio.wait((owner,), timeout=0)
                if not owner.done():
                    # A missing physical/stop acknowledgement cannot keep an
                    # abandoned task attached to the caller's loop.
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

    async def configure(sql: str) -> CursorResult[Any]:
        # An interrupted driver operation can leave a close task waiting on a
        # stopped worker. Finish this statement, then honor the writer deadline
        # before sending another statement or starting a transaction.
        with anyio.CancelScope(shield=write):
            result = await connection.exec_driver_sql(sql)
        if write:
            await anyio.lowlevel.checkpoint_if_cancelled()
        return result

    # PRAGMA does not accept bind placeholders. SQLAlchemy passes the validated timeout to sqlite3
    # at connect time. Verify the effective value without interpolating any configuration into SQL.
    if (await configure("PRAGMA busy_timeout")).scalar_one() != timeout_ms:
        raise ConfigurationError("The SQLite busy timeout differs from the configured value.")
    await configure("PRAGMA foreign_keys=ON")
    if (await configure("PRAGMA journal_mode")).scalar_one() != "wal":
        raise ConfigurationError("Migrate a file-backed SQLite database with WAL before use.")
    with anyio.CancelScope(shield=write):
        await connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
