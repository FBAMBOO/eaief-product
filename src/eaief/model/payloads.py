"""Versioned JSON Schema payload definitions and local-only payload resolution."""

import json
from functools import lru_cache
from importlib.resources import files
from typing import Self, cast

from jsonschema import Draft202012Validator, SchemaError
from pydantic import JsonValue, ValidationInfo, model_validator
from referencing import Registry
from referencing.exceptions import Unresolvable

from eaief.kernel.errors import InvalidValue, UnknownPayloadType

from .base import JsonObject, Positive, Revision, Text, Value

DIALECT = "https://json-schema.org/draft/2020-12/schema"


@lru_cache(maxsize=128)
def _validator(schema: JsonObject) -> Draft202012Validator:
    document = schema.unpack()
    if document.get("$schema", DIALECT) != DIALECT:
        raise InvalidValue("Payload definitions require JSON Schema Draft 2020-12.")
    try:
        Draft202012Validator.check_schema(document)
    except SchemaError:
        raise InvalidValue("Invalid payload schema.") from None
    # Supply an empty registry so external references never cause network I/O.
    return Draft202012Validator(document, registry=Registry())


def check_schema(schema: JsonObject) -> None:
    """Validate a local Draft 2020-12 definition before accepting configuration."""
    _validator(schema)


def validate_instance(schema: JsonObject, value: object) -> None:
    """Check a JSON value using only the supplied schema and its local references."""
    try:
        valid = _validator(schema).is_valid(value)
    except (Unresolvable, RecursionError):
        raise InvalidValue("The payload schema contains an unresolvable reference.") from None
    if not valid:
        raise InvalidValue("Payload does not satisfy its type definition.")


class TypeDefinition(Revision):
    """Define one revision of a tenant's payload type and its semantic annotations."""

    prefix = "typ"
    type_id: Text
    payload_schema: JsonObject
    identity_keys: tuple[Text, ...] = ()
    temporal_fields: tuple[Text, ...] = ()
    units: JsonObject | None = None
    classification: Text | None = None

    @model_validator(mode="after")
    def _check_schema(self) -> Self:
        _validator(self.payload_schema)
        return self


@lru_cache(maxsize=1)
def builtin_types() -> tuple[tuple[str, JsonObject], ...]:
    """Load the packaged first revisions of the built-in payload definitions."""
    resource = files(__package__).joinpath("data", "payloads.json")
    schemas = cast(dict[str, dict[str, JsonValue]], json.loads(resource.read_bytes()))
    return tuple((name, JsonObject(schema)) for name, schema in sorted(schemas.items()))


SOURCE_DOCUMENT = "eaief.source_document"
_DOCUMENT_SCHEMA = JsonObject(
    {
        "type": "object",
        "additionalProperties": False,
        "required": ["media_type", "segments"],
        "properties": {
            "media_type": {"type": "string", "minLength": 1},
            "segments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["locator", "text", "trust"],
                    "properties": {
                        "locator": {"type": "string", "minLength": 1},
                        "text": {"type": "string"},
                        "trust": {"const": "untrusted"},
                    },
                },
            },
        },
    }
)


class PayloadRegistry:
    """Resolve exact tenant/type/revision triples with portable built-ins at revision one."""

    def __init__(self, *definitions: TypeDefinition) -> None:
        self._builtins = {**dict(builtin_types()), SOURCE_DOCUMENT: _DOCUMENT_SCHEMA}
        self._definitions: dict[tuple[str, str, int], JsonObject] = {}
        for definition in definitions:
            key = (definition.tenant, definition.type_id, definition.revision)
            if key in self._definitions or (
                definition.revision == 1 and definition.type_id in self._builtins
            ):
                raise InvalidValue("Duplicate payload type revision.")
            self._definitions[key] = definition.payload_schema

    def validate(self, tenant: str, type_id: str, revision: int, payload: JsonObject) -> None:
        """Validate the payload or raise UnknownPayloadType or InvalidValue without I/O."""
        schema = self._definitions.get((tenant, type_id, revision))
        if schema is None and revision == 1:
            schema = self._builtins.get(type_id)
        if schema is None:
            raise UnknownPayloadType("No schema for the requested payload type revision.")
        validate_instance(schema, payload.unpack())


class TypedPayload(Value):
    """Name the exact payload type revision. Its owning object supplies the tenant."""

    type_id: Text
    type_revision: Positive
    content: JsonObject

    def validate_for(self, tenant: str, info: ValidationInfo) -> None:
        """Check against the caller's registry, or the bundled types when none is supplied."""
        registry = info.context
        if registry is None:
            registry = _default_registry()
        if not isinstance(registry, PayloadRegistry):
            raise InvalidValue("Expected a payload registry as validation context.")
        registry.validate(tenant, self.type_id, self.type_revision, self.content)


@lru_cache(maxsize=1)
def _default_registry() -> PayloadRegistry:
    return PayloadRegistry()
