"""Digest completeness, single-field sensitivity and the validation boundary for every revision."""

import json
from functools import cache
from random import Random
from unittest.mock import patch

import pytest
from hypothesis import Phase, find, given, settings
from hypothesis import strategies as st

from eaief.kernel.canonical import digest
from eaief.kernel.errors import IllegalTransition, InvalidValue
from eaief.model import (
    CONTRACT_MODELS,
    ApprovalRequest,
    ClaimAssessment,
    Command,
    Delivery,
    Event,
    KnowledgeTransition,
    ModelInputRecord,
    ModelObservation,
    Requirement,
    Revision,
    SufficiencyReport,
    Tombstone,
    TypeDefinition,
    Value,
)

from .domain_examples import (
    BUDGET_EXTENSIONS,
    CATALOGUE_EXTENSIONS,
    CONTEXT_EXTENSIONS,
    GOVERNED_EXTENSIONS,
    KNOWLEDGE_EXTENSIONS,
    PRESENCE_FLAGS,
    RETRIEVAL_EXTENSIONS,
    VERIFICATION_EXTENSIONS,
    WORDS,
    WORKFLOW_EXTENSIONS,
    field_value,
    present_budget_field,
    present_catalogue_field,
    present_retrieval_field,
    shape,
    wire_instance,
)

pytestmark = [pytest.mark.unit, pytest.mark.ac("WP02-A1")]
ENVELOPE = frozenset({"id", "tenant", "revision", "created_at", "created_by", "digest"})
REVISIONS = tuple(model for model in CONTRACT_MODELS if issubclass(model, Revision))
FIELDS = [
    (model, name) for model in REVISIONS for name in model.model_fields if name not in ENVELOPE
]
WITNESS_SEARCH = settings(max_examples=128, phases=(Phase.generate,), database=None, deadline=None)


def wire_name(model, name):
    return model.model_fields[name].serialization_alias or name


def wire_content(record):
    """Read the published representation. Event aliases created_at and created_by on the wire."""
    model = type(record)
    content = json.loads(record.model_dump_json(by_alias=True))
    for name in ENVELOPE:
        del content[wire_name(model, name)]
    fields = {wire_name(model, name) for name in model.model_fields if name not in ENVELOPE}
    if model is ModelInputRecord:
        fields.remove("direct" if record.context is not None else "context")
    if model is SufficiencyReport:
        if record.profile is None:
            fields.difference_update({"profile", "assessments", "awaited_input"})
        if record.unevaluated_reason is None:
            fields.remove("unevaluated_reason")
    assert content.keys() == fields
    return content


@pytest.mark.case("wire-digest-oracle")
@pytest.mark.parametrize("model", REVISIONS, ids=lambda model: model.__name__)
@settings(max_examples=8, derandomize=True, deadline=None)
@given(samples=st.data())
def test_revision_digest_matches_independent_wire_oracle(model, samples):
    record = model.model_validate_json(json.dumps(samples.draw(wire_instance(model))))
    expected = digest(wire_content(record))
    assert record.digest == expected
    supplied = json.loads(record.model_dump_json()) | {"digest": expected}
    assert model.model_validate_json(json.dumps(supplied)) == record


@cache
def example_json(model):
    """Keep one reproducible complete valid wire record per type, independent of its digest."""
    source = find(wire_instance(model), lambda _: True, settings=WITNESS_SEARCH, random=Random(0))
    record = model.model_validate_json(json.dumps(source))
    wire = json.loads(record.model_dump_json(by_alias=True))
    del wire["digest"]
    return json.dumps(wire)


def fixed_literal(model, field):
    if model.__name__ == "BlankOutputDelivery":
        return field in {"answer_form", "check_reason"}
    return (issubclass(model, Command) and field == "kind") or (
        model is Event and field in {"specversion", "datacontenttype"}
    )


def cases(*, fixed):
    return [
        pytest.param(model, field, id=f"{model.__name__}.{field}")
        for model, field in FIELDS
        if fixed_literal(model, field) == fixed
    ]


@pytest.mark.case("fixed-field-digest")
@pytest.mark.parametrize(("model", "field"), cases(fixed=True))
def test_fixed_domain_literal_is_required_by_the_digest(model, field):
    wire = json.loads(example_json(model))
    record = model.model_validate_json(json.dumps(wire))
    content = wire_content(record)
    key = wire_name(model, field)
    assert shape(model)["properties"][key]["const"] == content[key]
    expected = digest(content)
    assert model.model_validate_json(json.dumps(wire | {"digest": expected})).digest == expected
    del content[key]
    with pytest.raises(InvalidValue, match="digest"):
        model.model_validate_json(json.dumps(wire | {"digest": digest(content)}))
    with pytest.raises(InvalidValue):
        model.model_validate_json(json.dumps(wire | {key: "different-literal"}))


@st.composite
def field_values(draw, model, key):
    schema = shape(model)
    return field_value(draw, schema["properties"][key], schema.get("$defs", {}))


