import json
from datetime import UTC, datetime, timedelta
from functools import cache
from uuid import UUID

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from eaief.kernel.canonical import digest
from eaief.kernel.errors import EAIEFError, InvalidValue, UnknownPayloadType
from eaief.model import (
    CONTRACT_MODELS,
    MACHINES,
    Delivery,
    Event,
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

pytestmark = pytest.mark.unit
MODELS = {model.__name__: model for model in CONTRACT_MODELS}
WORDS = st.sampled_from(("sample", "open review", "first observation", "the café", 'quote "here"'))
INSTANT = datetime(2025, 1, 1, tzinfo=UTC)


def identifier(draw, prefix):
    bits = draw(st.integers(min_value=0, max_value=(1 << 60) - 1))
    return f"{prefix}_{UUID(int=(7 << 76) | (2 << 62) | bits)}"


def reference(draw):
    kind, prefix = draw(st.sampled_from((("task", "tsk"), ("source", "src"), ("artifact", "art"))))
    return {
        "id": identifier(draw, prefix),
        "kind": kind,
        "tenant": "workshop",
        "revision": draw(st.integers(1, 5)),
    }


def instant(draw):
    return (INSTANT + timedelta(seconds=draw(st.integers(0, 10000)))).isoformat()


@cache
def shape(model):
    return model.model_json_schema()


def field_value(draw, schema, definitions):
    if schema.get("$ref") == "#/$defs/Ref" and "properties" in schema:
        role = schema["properties"]
        return {
            "id": identifier(draw, role["id"]["pattern"].split("_")[0].removeprefix("^")),
            "kind": role["kind"]["const"],
            "tenant": "workshop",
            "revision": draw(st.integers(1, 5)),
        }
    if "$ref" in schema:
        return field_value(draw, definitions[schema["$ref"].split("/")[-1]], definitions)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return draw(st.sampled_from(schema["enum"]))
    if choices := schema.get("anyOf") or schema.get("oneOf"):
        return field_value(draw, draw(st.sampled_from(choices)), definitions)
    kind = schema.get("type")
    if kind == "object":
        if "properties" in schema:
            return object_value(draw, schema, definitions)
        return {"note": draw(WORDS), "measurement": draw(st.integers(-2, 2))}
    if kind == "array":
        if "prefixItems" in schema:
            return [field_value(draw, item, definitions) for item in schema["prefixItems"]]
        return [
            field_value(draw, schema["items"], definitions) for _ in range(draw(st.integers(0, 1)))
        ]
    if kind == "integer":
        return draw(st.integers(schema.get("minimum", 0), 9))
    if kind == "number":
        return draw(st.sampled_from((0, 0.5, 1)))
    if kind == "boolean":
        return draw(st.booleans())
    if kind == "null":
        return None
    if schema.get("format") == "date-time":
        return instant(draw)
    if schema.get("pattern", "").startswith("^secret:"):
        return "secret://env/sample"
    if schema.get("pattern", "").startswith("^sha256:"):
        return digest(draw(WORDS))
    return draw(WORDS)


def object_value(draw, schema, definitions):
    name = schema["title"]
    if name == "Ref":
        return reference(draw)
    if name == "TypedPayload":
        return dict(
            type_id="conversation",
            type_revision=1,
            content={
                "session_ref": draw(WORDS),
                "turn_ref": draw(WORDS),
                "message_ref": reference(draw),
            },
        )
    if name == "TokenUsage":
        basis = draw(st.sampled_from(("actual", "estimated", "unknown")))
        return dict(basis=basis, count=None if basis == "unknown" else draw(st.integers(0, 8)))
    if name == "Validity":
        start = instant(draw)
        end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
        return dict(
            valid_from=start,
            recorded_at=start,
            valid_until=draw(st.sampled_from((None, end))),
            superseded_at=draw(st.sampled_from((None, end))),
        )
    model = MODELS[name]
    data = {}
    for key, field in schema["properties"].items():
        if key == "digest":
            continue
        if key not in schema.get("required", ()) and not draw(st.booleans()):
            continue
        if key == "id":
            data[key] = identifier(draw, model.prefix)
        elif key == "tenant":
            data[key] = "workshop"
        elif key == "payload_schema":
            data[key] = {"type": "object", "properties": {"label": {"type": "string"}}}
        else:
            data[key] = field_value(draw, field, definitions)
    if name == "ClaimAssessment" and data["outcome"] == "supported":
        witness = {
            "id": identifier(draw, "evd"),
            "kind": "evidence",
            "tenant": "workshop",
            "revision": 1,
        }
        data.update(
            witnesses=[witness],
            identity_matches=True,
            authoritative=True,
            final_in_force=True,
            conclusion_supported=True,
            competing_evidence=[],
        )
    if name == "ApprovalRequest":
        data["approvers"] = [f"reviewer-{i}" for i in range(data["quorum"])]
    if model is Requirement:
        data["predicate"] = (
            {"field": "objective", "operator": "eq", "operand": draw(WORDS)}
            if data["priority"] == "conditional"
            else None
        )
    if model is KnowledgeTransition:
        previous, current = draw(
            st.sampled_from(
                [
                    (old, new)
                    for old, targets in MACHINES["knowledge"].edges.items()
                    for new in targets
                ]
            )
        )
        data.update(previous=previous, current=current)
    if model is Delivery:
        data["delivered_answer"] = {
            "released": data["raw_answer"],
            "qualified": draw(WORDS),
            "escalated": None,
            "withheld": None,
        }[data["disposition"]]
    if model is Event:
        data.update(
            type="eaief.task.received_to_scoped.v1",
            source="urn:example:workshop",
            subject=identifier(draw, "tsk"),
            data={
                "kind": "transition",
                "previous": "received",
                "current": "scoped",
                "reason": draw(WORDS),
            },
        )
    return data


@st.composite
def wire_instance(draw, model):
    schema = shape(model)
    return object_value(draw, schema, schema.get("$defs", {}))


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
