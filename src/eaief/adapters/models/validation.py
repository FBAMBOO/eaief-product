"""Verify complete, untrusted model text and proposed tool arguments locally."""

import json
from collections.abc import Sequence
from typing import Never, cast

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import Capability, JsonObject
from eaief.model.payloads import validate_instance


class InvalidModelOutput(InvalidValue):
    """Preserve the received content for the governed observation, outside the public error."""

    code = "invalid-model-output"
    title = "Invalid model output"

    def __init__(self, detail: str, raw_output: str) -> None:
        self.raw_output = raw_output
        super().__init__(detail)


def _object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    value: dict[str, JsonValue] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate object key.")
        value[key] = item
    return value


def reject_json_constant(_: str) -> Never:
    raise ValueError("Non-JSON number.")


def decode_json(raw: str) -> JsonValue:
    """Decode a provider's exact I-JSON value without losing repeated keys or non-finite numbers."""
    try:
        value = cast(
            JsonValue,
            json.loads(raw, object_pairs_hook=_object, parse_constant=reject_json_constant),
        )
        # The revision store holds I-JSON. Reject overflow, unpaired surrogates and unsafe
        # integers before a successful validation can escape the observation boundary.
        canonical_json(value)
        return value
    except (InvalidValue, ValueError, RecursionError):
        pass
    raise InvalidModelOutput("The model response is not an I-JSON value.", raw)


def _validated(raw: str, schema: JsonObject) -> JsonValue:
    value = decode_json(raw)
    try:
        validate_instance(schema, value)
        return value
    except InvalidValue:
        pass
    raise InvalidModelOutput("The model response does not satisfy the requested schema.", raw)


def validate_output(raw: str, schema: JsonObject | None) -> None:
    """Withhold a structured result unless its unchanged text is a valid schema instance."""
    if schema is not None:
        _validated(raw, schema)


def tool_arguments(offered: Sequence[Capability], name: str, raw: str) -> JsonObject:
    """Decode a proposed call as data after matching its exact tool name and schema."""
    matches = [tool for tool in offered if tool.name == name]
    if len(matches) != 1:
        raise InvalidModelOutput("The proposed tool does not identify one offered capability.", raw)
    value = _validated(raw, matches[0].input_schema)
    if not isinstance(value, dict):
        raise InvalidModelOutput("The proposed tool arguments must be an object.", raw)
    return JsonObject(value)
