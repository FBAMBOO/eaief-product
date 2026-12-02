"""A bounded, ordered payload mapping language with no expression evaluation."""

import re

from pydantic import JsonValue

from eaief.kernel.errors import InvalidValue
from eaief.model import JsonObject
from eaief.model.base import Value
from eaief.model.payloads import validate_instance

from .definitions import Definition, bounded

FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}\Z", re.ASCII)
PARAMETERS = {
    "rename": {"op", "from", "to"},
    "drop": {"op", "field"},
    "default": {"op", "field", "value"},
    "constant": {"op", "field", "value"},
    "cast": {"op", "field", "to"},
}
LOSSLESS = {("integer", "string"), ("integer", "number"), ("boolean", "string")}


def field(step: dict[str, JsonValue], key: str) -> str:
    name = step.get(key)
    if not isinstance(name, str) or FIELD.fullmatch(name) is None:
        raise InvalidValue("A mapping field must be one unqualified payload property.")
    return name


def properties(schema: JsonObject) -> dict[str, JsonValue]:
    result = schema.unpack().get("properties", {})
    if not isinstance(result, dict):
        raise InvalidValue("The mapping needs declared object properties.")
    return result


def property_type(spec: JsonValue) -> str | None:
    value = spec.get("type") if isinstance(spec, dict) else None
    return value if isinstance(value, str) else None


class MappingPlan(Value):
    """Transform a copy in order. Missing optional fields stay absent unless explicitly supplied."""

    steps: tuple[JsonObject, ...]

    def check(self, source: Definition, target: Definition) -> None:
        """Type-check every operation before saving a plan, including operations on absent fields."""
        if len(self.steps) > 128:
            raise InvalidValue("A migration accepts at most 128 operations.")
        bounded(self.model_dump(mode="json"))
        available = properties(source.payload_schema)
        destination = properties(target.payload_schema)
        root = target.payload_schema.unpack()
        for item in self.steps:
            step = item.unpack()
            op = step.get("op")
            if not isinstance(op, str) or op not in PARAMETERS or step.keys() != PARAMETERS[op]:
                raise InvalidValue("Unknown migration operation or unexpected parameters.")
            name = field(step, "from" if op == "rename" else "field")
            if op in {"rename", "cast", "drop"} and name not in available:
                raise InvalidValue("The mapping names an undeclared source field.")
            if op == "drop":
                del available[name]
            elif op == "rename":
                new = field(step, "to")
                if new in available or new not in destination:
                    raise InvalidValue("A rename needs a fresh, declared destination field.")
                available[new] = available.pop(name)
            elif name not in destination:
                raise InvalidValue("The mapping names an undeclared destination field.")
            elif op == "cast":
                before, after = property_type(available[name]), field(step, "to")
                if after != property_type(destination[name]) or (
                    before != after and (before, after) not in LOSSLESS
                ):
                    raise InvalidValue(
                        "A cast must be lossless for the entire declared source type."
                    )
                available[name] = destination[name]
            else:
                # Reference the original property so its document-local references still resolve.
                validate_instance(
                    JsonObject(
                        {
                            "$ref": "#/properties/" + name,
                            **{k: root[k] for k in ("$defs", "properties") if k in root},
                        }
                    ),
                    step["value"],
                )
                if op == "constant" or name not in available:
                    available[name] = destination[name]

    def transform(self, source: Definition, target: Definition, payload: JsonObject) -> JsonObject:
        """Apply a registered plan and validate both endpoints. Runtime collisions are refused."""
        values = payload.unpack()
        validate_instance(source.payload_schema, values)
        for item in self.steps:
            step = item.unpack()
            op = step["op"]
            name = field(step, "from" if op == "rename" else "field")
            if op == "rename" and name in values:
                new = field(step, "to")
                if new in values:
                    raise InvalidValue("A rename would overwrite an existing payload field.")
                values[new] = values.pop(name)
            elif op == "drop":
                values.pop(name, None)
            elif op == "default":
                values.setdefault(name, step["value"])
            elif op == "constant":
                values[name] = step["value"]
            elif op == "cast" and name in values and step["to"] == "string":
                value = values[name]
                if isinstance(value, bool):
                    values[name] = "true" if value else "false"
                elif type(value) is int:
                    values[name] = str(value)
                elif not isinstance(value, str):
                    raise InvalidValue("The payload value cannot be cast losslessly.")
        validate_instance(target.payload_schema, values)
        return JsonObject(values)
