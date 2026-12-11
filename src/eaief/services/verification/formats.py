"""Governed, immutable pointer declarations for a specific registered payload revision."""

import re
from dataclasses import dataclass

from pydantic import JsonValue

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.context import RequestContext
from eaief.kernel.errors import InvalidValue, StorageConflict, StorageIntegrity
from eaief.model import AuthorityScope, JsonObject, RecordFormat, Validity
from eaief.ports import SecurityUnit
from eaief.services.policy import Enforcement
from eaief.services.registry import TypeKey
from eaief.services.registry.catalog import resolve, tenant_ref


def tokens(pointer: str) -> tuple[str, ...]:
    """Decode RFC 6901 tokens once, including the empty key and the root pointer."""
    if not pointer:
        return ()
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        raise InvalidValue("Malformed JSON Pointer.")
    return tuple(p.replace("~1", "/").replace("~0", "~") for p in pointer[1:].split("/"))


def select_pointer(document: JsonValue, pointer: str) -> JsonValue:
    value = document
    for key in tokens(pointer):
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif (
            isinstance(value, list)
            and re.fullmatch(r"0|[1-9][0-9]*", key)
            and len(key) <= len(str(len(value)))
            and int(key) < len(value)
        ):
            value = value[int(key)]
        else:
            raise InvalidValue("Pointer does not identify a value.")
    return value


def validate_format(format: RecordFormat, record_schema: JsonObject) -> None:
    roles = {
        "subjects": "array",
        "predicate": "string",
        "conclusion": None,
        "status": "string",
        "authority": "object",
        "validity": "object",
    }
    paths = [getattr(format, key) for key in roles]
    if len(set(paths)) != len(paths):
        raise InvalidValue("Each record format role requires its own selector.")
    root = record_schema.unpack()
    for role, kind in roles.items():
        path = tokens(getattr(format, role))
        if role in ("authority", "validity"):
            if path != (role,):
                raise InvalidValue("Authority and validity come from the governed envelope.")
            continue
        if not path or path[0] != "record" or len(path) < 2:
            raise InvalidValue("A record selector must name a registered member.")
        schema = _declared_schema(root, path[1:])
        if kind is not None and schema.get("type") != kind:
            raise InvalidValue("Record selector has the wrong registered type.")
        if role == "subjects" and "items" in schema and schema["items"] is not True:
            element_type = _declared_schema(root, (*path[1:], "0")).get("type")
            if element_type not in (None, "string") and not (
                isinstance(element_type, list) and "string" in element_type
            ):
                raise InvalidValue("The registered subject array must admit string identifiers.")

    if format.numeric:
        root_path = tokens(format.conclusion)
        for selector in (*format.numeric.operands, format.numeric.unit):
            path = tokens(selector)
            if path[: len(root_path)] != root_path or len(path) <= len(root_path):
                raise InvalidValue("A numeric selector must address a captured conclusion member.")
            kind_at_path = _declared_schema(root, path[1:]).get("type")
            expected = (
                {"string"} if selector == format.numeric.unit else {"integer", "number", "string"}
            )
            if not isinstance(kind_at_path, str) or kind_at_path not in expected:
                raise InvalidValue("The numeric selector has an incompatible registered type.")


def _declared_schema(root: dict[str, JsonValue], path: tuple[str, ...]) -> dict[str, JsonValue]:
    schema: JsonValue = root
    for token in (*path, None):
        visited = set()
        while isinstance(schema, dict) and isinstance(ref := schema.get("$ref"), str):
            if ref in visited or not ref.startswith("#/"):
                raise InvalidValue("A format selector requires a resolvable local schema.")
            visited.add(ref)
            schema = select_pointer(root, ref[1:])
        if not isinstance(schema, dict):
            raise InvalidValue("The format selector is absent from its registered schema.")
        if token is None:
            return schema
        properties = schema.get("properties")
        if isinstance(properties, dict) and token in properties:
            schema = properties[token]
        elif schema.get("type") == "array" and re.fullmatch(r"0|[1-9][0-9]*", token):
            schema = schema.get("items")
        else:
            raise InvalidValue("The format selector is absent from its registered schema.")
    raise InvalidValue("The format selector is incomplete.")


@dataclass(frozen=True)
class SelectedRecord:
    subjects: tuple[str, ...]
    predicate: str
    conclusion: JsonValue
    status: str
    authority: AuthorityScope
    validity: Validity


def project(
    format: RecordFormat, member: JsonObject, authority: AuthorityScope, validity: Validity
) -> SelectedRecord:
    document: dict[str, JsonValue] = {
        "record": member.unpack(),
        "authority": authority.model_dump(mode="json"),
        "validity": validity.model_dump(mode="json"),
    }
    subjects = select_pointer(document, format.subjects)
    predicate = select_pointer(document, format.predicate)
    status = select_pointer(document, format.status)
    if (
        not isinstance(subjects, list)
        or not subjects
        or not all(isinstance(s, str) for s in subjects)
        or not isinstance(predicate, str)
        or not isinstance(status, str)
    ):
        raise InvalidValue("The record does not fit the declared roles.")
    return SelectedRecord(
        tuple(s for s in subjects if isinstance(s, str)),
        predicate,
        select_pointer(document, format.conclusion),
        status,
        AuthorityScope.model_validate_json(
            canonical_json(select_pointer(document, format.authority))
        ),
        Validity.model_validate_json(canonical_json(select_pointer(document, format.validity))),
    )


class Formats:
    def __init__(self, policy: Enforcement) -> None:
        self.policy = policy

    async def register(self, ctx: RequestContext, format: RecordFormat) -> str:
        type_key = TypeKey(tenant=ctx.tenant, name=format.type_id, version=format.type_version)
        document = JsonObject(format.model_dump(mode="json"))
        address = digest(document.unpack())

        async def install(unit: SecurityUnit) -> JsonObject:
            registered = await resolve(unit, type_key)
            if registered.revision != format.type_revision:
                raise InvalidValue("The registered type revision does not match.")
            validate_format(format, registered.definition.payload_schema)
            key = digest([format.name, format.version])
            state = await unit.security()
            previous = await state.get("verification-format-version", key)
            if previous is not None and previous != document:
                raise StorageConflict("The record format version is immutable.")
            if previous is None:
                await state.put("verification-format-version", key, document)
            return JsonObject({"digest": address})

        result = await self.policy.change(
            ctx, "admin.verification.format.register", tenant_ref(ctx.tenant), document, install
        )
        return str(result.unpack()["digest"])

    @staticmethod
    async def read(unit: SecurityUnit, name: str, version: str, address: str) -> RecordFormat:
        value = await (await unit.security()).get(
            "verification-format-version", digest([name, version])
        )
        if value is None or digest(value.unpack()) != address:
            raise StorageIntegrity("Configured record format revision unavailable.")
        return RecordFormat.model_validate_json(canonical_json(value.unpack()))
