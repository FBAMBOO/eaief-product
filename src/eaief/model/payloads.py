"""Versioned JSON Schema payload definitions and local-only payload resolution."""

import json
from functools import lru_cache
from importlib.resources import files
from typing import Self, cast

from jsonschema import Draft202012Validator, SchemaError
from pydantic import JsonValue, ValidationInfo, model_validator
from referencing import Registry
from referencing.exceptions import Unresolvable

from eaief.kernel.canonical import digest
from eaief.kernel.errors import InvalidValue, UnknownPayloadType

from .base import JsonObject, Positive, Revision, Text, Value

DIALECT = "https://json-schema.org/draft/2020-12/schema"


def check_schema(schema: JsonObject) -> None:
    """Run the full Draft 2020-12 meta-schema check for a submitted definition."""
    document = schema.unpack()
    if document.get("$schema", DIALECT) != DIALECT:
        raise InvalidValue("Payload definitions require JSON Schema Draft 2020-12.")
    try:
        Draft202012Validator.check_schema(document)
    except SchemaError:
        raise InvalidValue("Invalid payload schema.") from None


@lru_cache(maxsize=128)
def _validator(schema: JsonObject) -> Draft202012Validator:
    check_schema(schema)
    # Supply an empty registry so external references never cause network I/O.
    return Draft202012Validator(schema.unpack(), registry=Registry())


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
        if self.revision != 1 or self.payload_schema != _packaged_schemas().get(self.type_id):
            _validator(self.payload_schema)
        return self


@lru_cache(maxsize=1)
def builtin_types() -> tuple[tuple[str, JsonObject], ...]:
    """Load the packaged first revisions of the built-in payload definitions."""
    resource = files(__package__).joinpath("data", "payloads.json")
    schemas = cast(dict[str, dict[str, JsonValue]], json.loads(resource.read_bytes()))
    return tuple((name, JsonObject(schema)) for name, schema in sorted(schemas.items()))


SOURCE_DOCUMENT = "eaief.source_document"


@lru_cache(maxsize=1)
def registered_builtins() -> tuple[tuple[str, JsonObject], ...]:
    """Return every packaged definition available at payload revision one."""
    data = files(__package__).joinpath("data")
    document = JsonObject(json.loads(data.joinpath("source_document.json").read_bytes()))
    catalogue = json.loads(data.joinpath("catalogue_payloads.json").read_bytes())
    return (
        *builtin_types(),
        (SOURCE_DOCUMENT, document),
        *((name, JsonObject(schema)) for name, schema in sorted(catalogue.items())),
    )


def _verify_packaged(
    schemas: tuple[tuple[str, JsonObject], ...], recorded: dict[str, str]
) -> dict[str, JsonObject]:
    verified = dict(schemas)
    if (
        len(verified) != len(schemas)
        or {name: digest(schema.unpack()) for name, schema in schemas} != recorded
    ):
        raise InvalidValue("The packaged payload schemas disagree with their recorded digests.")
    return verified


@lru_cache(maxsize=1)
def _packaged_schemas() -> dict[str, JsonObject]:
    resource = files(__package__).joinpath("data", "payload_schema_digests.json")
    return _verify_packaged(registered_builtins(), json.loads(resource.read_bytes()))


class PayloadRegistry:
    """Resolve exact tenant/type/revision triples with portable built-ins at revision one."""

    def __init__(self, *definitions: TypeDefinition) -> None:
        self._builtins = dict(registered_builtins())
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
