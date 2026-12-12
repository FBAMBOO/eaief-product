"""Validate bounded, untrusted Tool responses before they reach durable records."""

from collections.abc import Callable, Iterator, Mapping

from pydantic import JsonValue, SecretStr

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import Capability, Execution, JsonObject, Receipt
from eaief.model.payloads import validate_instance
from eaief.ports.tool_dispatch import ToolOutcomeUnknown


def _strings(value: JsonValue) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)


def retainable(value: JsonObject, maximum: int, credentials: Mapping[str, SecretStr]) -> bool:
    document = value.unpack()
    if len(canonical_json(document)) > maximum:
        return False
    secrets = tuple(secret.get_secret_value() for secret in credentials.values())
    return not any(secret in word for word in _strings(document) for secret in secrets)


def tool_report(
    row: Execution,
    result: Execution | Receipt,
    capability: Capability,
    maximum: int,
    credentials: Mapping[str, SecretStr],
) -> JsonObject:
    if (
        not isinstance(result, Execution)
        or result.id != row.id
        or result.tenant != row.tenant
        or result.fence != row.fence
        or result.intent != row.intent
        or result.idempotency_key != row.idempotency_key
        or result.plan != row.plan
        or result.decision != row.decision
        or result.approvals != row.approvals
        or result.compensates != row.compensates
        or result.output is None
    ):
        raise ToolOutcomeUnknown()
    envelope = result.output.unpack()
    if set(envelope) != {"value"} or not retainable(result.output, maximum, credentials):
        raise InvalidValue("The tool output cannot be retained.")
    validate_instance(capability.output_schema, envelope["value"])
    return JsonObject({"value": envelope["value"], "untrusted": True})


def definite_refusal(
    evidence: JsonObject,
    predicate: Callable[[JsonObject], bool] | None,
    maximum: int,
    credentials: Mapping[str, SecretStr],
) -> bool:
    if predicate is None or not retainable(evidence, maximum, credentials):
        return False
    try:
        return predicate(evidence) is True
    except Exception:
        return False
