import json
from datetime import timedelta
from functools import cache

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from eaief.kernel.canonical import digest
from eaief.kernel.errors import EAIEFError, InvalidValue, UnknownPayloadType
from eaief.model import (
    CONTRACT_MODELS,
    Delivery,
    InformationObject,
    JsonObject,
    KnowledgeTransition,
    PayloadRegistry,
    Principal,
    Requirement,
    Revision,
    Task,
    TokenUsage,
    TypeDefinition,
    Validity,
    Value,
)
from eaief.model.contracts import contract_bundle

from .domain_examples import MODELS, wire_instance

pytestmark = pytest.mark.unit


@cache
def published_shapes():
    return contract_bundle()


@pytest.mark.ac("WP02-A1")
@pytest.mark.case("generated-domain-values")
@pytest.mark.parametrize("model", CONTRACT_MODELS, ids=lambda model: model.__name__)
@settings(max_examples=8, deadline=None, derandomize=True)
@given(source=st.data())
def test_every_model_round_trips_and_rejects_invalid_wire(model, source):
    original = source.draw(wire_instance(model))
    raw = json.dumps(original)
    observed = model.model_validate_json(raw)
    delivered = observed.model_dump_json()
    assert model.model_validate_json(delivered) == observed
    document = {**published_shapes(), "$ref": f"#/$defs/{model.__name__}"}
    Draft202012Validator(document).validate(json.loads(delivered))
    with pytest.raises(InvalidValue) as invalid:
        model.model_validate_json(json.dumps({**original, "undeclared_field": True}))
    assert invalid.value.problem_details()["type"] == "urn:eaief:problem:invalid-value"
    if isinstance(observed, Revision):
        permuted = dict(reversed(tuple(original.items())))
        assert model.model_validate_json(json.dumps(permuted)).digest == observed.digest
        with pytest.raises(InvalidValue):
            model.model_validate_json(json.dumps({**original, "digest": digest("different")}))
        with pytest.raises(InvalidValue):
            model.model_validate_json(json.dumps({**original, "id": "invalid"}))
        with pytest.raises(InvalidValue):
            model.model_validate_json(json.dumps({**original, "revision": "1"}))


def test_all_public_domain_types_are_in_the_generated_matrix():
    def descend(cls):
        return {child for direct in cls.__subclasses__() for child in {direct, *descend(direct)}}

    public = {
        cls
        for cls in descend(Value)
        if cls.__module__.startswith("eaief.model.") and cls is not Revision
    }
    assert public == set(CONTRACT_MODELS)
    assert {
        "Claim",
        "Event",
        "Task",
        "ContextPackage",
        "Approval",
        "InformationObject",
        "Source",
        "TypeDefinition",
        "Hold",
        "OriginalPrompt",
        "Budget",
        "Reservation",
    } <= MODELS.keys()


def test_immutable_json_and_revision_digest_contract(revisions):
    metadata = revisions("pri")
    content = {"name": "café", "roles": ["editor"], "attributes": {"amount": 1, "label": "café"}}
    raw = json.dumps(metadata | content, ensure_ascii=True)
    value = Principal.model_validate_json(raw)
    alternative = json.dumps(
        dict(reversed(tuple((metadata | content).items()))), ensure_ascii=False
    )
    assert (
        value.digest
        == Principal.model_validate_json(
            alternative.replace('"amount": 1', '"amount": 1.00e0')
        ).digest
    )
    assert value.digest == digest(content)
    assert (
        value.digest
        != Principal.model_validate_json(json.dumps(metadata | content | {"roles": []})).digest
    )
    assert (
        value.digest
        == Principal.model_validate_json(
            json.dumps(
                revisions("pri")
                | content
                | {"revision": 3, "tenant": "second", "created_by": "reviewer"}
            )
        ).digest
    )
    value.attributes.unpack()["amount"] = 44
    assert value.attributes.unpack()["amount"] == 1
    assert value.model_copy(deep=True) == value
    with pytest.raises(InvalidValue):
        value.model_copy(update={"roles": ["new"]})
    with pytest.raises(ValidationError, match="frozen"):
        value.name = "changed"
    data = {"nested": {"count": 1}}
    immutable = JsonObject(data)
    data["nested"]["count"] = 8
    assert immutable.unpack() == {"nested": {"count": 1}}
    with pytest.raises(InvalidValue):
        JsonObject([])


