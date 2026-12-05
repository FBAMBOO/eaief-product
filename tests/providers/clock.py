"""An injectable monotonic clock that wakes the registered scopes on advance."""

from contextlib import contextmanager

import anyio

from eaief.adapters.http import DeadlineClock


class ManualTime:
    def __init__(self):
        self.now = 0.0
        self.timers = {}
        self.clock = DeadlineClock(lambda: self.now, self.after)

    @contextmanager
    def after(self, seconds):
        with anyio.CancelScope() as scope:
            self.timers[scope] = self.now + seconds
            try:
                yield
            finally:
                del self.timers[scope]
        if scope.cancel_called:
            raise TimeoutError

    def advance(self, seconds):
        self.now += seconds
        for scope, deadline in tuple(self.timers.items()):
            if deadline <= self.now:
                scope.cancel()
