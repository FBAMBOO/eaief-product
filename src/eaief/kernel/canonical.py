"""RFC 8785 canonical serialization and content addressing."""

from hashlib import sha256

import rfc8785
from pydantic import JsonValue

from .errors import InvalidValue


def canonical_json(value: JsonValue) -> bytes:
    """Serialize I-JSON as canonical UTF-8 bytes or raise InvalidValue."""
    try:
        return rfc8785.dumps(value)
    except (rfc8785.CanonicalizationError, UnicodeError, RecursionError):
        raise InvalidValue("The value cannot be represented as RFC 8785 canonical JSON.") from None


def digest(value: JsonValue) -> str:
    """Return the algorithm-qualified SHA-256 hash of the canonical JSON bytes."""
    return "sha256:" + sha256(canonical_json(value)).hexdigest()