def test_strict_json_dates_and_python_values_keep_their_input_modes(revisions):
    wire = revisions("pri") | dict(name="curator", roles=["editor"], attributes={})
    record = Principal.model_validate_json(json.dumps(wire))
    assert record.created_at.utcoffset() == timedelta(0)
    assert Principal(**(wire | {"created_at": record.created_at, "roles": ("editor",)})) == record
    for invalid in (wire, wire | {"created_at": record.created_at, "roles": ["editor"]}):
        with pytest.raises(InvalidValue):
            Principal(**invalid)
    for invalid_json in (b"!", json.dumps(wire | {"created_at": "2025-01-01T01:02:03"})):
        with pytest.raises(InvalidValue) as error:
            Principal.model_validate_json(invalid_json)
        assert "curator" not in str(error.value)


@settings(max_examples=10, derandomize=True, deadline=None)
@given(data=wire_instance(InformationObject))
def test_schema_selected_by_exact_tenant_type_and_revision(data):
    metadata = {k: data[k] for k in ("tenant", "revision", "created_at", "created_by")}
    metadata["id"] = data["id"].replace("obj_", "typ_")
    definition = TypeDefinition.model_validate_json(
        json.dumps(
            metadata
            | {
                "type_id": "reading",
                "payload_schema": {
                    "type": "object",
                    "properties": {"count": {"type": "integer"}},
                    "required": ["count"],
                    "additionalProperties": False,
                },
            }
        )
    )
    registry = PayloadRegistry(definition)

    def validate(type_id, revision, content, **kw):
        raw = json.dumps(
            data | {"payload": {"type_id": type_id, "type_revision": revision, "content": content}}
        )
        return InformationObject.model_validate_json(raw, **kw)

    valid = validate("reading", definition.revision, {"count": 2}, context=registry)
    assert InformationObject.model_validate_json(valid.model_dump_json(), context=registry) == valid
    with pytest.raises(InvalidValue, match="does not satisfy"):
        validate("reading", definition.revision, {"count": "2"}, context=registry)
    for supplied_registry in (
        None,
        PayloadRegistry(),
        PayloadRegistry(
            TypeDefinition.model_validate_json(
                definition.model_dump_json().replace('"tenant":"workshop"', '"tenant":"other"')
            )
        ),
    ):
        with pytest.raises(UnknownPayloadType):
            validate("reading", definition.revision, {"count": 2}, context=supplied_registry)
    with pytest.raises(UnknownPayloadType):
        validate("reading", definition.revision + 1, {"count": 2}, context=registry)
    with pytest.raises(InvalidValue, match="registry"):
        validate("reading", definition.revision, {"count": 2}, context={})
    with pytest.raises(InvalidValue, match="Duplicate"):
        PayloadRegistry(definition, definition)


def test_payload_schema_refusals_and_local_reference_control(revisions):
    attrs = revisions("typ") | {"type_id": "reading"}

    def definition(schema, **changes):
        return TypeDefinition.model_validate_json(
            json.dumps(attrs | {"payload_schema": schema} | changes)
        )

    for schema in ({"$schema": "urn:unsupported"}, {"type": "not-a-type"}):
        with pytest.raises(InvalidValue):
            definition(schema)
    with pytest.raises(InvalidValue, match="Duplicate"):
        PayloadRegistry(definition({}, type_id="conversation"))
    payload = JsonObject({"n": 1})
    valid = {"$ref": "#/$defs/sample", "$defs": {"sample": {"type": "object"}}}
    PayloadRegistry(definition(valid)).validate("workshop", "reading", 1, payload)
    for ref in ("urn:example:unregistered", "#/$defs/missing"):
        with pytest.raises(InvalidValue, match="unresolvable"):
            PayloadRegistry(definition({"$ref": ref})).validate("workshop", "reading", 1, payload)
    with pytest.raises(InvalidValue):
        PayloadRegistry().validate("workshop", "conversation", 1, payload)


