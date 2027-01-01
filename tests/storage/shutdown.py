"""Close a serving engine inside one real SQLite statement that ends only with the event loop."""

import asyncio
import threading
from time import monotonic

from sqlalchemy import event


class Closing:
    def __init__(self):
        self.release = threading.Event()
        self.workers = []
        self.sentinel = None

    async def during_notice(self, serving, database):
        """Close while the notice pass reads the store. PostgreSQL has no worker to hold."""
        loop, reading = asyncio.get_running_loop(), asyncio.Event()
        tick, passing = serving.tasks.notices.tick, None

        def hold(_):
            loop.call_soon_threadsafe(reading.set)
            self.release.wait()

        def before(connection, cursor, statement, *_):
            if asyncio.current_task() is passing and not self.workers and "SELECT" in statement:
                adapted = connection.connection.dbapi_connection
                self.workers.append(adapted.driver_connection._thread)
                adapted.run_async(lambda driver: driver.set_trace_callback(hold))

        async def observed():
            nonlocal passing
            passing = asyncio.current_task()
            result = await tick()
            if database.name != "sqlite":
                reading.set()
            return result

        async def last():
            # The runner cancels what is left when the loop ends. Only then may the read end.
            try:
                await loop.create_future()
            finally:
                self.release.set()

        serving.tasks.notices.tick = observed
        engine = database.store.engine.sync_engine
        if database.name == "sqlite":
            event.listen(engine, "before_cursor_execute", before)
        try:
            await reading.wait()
            self.sentinel = asyncio.create_task(last())
            started = monotonic()
            await serving.close()
            assert monotonic() - started < serving.tasks.config.close_seconds
            assert not serving.tasks._active
            assert not self.release.is_set() and all(w.is_alive() for w in self.workers)
            assert len(self.workers) == (database.name == "sqlite")
        finally:
            if self.sentinel is None:
                self.release.set()
            if database.name == "sqlite":
                event.remove(engine, "before_cursor_execute", before)


def until_loop_end():
    """A fixture body. Request it before any asynchronous fixture, so that it ends after the event loop."""
    case = Closing()
    yield case
    # Without a close there is nothing to check: a skipped case never reaches its body.
    ended_by_loop = case.sentinel is None or case.release.is_set()
    case.release.set()
    for worker in case.workers:
        worker.join(5)
    assert ended_by_loop and not any(worker.is_alive() for worker in case.workers)
