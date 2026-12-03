"""Closed field bindings from registered payload revisions to citable catalogue observations."""

from dataclasses import asdict
from typing import Annotated, Literal

from pydantic import Field, JsonValue

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import AuthorityScope, Evidence, InformationObject, Validity
from eaief.model.base import Instant, Value
from eaief.model.references import InformationRef
from eaief.services.registry import Definition, TypeKey

from .semantic import local_locator

FieldName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,127}$")]


class Binding(Value):
    """Select one registered type and exact property names. JSON reads the original source bytes."""

    type_key: TypeKey
    input: Literal["payload", "json_object", "json_array", "semantic_model"]
    locator: str | None = None
    subjects: FieldName
    predicate: FieldName
    conclusion: FieldName
    status: FieldName
    valid_from: FieldName | None = None
    valid_until: FieldName | None = None
    predecessor: FieldName | None = None

    def check(self, definition: Definition) -> None:
        """Reject absent fields before registration. The binding cannot assign authority or access."""
        if self.input == "semantic_model":
            if (
                self.type_key.name not in {"eaief.definition", "eaief.relation"}
                or self.locator is None
                or not local_locator(self.locator)
            ):
                raise InvalidValue(
                    "A semantic binding requires a local file and a registered semantic type."
                )
        elif self.locator is not None:
            raise InvalidValue("A file selector is only valid for a local semantic model.")
        properties = definition.payload_schema.unpack().get("properties")
        names = [self.subjects, self.predicate, self.conclusion, self.status]
        names.extend(
            name
            for name in (self.valid_from, self.valid_until, self.predecessor)
            if name is not None
        )
        if not isinstance(properties, dict) or any(name not in properties for name in names):
            raise InvalidValue("Every bound field must be declared by the exact payload type.")
        if len(set(names)) != len(names):
            raise InvalidValue("A field cannot serve two binding roles.")


def make_evidence(
    binding: Binding,
    fields: dict[str, JsonValue],
    obj: InformationObject,
    ref: InformationRef,
    authority: AuthorityScope,
    identifier: str,
    principal: str,
    now: Instant,
    locator: str,
) -> Evidence:
    """Read only named fields. System time, authority and the object revision come from the service."""
    try:
        subjects = fields[binding.subjects]
        predicate = fields[binding.predicate]
        conclusion = fields[binding.conclusion]
        status = fields[binding.status]
        start = (
            fields[binding.valid_from]
            if binding.valid_from
            else obj.validity.valid_from.isoformat()
        )
    except KeyError:
        raise InvalidValue("A required catalogue field is absent.") from None
    if (
        not isinstance(subjects, list)
        or not subjects
        or not all(isinstance(s, str) and s.strip() for s in subjects)
        or not isinstance(predicate, str)
        or not predicate.strip()
        or status not in ("draft", "final", "withdrawn")
        or conclusion is None
    ):
        raise InvalidValue(
            "The observation requires subjects, a predicate, a value and record status."
        )
    if len(set(s for s in subjects if isinstance(s, str))) != len(subjects):
        raise InvalidValue("The subjects of an observation must be distinct.")
    validity = Validity.model_validate_json(
        canonical_json(
            {
                "valid_from": start,
                "valid_until": fields.get(binding.valid_until)
                if binding.valid_until
                else (obj.validity.valid_until.isoformat() if obj.validity.valid_until else None),
                "recorded_at": now.isoformat(),
            }
        )
    )
    return Evidence.model_validate_json(
        canonical_json(
            {
                "id": identifier,
                "revision": 1,
                "tenant": obj.tenant,
                "created_at": now.isoformat(),
                "created_by": principal,
                "object_ref": asdict(ref),
                "subjects": list[JsonValue](sorted(s for s in subjects if isinstance(s, str))),
                "predicate": predicate,
                "conclusion": canonical_json(conclusion).decode(),
                "authority": authority.model_dump(mode="json"),
                "validity": validity.model_dump(mode="json"),
                "record_status": status,
                "locator": locator,
                "predecessor": fields.get(binding.predecessor) if binding.predecessor else None,
            }
        )
    )
