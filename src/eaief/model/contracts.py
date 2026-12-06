"""Deterministic contract generation and comparison of published wire shapes."""

import json
import shutil
from collections.abc import Sequence
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, cast

from jsonschema import Draft202012Validator, SchemaError
from pydantic import JsonValue
from pydantic.json_schema import models_json_schema

from eaief.kernel.errors import InvalidValue
from eaief.kernel.refs import REF_KINDS

from . import CONTRACT_MODELS
from .base import UUID7, JSONSchema, Revision, Value
from .events import _SUBJECT_PREFIX, EVENTS
from .payloads import DIALECT, builtin_types

VERSION = 4
BUNDLE = "eaief.v3.schema.json"
CATALOGUE = "event_catalog.json"
Compatibility = Literal["compatible", "breaking"]


def _event_name(event: str) -> str:
    return "Event" + "".join(
        word.title() for part in event.split(".")[1:3] for word in part.split("_")
    )


def _ref(name: str) -> JSONSchema:
    return {"$ref": f"#/$defs/{name}"}


def contract_bundle(models: Sequence[type[Value]] = CONTRACT_MODELS) -> JSONSchema:
    """Build the Draft 2020-12 bundle for these models without reading a checkout."""
    _, schema = models_json_schema([(model, "validation") for model in models])
    definitions = schema["$defs"]
    for model in models:
        if issubclass(model, Revision):
            definition = definitions[model.__name__]
            definition["properties"]["id"]["pattern"] = f"^{model.prefix}_{UUID7}$"
            # The constructor may calculate a missing digest. Persisted wire records carry it.
            definition["required"].append("digest")
    if "Ref" in definitions:
        fields = definitions["Ref"]["properties"]
        fields["kind"]["enum"] = sorted(REF_KINDS)
        fields["id"]["pattern"] = f"^[a-z][a-z0-9]*_{UUID7}$"
        fields["revision"]["minimum"] = 1
        fields["tenant"]["pattern"] = r"\S"
    if "SufficiencyReport" in definitions:
        # Preserve the published profiled wire form. EvaluateGate has one result contract
        # over disjoint wire forms of the same persisted record kind.
        profiled = definitions["SufficiencyReport"]
        absent = deepcopy(profiled)
        del absent["properties"]["profile"]
        absent["properties"]["decision"] = {"const": "not_evaluated"}
        absent["properties"]["unevaluated_reason"] = {
            "enum": ["derivation_off", "derivation_denied", "derivation_unavailable"]
        }
        absent["required"].append("unevaluated_reason")
        for field in ("gaps", "evidence", "assessments", "conditions", "awaited_input"):
            absent["properties"][field]["maxItems"] = 0
        profiled["properties"]["profile"] = profiled["properties"]["profile"]["anyOf"][0]
        profiled["required"].append("profile")
        definitions["EvaluateGateResult"] = {
            "oneOf": [
                {
                    "allOf": [
                        _ref("SufficiencyReport"),
                        {
                            "if": {"properties": {"decision": {"const": "ready"}}},
                            "then": {
                                "properties": {
                                    "gaps": {"maxItems": 0},
                                    "conditions": {"maxItems": 0},
                                }
                            },
                        },
                        {
                            "if": {"properties": {"decision": {"const": "conditional"}}},
                            "then": {"properties": {"conditions": {"minItems": 1}}},
                        },
                        {
                            "if": {"properties": {"decision": {"enum": ["conditional", "ready"]}}},
                            "then": {
                                "properties": {
                                    "assessments": {
                                        "not": {
                                            "contains": {
                                                "properties": {"hard": {"const": True}},
                                                "anyOf": [
                                                    {"properties": {"state": {"const": "gap"}}},
                                                    {
                                                        "required": ["gap"],
                                                        "properties": {"gap": {"type": "object"}},
                                                    },
                                                ],
                                            }
                                        }
                                    }
                                }
                            },
                        },
                        {
                            "if": {"required": ["unevaluated_reason"]},
                            "then": {
                                "properties": {
                                    "decision": {"const": "not_evaluated"},
                                    "unevaluated_reason": {"const": "empty_profile"},
                                }
                            },
                        },
                    ]
                },
                absent,
            ]
        }
    if "TypedPayload" in definitions:
        conditions = []
        for name, schema_value in builtin_types():
            key = f"Payload_{name}"
            definitions[key] = {"$id": f"urn:eaief:payload:{name}:1", **schema_value.unpack()}
            conditions.append(
                {
                    "if": {
                        "properties": {"type_id": {"const": name}, "type_revision": {"const": 1}}
                    },
                    "then": {"properties": {"content": _ref(key)}},
                }
            )
        definitions["TypedPayload"]["allOf"] = conditions
    if "Event" in definitions:
        # Each event validates by itself and through the general Event contract, with no recursion.
        envelope = definitions.pop("Event")
        envelope["required"] = sorted(
            set(envelope["required"]) | {"specversion", "datacontenttype"}
        )
        envelope["properties"]["source"]["format"] = "uri-reference"
        definitions["EventEnvelope"] = envelope
        variants = []
        for wire_type, spec in sorted(EVENTS.items()):
            name = _event_name(wire_type)
            variant = "RevisionNotice" if spec.previous is None else "StateChange"
            data: JSONSchema = _ref(variant)
            if spec.previous is not None:
                data["properties"] = {
                    "previous": {"const": spec.previous},
                    "current": {"const": spec.current},
                }
            definitions[name] = {
                "allOf": [_ref("EventEnvelope")],
                "properties": {
                    "type": {"const": wire_type},
                    "subject": {"pattern": f"^{_SUBJECT_PREFIX[spec.aggregate]}_{UUID7}$"},
                    "data": data,
                },
            }
            variants.append(_ref(name))
        definitions["Event"] = {"oneOf": variants, "title": "Event"}
    return {
        "$schema": DIALECT,
        "$id": f"urn:eaief:contracts:{VERSION}",
        "x-contract-version": VERSION,
        "$defs": definitions,
    }


