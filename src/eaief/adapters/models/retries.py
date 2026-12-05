"""Configured backoff for explicit, transient provider responses."""

import math
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

import anyio
from pydantic import JsonValue

from eaief.kernel.errors import ConfigurationError

from .validation import InvalidModelOutput, decode_json


def _provider_error(error_body: bytes) -> dict[str, JsonValue] | None:
    try:
        document = decode_json(error_body.decode("utf-8"))
    except (UnicodeDecodeError, InvalidModelOutput):
        return None
    error = document.get("error") if isinstance(document, dict) else None
    return error if isinstance(error, dict) else None


def retryable_status(status: int, error_body: bytes) -> bool:
    if status == 429:
        # The same HTTP status also represents insufficient quota. A message is not a code.
        error = _provider_error(error_body)
        return error is not None and error.get("code") == "rate_limit_exceeded"
    return status in (500, 502, 503, 504)


def messages_retryable_status(status: int, error_body: bytes) -> bool:
    if status != 429:
        return status in (500, 502, 503, 504, 529)
    error = _provider_error(error_body)
    if error is None or error.get("type") != "rate_limit_error":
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
