"""Keep only the independently observable, non-package parts of a context-backed input."""

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue, StorageIntegrity
from eaief.model.base import JsonObject


def wire_parts(wire: bytes, rendered: str) -> JsonObject:
    """Every supported wire format has one canonical JSON string for the one context message."""
    region = canonical_json(rendered)
    if wire.count(region) != 1:
        raise InvalidValue("The provider input must contain exactly one complete context message.")
    prefix, _, suffix = wire.partition(region)
    return JsonObject({"prefix": prefix.decode(), "suffix": suffix.decode()})


def restore_wire(parts: JsonObject, rendered: str) -> bytes:
    info = parts.unpack()
    prefix, suffix = info.get("prefix"), info.get("suffix")
    if (
        set(info) != {"prefix", "suffix"}
        or not isinstance(prefix, str)
        or not isinstance(suffix, str)
    ):
        raise StorageIntegrity("Invalid context input framing.")
    return prefix.encode() + canonical_json(rendered) + suffix.encode()
