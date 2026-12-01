"""UTC clock port and its system and controllable implementations."""

from datetime import UTC, datetime, timedelta
from typing import Protocol

from .errors import InvalidValue


def as_utc(instant: datetime) -> datetime:
    """Normalize an aware instant to UTC, rejecting an unspecified timezone."""
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise InvalidValue("An instant requires a timezone.")
    return instant.astimezone(UTC)


class Clock(Protocol):
    """Source of aware UTC instants with microsecond precision."""

    def now(self) -> datetime:
        """Return the current instant."""
        ...


class SystemClock:
    """Read the system time in UTC."""

    def now(self) -> datetime:
        """Return the current aware UTC instant."""
        return datetime.now(UTC)


class ControllableClock:
    """A clock that moves only when the caller sets or advances it."""

    def __init__(self, instant: datetime) -> None:
        self.set(instant)

    def now(self) -> datetime:
        """Return the configured instant."""
        return self._instant

    def set(self, instant: datetime) -> None:
        """Set the instant, rejecting naive datetimes."""
        self._instant = as_utc(instant)

    def advance(self, delta: timedelta) -> None:
        """Move the instant by a signed duration."""
        self._instant += delta