def _bytes(document: JSONSchema) -> bytes:
    return (
        json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def generated_files(models: Sequence[type[Value]] = CONTRACT_MODELS) -> dict[str, bytes]:
    """Render both UTF-8/LF contract files with a final newline and stable order."""
    catalogue: JSONSchema = {
        "specversion": "1.0",
        "events": {kind: f"{BUNDLE}#/$defs/{_event_name(kind)}" for kind in sorted(EVENTS)},
    }
    return {BUNDLE: _bytes(contract_bundle(models)), CATALOGUE: _bytes(catalogue)}


def export_contracts(directory: Path) -> None:
    """Write both contracts to a directory, reporting filesystem failures to the caller."""
    rendered = generated_files()
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as temporary:
        staging = Path(temporary)
        previous = staging / "previous"
        previous.mkdir()
        for name, content in rendered.items():
            destination = directory / name
            staged = staging / name
            staged.write_bytes(content)
            if destination.exists():
                shutil.copy2(destination, previous / name)
                shutil.copymode(destination, staged)
        installed = []
        try:
            for name in rendered:
                (staging / name).replace(directory / name)
                installed.append(name)
        except OSError:
            for name in reversed(installed):
                original = previous / name
                if original.exists():
                    original.replace(directory / name)
                else:
                    (directory / name).unlink()
            raise


def drift(directory: Path, models: Sequence[type[Value]] = CONTRACT_MODELS) -> tuple[str, ...]:
    """List every missing or byte-different generated file, leaving the directory untouched."""
    return tuple(
        name
        for name, data in generated_files(models).items()
        if not (directory / name).is_file() or (directory / name).read_bytes() != data
    )


_ANNOTATIONS = {"title", "description", "examples", "default", "$comment"}


def _same(left: JsonValue, right: JsonValue) -> bool:
    # JSON booleans do not compare equal to JSON numbers.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _compatible(old: JsonValue, new: JsonValue) -> bool:
    if _same(old, new):
        return True
    if not isinstance(old, dict) or not isinstance(new, dict):
        return new is True or old is False
    for key in (old.keys() | new.keys()) - _ANNOTATIONS:
        before = old.get(key)
        after = new.get(key)
        if key in ("properties", "$defs"):
            old_fields = before if isinstance(before, dict) else {}
            new_fields = after if isinstance(after, dict) else {}
            if not all(
                name in new_fields and _compatible(field, new_fields[name])
                for name, field in old_fields.items()
            ):
                return False
        elif key == "required":
            if sorted(cast(list[str], before or [])) != sorted(cast(list[str], after or [])):
                return False
        elif (
            key in ("enum", "anyOf", "oneOf")
            and isinstance(before, list)
            and isinstance(after, list)
        ):
            # An additional overlapping oneOf alternative can invalidate a previously valid record.
            if key == "oneOf" and len(after) != len(before):
                return False
            if not all(any(_same(a, b) for b in after) for a in before):
                return False
        elif key in ("items", "additionalProperties") and key in old and key in new:
            if not _compatible(before, after):
                return False
        elif key not in old or key not in new or not _same(before, after):
            return False
    return True


def compatibility(previous: JSONSchema, candidate: JSONSchema) -> Compatibility:
    """Classify a published shape change conservatively. Unrecognised changes are breaking."""
    return "compatible" if _compatible(previous, candidate) else "breaking"


def read_bundle(path: Path) -> JSONSchema:
    """Read a schema bundle or raise InvalidValue for malformed input."""
    try:
        value = json.loads(path.read_bytes())
    except (ValueError, UnicodeError):
        raise InvalidValue("Invalid JSON in schema bundle.") from None
    if not isinstance(value, dict) or not isinstance(value.get("$defs"), dict):
        raise InvalidValue("A schema bundle requires a $defs object.")
    try:
        Draft202012Validator.check_schema(value)
    except SchemaError:
        raise InvalidValue("Invalid schema in contract bundle.") from None
    return cast(JSONSchema, value)
