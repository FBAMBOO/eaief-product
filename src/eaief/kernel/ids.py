"""Typed identifiers with RFC 9562 UUIDv7 payloads."""

import re
from datetime import UTC, datetime, timedelta
from secrets import randbits
from threading import Lock
from uuid import UUID

from .clock import Clock, as_utc
from .errors import InvalidValue

_PREFIX = re.compile(r"[a-z][a-z0-9]*", re.ASCII)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MILLISECOND = timedelta(milliseconds=1)
_LOW_BITS = 62


def _check_prefix(prefix: str) -> None:
    if not isinstance(prefix, str) or not _PREFIX.fullmatch(prefix):
        raise InvalidValue("An identifier prefix must be a lowercase ASCII token.")


def parse_id(identifier: str, *, expected_prefix: str | None = None) -> UUID:
    """Read a canonical prefixed UUIDv7 or raise InvalidValue on a type or format mismatch."""
    if not isinstance(identifier, str):
        raise InvalidValue("An identifier must be a string.")
    prefix, _, payload = identifier.partition("_")
    _check_prefix(prefix)
    if expected_prefix is not None and prefix != expected_prefix:
        raise InvalidValue("The identifier has the wrong type prefix.")
    try:
        value = UUID(payload)
    except ValueError:
        raise InvalidValue("The identifier requires a UUIDv7 payload.") from None
    if value.version != 7 or str(value) != payload:
        raise InvalidValue("The identifier requires a canonical RFC 9562 UUIDv7.")
    return value


class IdGenerator:
    """Generate time-ordered identifiers within one instance, including on clock rollback."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._lock = Lock()
        self._millis = -1
        self._sequence = 0

    def new(self, prefix: str) -> str:
        """Issue an identifier for a lowercase prefix or raise InvalidValue on overflow."""
        _check_prefix(prefix)
        with self._lock:
            millis = (as_utc(self._clock.now()) - _EPOCH) // _MILLISECOND
            if not 0 <= millis < 1 << 48:
                raise InvalidValue("The instant is outside the UUIDv7 timestamp range.")
            if millis > self._millis:
                self._millis = millis
                # One spare bit gives a new millisecond room for at least 2**73 increments.
                self._sequence = randbits(73)
            elif self._sequence == (1 << 74) - 1:
                raise InvalidValue("The UUIDv7 sequence for this millisecond is exhausted.")
            else:
                self._sequence += 1
            rand_a, rand_b = divmod(self._sequence, 1 << _LOW_BITS)
            bits = self._millis << 80 | 7 << 76 | rand_a << 64 | 2 << 62 | rand_b
            return f"{prefix}_{UUID(int=bits)}"
