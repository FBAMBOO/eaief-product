"""Host-side stage spans: recorded without I/O, exported later under a bounded deadline.

A span is an observation of one executed stage attempt. The committed record of the
attempt is its ``StageCheckpoint``. The host exports buffered spans once an engine call (or
a tick of ``serve``) has returned, under one budget for that call; no export is awaited
between a stage's entry and the return of the adapter call, so neither a store transaction,
the fenced write nor a stage deadline waits on an exporter. Spans still buffered when the
process is killed are lost together.
"""

from collections.abc import Mapping
from datetime import datetime
from math import isfinite
from typing import Final, cast

import anyio

from eaief.kernel import errors
from eaief.kernel.clock import Clock
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, EAIEFError, OperationTimeout
from eaief.kernel.plugins import discover_plugins
from eaief.model import JsonObject, TelemetryPoint
from eaief.ports import Telemetry
from eaief.services.policy.enforcement import bounded_export

# What a stage attempt reported, when it did not end with an error.
OUTCOMES: Final = frozenset({"advanced", "waiting", "completed", "closing", "cancelled"})


def error_outcome(error: BaseException) -> str:
    """Name a failure by the framework's error hierarchy, never by its message."""
    if isinstance(error, TimeoutError):
        return OperationTimeout.__name__
    for kind in type(error).__mro__:
        if issubclass(kind, EAIEFError) and getattr(errors, kind.__name__, None) is kind:
            return str(kind.__name__)
    return EAIEFError.__name__


class StageSpans:
    """Record one span per executed stage attempt and export them outside transactions."""

    def __init__(
        self,
        telemetry: Telemetry,
        clock: Clock,
        seconds: float,
        names: Mapping[str, str],
    ) -> None:
        if not isfinite(seconds) or seconds <= 0:
            raise ConfigurationError("Choose a positive telemetry deadline.")
        self.telemetry = telemetry
        self.clock = clock
        self.seconds = seconds
        self.names = dict(names)
        self._pending: list[tuple[RequestContext, TelemetryPoint]] = []

    def start(self) -> tuple[datetime, float]:
        """Read the engine clock for the span time and a monotonic clock for its duration."""
        return self.clock.now(), anyio.current_time()

    def record(
        self,
        context: RequestContext,
        stage: str,
        started: tuple[datetime, float],
        *,
        task: str,
        run: str,
        iteration: int,
        attempt: int,
        outcome: str,
        trace: str,
    ) -> None:
        """Buffer a span. No I/O, so it is safe wherever the attempt ends."""
        if outcome not in OUTCOMES and getattr(errors, outcome, None) is None:
            outcome = EAIEFError.__name__
        point = TelemetryPoint(
            name=self.names[stage],
            time=started[0],
            value=max(0.0, anyio.current_time() - started[1]),
            attributes=JsonObject(
                {
                    "task_id": task,
                    "run_id": run,
                    "stage": stage,
                    "iteration": iteration,
                    "attempt": attempt,
                    "outcome": outcome,
                    "trace_id": trace,
                }
            ),
        )
        self._pending.append((context, point))

    async def flush(self) -> None:
        """Export buffered spans within one bounded budget; a failing exporter changes nothing."""
        if not self._pending:
            return
        pending, self._pending = self._pending, []
        with anyio.CancelScope(shield=True):
            deadline = anyio.current_time() + self.seconds
            telemetry = self.telemetry
            for context, point in pending:
                if anyio.current_time() >= deadline:
                    break

                async def export(
                    context: RequestContext = context, point: TelemetryPoint = point
                ) -> None:
                    await telemetry.span(context, point)

                await bounded_export(export, deadline)


def stage_spans(adapter: str, clock: Clock, seconds: float, names: Mapping[str, str]) -> StageSpans:
    """Resolve the configured ``eaief.telemetry`` plugin by name for the stage spans."""
    plugin = discover_plugins("eaief.telemetry").get(adapter)
    if plugin is None:
        raise ConfigurationError("The configured telemetry adapter is not installed.")
    return StageSpans(cast(Telemetry, plugin.factory({})), clock, seconds, names)
