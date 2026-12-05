"""Configured backoff for explicit, transient provider responses."""

import json
import math
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

import anyio

from eaief.kernel.errors import ConfigurationError


def retryable_status(status: int, error_body: bytes) -> bool:
    if status == 429:
        # The same HTTP status also represents insufficient quota. A message is not a code.
        try:
            value = json.loads(error_body)
        except (ValueError, RecursionError):
            return False
        error = value.get("error") if isinstance(value, dict) else None
        return isinstance(error, dict) and error.get("code") == "rate_limit_exceeded"
    return status in (500, 502, 503, 504)


def messages_retryable_status(status: int, error_body: bytes) -> bool:
    if status != 429:
        return status in (500, 502, 503, 504, 529)
    try:
        body = json.loads(error_body)
    except (ValueError, RecursionError):
        return False
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict) or error.get("type") != "rate_limit_error":
        return False
    details = error.get("details", {})
    return (
        isinstance(details, dict)
        and "error_code" not in details
        and ("code" not in error or error["code"] == "rate_limit_exceeded")
    )


def retry_after(value: str | None, now: datetime) -> float:
    """A valid delay or HTTP date sets a minimum. An enormous value cannot trigger a wait."""
    if value is None:
        return 0.0
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return float(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0.0, (date - now).total_seconds())
    except (TypeError, ValueError, OverflowError):
        pass
    return 0.0


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int
    initial_delay: float
    max_delay: float
    jitter: Callable[[], float] = random.random
    sleep: Callable[[float], Awaitable[None]] = anyio.sleep

    def __post_init__(self) -> None:
        if (
            type(self.max_retries) is not int
            or self.max_retries < 0
            or not all(math.isfinite(v) for v in (self.initial_delay, self.max_delay))
            or not 0 < self.initial_delay <= self.max_delay
        ):
            raise ConfigurationError(
                "Configure a nonnegative retry count and finite positive backoff."
            )

    def delay(self, backoff: float, minimum: float) -> float:
        sample = self.jitter()
        if not math.isfinite(sample) or not 0 <= sample <= 1:
            raise ConfigurationError("Retry jitter must supply a fraction between zero and one.")
        return max(minimum, backoff * sample)
