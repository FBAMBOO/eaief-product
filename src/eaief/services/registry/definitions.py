"""Version addresses, registration limits and conservative schema language inclusion."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import Literal, cast

from pydantic import Field, JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import JsonObject
from eaief.model.base import Positive, Text, Value
from eaief.model.information import Classification
from eaief.model.payloads import check_schema, registered_builtins

Compatibility = Literal["backward", "forward", "full", "breaking"]
SCALARS = frozenset({"string", "integer", "number", "boolean", "null"})
ANNOTATIONS = {"title", "description", "$comment"}


class TypeKey(Value):
    """Address a named semantic version within one tenant."""

    tenant: Text
    name: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,127}$")
    version: str = Field(pattern=r"^[1-9][0-9]{0,8}\.(0|[1-9][0-9]{0,8})$")

    @property
    def numbers(self) -> tuple[int, int]:
        major, minor = self.version.split(".")
        return int(major), int(minor)


class Definition(Value):
    """A Draft 2020-12 payload schema with its interpretation of named fields."""

    payload_schema: JsonObject
    identity_keys: tuple[Text, ...] = ()
    temporal_fields: tuple[Text, ...] = ()
    units: JsonObject | None = None
    classification: Classification | None = None

    def check(self) -> None:
        """Reject excessive structure before compiling or storing the definition."""
        fields = self.model_dump(mode="json")
        bounded(fields)
        check_schema(self.payload_schema)
        declared = self.payload_schema.unpack().get("properties", {})
        units = self.units.unpack() if self.units is not None else {}
        for names in (self.identity_keys, self.temporal_fields, tuple(units)):
            if len(set(names)) != len(names) or any(
                not isinstance(declared, dict) or name not in declared for name in names
            ):
                raise InvalidValue("Semantic annotations must identify distinct declared fields.")
        if any(not isinstance(value, str) or not value.strip() for value in units.values()):
            raise InvalidValue("Each unit must have a nonempty name.")


class RegisteredType(Value):
    """The immutable definition, numeric payload revision and registration decision."""

    key: TypeKey
    revision: Positive
    definition: Definition
    compatibility: Compatibility
    reason: Text


@lru_cache(maxsize=1)
def builtin_definitions() -> Mapping[str, JsonObject]:
    return MappingProxyType(dict(registered_builtins()))


def builtin(key: TypeKey) -> RegisteredType | None:
    schema = builtin_definitions().get(key.name)
    if key.version != "1.0" or schema is None:
        return None
    return initial_type(key, schema)


def initial_type(key: TypeKey, schema: JsonObject) -> RegisteredType:
    definition = Definition(payload_schema=schema)
    classification, reason = classify(None, definition)
    return RegisteredType(
        key=key, revision=1, definition=definition, compatibility=classification, reason=reason
    )


def bounded(value: JsonValue) -> None:
    """Limit both traversal work and the complete canonical size of registry inputs."""
    stack = [(value, 1)]
    seen = 0
    while stack:
        item, depth = stack.pop()
        seen += 1
        if depth > 32 or seen > 4096:
            raise InvalidValue(
                "Registry input exceeds the structure limit (32 levels, 4096 nodes)."
            )
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
    if len(canonical_json(value)) > 65536:
        raise InvalidValue("Registry input exceeds the size limit (65536 bytes).")


@dataclass(frozen=True)
class Shape:
    fields: dict[str, str]
    required: frozenset[str]
    open: bool


def shape(schema: JsonObject) -> Shape | str:
    root = schema.unpack()
    extra = root.keys() - (
        ANNOTATIONS | {"$schema", "type", "properties", "required", "additionalProperties"}
    )
    if extra:
        return "Unsupported object keyword: " + min(extra)
    if root.get("type") != "object" or not isinstance(root.get("additionalProperties", True), bool):
        return "Only object roots and boolean additionalProperties are compared."
    properties = root.get("properties", {})
    required = root.get("required", [])
    if not isinstance(properties, dict) or not isinstance(required, list):
        return "Properties or required are outside the comparison subset."
    fields = {}
    for key, spec in sorted(properties.items()):
        if not isinstance(spec, dict):
            return f"Unsupported property schema for {key}."
        unknown = spec.keys() - (ANNOTATIONS | {"type"})
        if unknown:
            return f"Unsupported property keyword at {key}: {min(unknown)}"
        kind = spec.get("type")
        if not isinstance(kind, str) or kind not in SCALARS:
            return f"Unsupported property type at {key}."
        fields[key] = kind
    if any(not isinstance(name, str) or name not in fields for name in required):
        return "Each required field must be declared for comparison."
    return Shape(
        fields, frozenset(cast(list[str], required)), root.get("additionalProperties") is not False
    )


def includes(outer: Shape, inner: Shape) -> bool:
    """Return whether every object admitted by inner is admitted by outer."""
    if not outer.required <= inner.required:
        return False
    if not outer.open and (inner.open or not inner.fields.keys() <= outer.fields.keys()):
        return False
    for key, expected in outer.fields.items():
        supplied = inner.fields.get(key)
        if supplied is None and not inner.open:
            continue
        if supplied != expected and (supplied, expected) != ("integer", "number"):
            return False
    return True


def classify(old: Definition | None, new: Definition) -> tuple[Compatibility, str]:
    """Decide both inclusion directions and preserve a reason for a conservative refusal."""
    after = shape(new.payload_schema)
    if isinstance(after, str):
        return "breaking", after
    if old is None:
        return "full", "Initial definition in the comparison subset."
    before = shape(old.payload_schema)
    if isinstance(before, str):
        return "breaking", before
    if old.model_dump(exclude={"payload_schema"}) != new.model_dump(exclude={"payload_schema"}):
        return "breaking", "Semantic annotations changed."
    backward, forward = includes(after, before), includes(before, after)
    if backward and forward:
        return "full", "Both revisions accept the same payloads."
    if backward:
        return "backward", "The new revision accepts all earlier payloads."
    if forward:
        return "forward", "The earlier revision accepts all new payloads."
    return "breaking", "Neither revision accepts all payloads of the other."