@pytest.mark.parametrize(
    "model", [KnowledgeTransition, Requirement, TokenUsage, Validity, Delivery]
)
@settings(max_examples=8, derandomize=True, deadline=None)
@given(source=st.data())
def test_consistency_rules_accept_valid_control_and_reject_conflicting_fields(model, source):
    valid = source.draw(wire_instance(model))
    assert model.model_validate_json(json.dumps(valid))
    changes = {
        KnowledgeTransition: [{"previous": "revoked", "current": "candidate"}],
        Requirement: [
            {"priority": "conditional", "predicate": None},
            {"priority": "required", "predicate": {"field": "x", "operator": "eq", "operand": 1}},
        ],
        TokenUsage: [{"basis": "unknown", "count": 0}, {"basis": "actual", "count": None}],
        Validity: [
            {"valid_until": valid.get("valid_from")},
            {"superseded_at": valid.get("recorded_at")},
        ],
        Delivery: [
            {"disposition": "withheld", "delivered_answer": "unverified"},
            {"disposition": "qualified", "delivered_answer": None},
            {"disposition": "released", "delivered_answer": None},
        ],
    }
    for change in changes[model]:
        with pytest.raises(EAIEFError):
            model.model_validate_json(json.dumps(valid | change))


@given(data=wire_instance(Task))
@settings(max_examples=5, deadline=None, derandomize=True)
def test_reference_role_rejects_wrong_kind_and_prefix(data):
    assert Task.model_validate_json(json.dumps(data))
    request = data["request"]
    for replacement in (request | {"kind": "evidence"}, request | {"id": data["id"]}):
        with pytest.raises(InvalidValue):
            Task.model_validate_json(json.dumps(data | {"request": replacement}))


@given(data=wire_instance(MODELS["Source"]))
@settings(max_examples=5, deadline=None, derandomize=True)
def test_source_accepts_secret_references_and_refuses_literals(data):
    source = MODELS["Source"]
    assert source.model_validate_json(json.dumps(data | {"secret_refs": ["secret://env/sample"]}))
    for value in ("literal", "secret://env/invalid."):
        with pytest.raises(InvalidValue):
            source.model_validate_json(json.dumps(data | {"secret_refs": [value]}))


def test_conversation_payload_requires_a_revision_reference():
    registry = PayloadRegistry()
    base = {"session_ref": "session", "turn_ref": "turn"}
    for message in (
        "wrong",
        {"kind": "invalid", "id": "item", "tenant": "workshop", "revision": 1},
    ):
        with pytest.raises(InvalidValue):
            registry.validate(
                "workshop", "conversation", 1, JsonObject(base | {"message_ref": message})
            )
    registry.validate(
        "workshop",
        "conversation",
        1,
        JsonObject(
            base
            | {
                "message_ref": {
                    "kind": "artifact",
                    "id": "message",
                    "tenant": "workshop",
                    "revision": 1,
                }
            }
        ),
    )


def test_claim_support_requires_subject_authority_finality_and_specific_evidence(revisions):
    model = MODELS["ClaimAssessment"]

    def ref(prefix, kind):
        return {"id": revisions(prefix)["id"], "kind": kind, "tenant": "workshop", "revision": 1}

    witness = ref("evd", "evidence")
    valid = revisions("asm") | dict(
        claim=ref("clm", "other_registered"),
        witnesses=[witness],
        identity_matches=True,
        authoritative=True,
        final_in_force=True,
        conclusion_supported=True,
        competing_evidence=[],
        outcome="supported",
    )
    assert model.model_validate_json(json.dumps(valid)).outcome == "supported"
    for patch in (
        {"identity_matches": False},
        {"authoritative": False},
        {"final_in_force": False},
        {"conclusion_supported": False},
        {"competing_evidence": [witness]},
        {"witnesses": []},
    ):
        raw = valid | patch
        with pytest.raises(InvalidValue):
            model.model_validate_json(json.dumps(raw))
        assert (
            model.model_validate_json(json.dumps(raw | {"outcome": "unsupported"})).outcome
            == "unsupported"
        )


@given(data=wire_instance(MODELS["ApprovalRequest"]))
@settings(max_examples=4, deadline=None, derandomize=True)
def test_approval_quorum_requires_distinct_eligible_approvers(data):
    request = MODELS["ApprovalRequest"]
    assert request.model_validate_json(
        json.dumps(data | {"quorum": 2, "approvers": ["first", "second"]})
    )
    for names in (["first"], ["first", "first"]):
        with pytest.raises(InvalidValue):
            request.model_validate_json(json.dumps(data | {"quorum": 2, "approvers": names}))


def test_revision_base_requires_a_concrete_contract(revisions):
    base = revisions("pri")
    with pytest.raises(InvalidValue, match="concrete"):
        Revision.model_validate_json(json.dumps(base))
    assert Principal.model_validate_json(
        json.dumps(base | {"name": "curator", "roles": [], "attributes": {}})
    )
