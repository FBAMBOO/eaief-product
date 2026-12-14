"""Optional, request-local storage observations. No SQL or request data crosses this port."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic as monotonic

_active: ContextVar["StorageTiming | None"] = ContextVar("storage_timing", default=None)


class StorageTiming:
    def __init__(self) -> None:
        self.elapsed: dict[str, float] = {}
        self.phase: str | None = None
        self.started = 0.0
        self.owner = asyncio.current_task()

    def enter(self, phase: str | None, at: float | None = None) -> None:
        if self.phase is None and phase is None:
            return
        now = monotonic() if at is None else at
        if self.phase is not None:
            self.elapsed[self.phase] = self.elapsed.get(self.phase, 0.0) + (now - self.started)
        self.phase = phase
        self.started = now

    @contextmanager
    def observe(self) -> Iterator[None]:
        parent = current_timing()
        token = _active.set(self)
        try:
            yield
        finally:
            _active.reset(token)
            self.enter(None)
            if parent is not None:
                for name, seconds in self.elapsed.items():
                    parent.elapsed[name] = parent.elapsed.get(name, 0.0) + seconds


def current_timing() -> StorageTiming | None:
    timing = _active.get()
    # Child tasks inherit context variables but own different transactions.
    return timing if timing is not None and timing.owner is asyncio.current_task() else None
