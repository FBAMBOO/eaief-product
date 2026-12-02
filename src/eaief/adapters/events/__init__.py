"""At-least-once event delivery to application handlers and structured logs."""

import logging
from collections.abc import Awaitable, Callable
from math import isfinite

import anyio

from eaief.kernel.context import RequestContext
from eaief.kernel.errors import ConfigurationError, DeliveryFailed
from eaief.model import Event

Handler = Callable[[RequestContext, Event], Awaitable[None]]


def check_event(context: RequestContext, event: Event) -> None:
    """Reject an attempt to publish outside the dispatcher transaction's tenant."""
    if context.tenant != event.tenant:
        raise DeliveryFailed("Event unavailable.")


class InProcessSink:
    """Attempt every handler. Any failed acknowledgement leaves the event eligible for replay."""

    def __init__(self, handlers: tuple[Handler, ...], timeout: float = 5) -> None:
        if not handlers or not isfinite(timeout) or timeout <= 0:
            raise ConfigurationError("Configure handlers and a positive deadline.")
        self.handlers = handlers
        self.timeout = timeout

    async def publish(self, context: RequestContext, event: Event) -> None:
        check_event(context, event)
        failed = False
        for handler in self.handlers:
            try:
                with anyio.fail_after(self.timeout):
                    await handler(context, event)
                    await anyio.lowlevel.checkpoint()
            except Exception:
                failed = True
        if failed:
            raise DeliveryFailed("A handler did not acknowledge the event.")


class LogSink:
    """Emit only validated event identifiers and catalogue type as structured fields."""

    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger

    async def publish(self, context: RequestContext, event: Event) -> None:
        check_event(context, event)
        self.logger.info(
            "EAIEF event",
            extra={"event_id": event.id, "event_type": event.type, "event_subject": event.subject},
        )