def field_witnesses(model, field):
    """Fix related fields so both choices are valid without changing a second wire field."""
    wire = json.loads(example_json(model))
    key = wire_name(model, field)
    values = field_values(model, key)

    if model is SufficiencyReport and field == "unevaluated_reason":
        for absent in ("profile", "assessments", "awaited_input"):
            wire.pop(absent, None)
        wire.update(
            decision="not_evaluated",
            gaps=[],
            evidence=[],
            conditions=[],
            unevaluated_reason="derivation_off",
        )
        values = st.sampled_from(("derivation_denied", "derivation_unavailable"))
    elif model is SufficiencyReport and field in {"gaps", "conditions", "assessments"}:
        wire["decision"] = "blocked"
        if field == "assessments":
            values = present_budget_field(model, field)
    elif model is SufficiencyReport and field == "profile":
        values = present_budget_field(model, field)
    elif model is ClaimAssessment:
        wire["outcome"] = "unsupported"
    elif model is ModelInputRecord and field == "direct":
        del wire["context"]
        wire.update(
            direct={"operation": "completion"},
            observed_input="Which permit?",
            input_digest=digest("Which permit?"),
        )
        values = st.just({"operation": "token_count"})
    elif model is ModelObservation and field == "output":
        # An incomplete reservation requires absent output. A completed revision permits both choices.
        wire["call"]["state"] = "completed"
    elif (model, field) in (
        (ModelInputRecord, "context"),
        (ModelObservation, "egress_decision"),
        (ModelObservation, "call"),
    ):
        values = present_retrieval_field(model, field)
    elif model is ApprovalRequest:
        wire.update(approvers=["first", "second"], quorum=1)
    elif model is Delivery:
        wire.update(disposition="qualified", delivered_answer=wire["raw_answer"])
    elif model is KnowledgeTransition:
        wire.update(previous="raw", current="revoked")
    elif model is Requirement and field == "predicate":
        wire.update(
            priority="conditional",
            predicate={"field": "objective", "operator": "eq", "operand": "first"},
        )

    if model is Event:
        if field == "type":
            # Two notices can describe the same plan, subject and data.
            subject = wire["subject"].replace("tsk_", "pln_")
            ref = {"kind": "plan", "id": subject, "tenant": wire["tenant"], "revision": 1}
            wire.update(
                type="eaief.plan.proposed.v1",
                subject=subject,
                data={"kind": "revision", "record": ref, "evidence": [], "reason": "reviewed"},
            )
            values = st.just("eaief.plan.validated.v1")
        elif field == "subject":
            subject = wire["subject"]
            values = st.just(subject[:-1] + ("0" if subject[-1] != "0" else "1"))
        elif field == "data":
            values = st.just(wire["data"] | {"reason": wire["data"]["reason"] + " again"})
        elif field == "source":
            values = st.just("urn:example:second-source")
    elif model is Tombstone and field == "position":
        # Compare two present values so this single-field test keeps identical wire keys.
        values = WORDS
    elif (model.__name__, field) in PRESENCE_FLAGS:
        # False is absent from the wire. True is its only valid present value.
        return (
            model.model_validate_json(json.dumps(wire | {field: False})),
            model.model_validate_json(json.dumps(wire | {field: True})),
        )
    elif field in (
        *BUDGET_EXTENSIONS.get(model.__name__, ()),
        *CONTEXT_EXTENSIONS.get(model.__name__, ()),
        *GOVERNED_EXTENSIONS.get(model.__name__, ()),
        *KNOWLEDGE_EXTENSIONS.get(model.__name__, ()),
        *WORKFLOW_EXTENSIONS.get(model.__name__, ()),
        *VERIFICATION_EXTENSIONS.get(model.__name__, ()),
    ):
        values = present_budget_field(model, field)
    elif field in RETRIEVAL_EXTENSIONS.get(model, ()):
        values = present_retrieval_field(model, field)
    elif field in CATALOGUE_EXTENSIONS.get(model, ()):
        values = present_catalogue_field(model, field)
    elif model is TypeDefinition and field == "payload_schema":
        values = st.just({"type": "object", "properties": {"reading": {"type": "integer"}}})

    left = model.model_validate_json(json.dumps(wire))
    original = wire_content(left)[key]

    def valid_different_value(candidate):
        try:
            record = model.model_validate_json(json.dumps(wire | {key: candidate}))
        except (InvalidValue, IllegalTransition):
            # A legal field value may conflict with the fixed surrounding fields.
            return False
        return wire_content(record)[key] != original

    # Searching for a different validated field value never consults either digest.
    value = find(values, valid_different_value, settings=WITNESS_SEARCH, random=Random(0))
    return left, model.model_validate_json(json.dumps(wire | {key: value}))


@pytest.mark.case("single-field-digest")
@pytest.mark.parametrize(("model", "field"), cases(fixed=False))
def test_changing_one_domain_field_changes_the_revision_digest(model, field):
    left, right = field_witnesses(model, field)
    before, after = (json.loads(record.model_dump_json(by_alias=True)) for record in (left, right))
    del before["digest"], after["digest"]
    if (model.__name__, field) in PRESENCE_FLAGS:
        assert field not in before and after[field] is True
        assert before == {key: value for key, value in after.items() if key != field}
    else:
        assert before.keys() == after.keys()
        assert {key for key in before if before[key] != after[key]} == {wire_name(model, field)}
    assert left.digest != right.digest
    content = wire_content(right)
    expected = digest(content)
    assert model.model_validate_json(json.dumps(after | {"digest": expected})) == right
    del content[wire_name(model, field)]
    for invalid in (left.digest, digest(content)):
        with pytest.raises(InvalidValue, match="digest"):
            model.model_validate_json(json.dumps(after | {"digest": invalid}))


@pytest.mark.case("digest-exclusions")
def test_every_revision_uses_the_shared_binder_and_exact_exclusions():
    for model in REVISIONS:
        assert model._bind_content is Revision._bind_content, model.__name__
        validator = model.__pydantic_decorators__.model_validators["_bind_content"]
        assert validator.func is Revision._bind_content and validator.info.mode == "after", (
            model.__name__
        )
        raw = example_json(model)
        with patch.object(Value, "model_dump", autospec=True, side_effect=Value.model_dump) as dump:
            actual = model.model_validate_json(raw)
        # Embedded revisions bind separately. Inspect the call on the returned aggregate.
        calls = [call.kwargs for call in dump.call_args_list if call.args[0] is actual]
        assert calls == [{"mode": "json", "exclude": ENVELOPE}], model.__name__
