"""Embedded analysis facade. Async and synchronous entry share a single set of services."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import ParamSpec, TypeVar, cast

from eaief.services.knowledge import FeedbackIntake, deliveries
from eaief.services.task_runtime import (
    Advance,
    Enforcement,
    Operations,
    Runtime,
    Settings,
    Tasks,
    installation,
)
from eaief.services.task_spans import stage_spans
from eaief.services.workflow import ConfigurationError, Disposition

from .stages import STAGES, destination, pipeline

P = ParamSpec("P")
T = TypeVar("T")
ANALYSIS = (
    "RUN-01",
    "RUN-02",
    "RUN-03",
    "RUN-04",
    "RUN-05",
    "RUN-08",
    "RUN-11",
    "RUN-12",
    "RUN-13",
    "RUN-18",
    "RUN-19",
    "RUN-20",
    "RUN-21",
)


class Engine:
    """Drive a configured analysis task until a durable wait or a governed outcome."""

    def __init__(self, config: Runtime) -> None:
        self.config = config
        names: tuple[str, ...] = ANALYSIS
        if config.actions:
            names = tuple(sorted((*ANALYSIS, "RUN-14", "RUN-15", "RUN-16", "RUN-17")))
        specs = pipeline(names, config.settings.control_mode, model=config.model is not None)

        def final(decision: str, disposition: str) -> Advance:
            end = destination(
                decision, cast(Disposition, disposition), config.settings.control_mode
            )
            if end.review or end.outcome is None:
                raise ConfigurationError("A delivery or review is still required.")
            return Advance(end.state, outcome=end.outcome)

        spans = stage_spans(
            config.telemetry,
            config.access.clock,
            config.telemetry_seconds,
            {name: row.span for name, row in STAGES.items() if row.within is None},
        )
        self.tasks = Tasks(config, tuple(spec.name for spec in specs), final, spans=spans)
        self.operations = Operations(config.access)
        self.requirements = config.enrichment.gate
        self.context = config.delivery.reader.context
        self.budget = config.calls.ledger
        self.policy = config.delivery.policy
        self.delivery = config.delivery
        self.catalogue = self.requirements.catalogue
        self.retrieval = config.enrichment.retrieval
        # Present access to the target is decided by the readers that serve it.
        self.feedback = FeedbackIntake(
            self.policy,
            {
                "task": self.tasks.read,
                "delivery": deliveries(self.policy, self.delivery.reader.read),
            },
        )

    @classmethod
    @asynccontextmanager
    async def open(
        cls,
        settings: Settings,
        location: str,
        configure: Callable[[Enforcement], Awaitable[Runtime]],
    ) -> AsyncIterator["Engine"]:
        """Open a host-selected, migrated store and close workers before disposing it."""
        async with installation(settings, location, configure) as config:
            engine = cls(config)
            try:
                yield engine
            finally:
                await engine.close()

    async def close(self) -> None:
        await self.tasks.close()

    def sync(self, operation: Callable[P, Awaitable[T]], *args: P.args, **kwargs: P.kwargs) -> T:
        """Call exactly the same operation in a private loop outside an async application."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise ConfigurationError("Use the async operation inside a running loop.")

        async def call() -> T:
            return await operation(*args, **kwargs)

        return asyncio.run(call())
