"""Independent language witnesses for version classification and the migration grammar."""

import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st

from eaief.kernel.errors import InvalidValue
from eaief.model import JsonObject
from eaief.model.payloads import validate_instance
from eaief.services.registry import Definition, MappingPlan
from eaief.services.registry.definitions import classify

pytestmark = [pytest.mark.unit, pytest.mark.ac("WP05-A5"), pytest.mark.case("schema-languages")]


def schema(fields, required=(), *, open=False, **annotations):
    return Definition(
        payload_schema=JsonObject(
            {
                "type": "object",
                "properties": {k: {"type": v} for k, v in fields.items()},
                "required": list(required),
                "additionalProperties": open,
            }
        ),
        **annotations,
    )


def mapping(*steps):
    return MappingPlan(steps=tuple(JsonObject(step) for step in steps))


@st.composite
def shape(draw):
    fields = draw(
        st.dictionaries(
            st.sampled_from(("a", "b")),
            st.sampled_from(("integer", "number", "string", "boolean", "null")),
            max_size=2,
        )
    )
    required = draw(st.lists(st.sampled_from(sorted(fields)), unique=True)) if fields else []
    return schema(fields, required, open=draw(st.booleans()))


_ABSENT = object()
WITNESSES = [
    {k: v for k, v in zip(("a", "b", "other"), values, strict=True) if v is not _ABSENT}
    for values in itertools.product(
        [_ABSENT, 1, 1.5, "s", True, None, []],
        [_ABSENT, 1, 1.5, "s", True, None, []],
        [_ABSENT, []],
    )
]


def language(definition):
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(definition.payload_schema.unpack())
    return {i for i, value in enumerate(WITNESSES) if validator.is_valid(value)}


@given(shape(), shape())
def test_classification_agrees_with_independent_payload_witnesses(old, new):
    before, after = language(old), language(new)
    expected = {
        (True, True): "full",
        (True, False): "backward",
        (False, True): "forward",
        (False, False): "breaking",
    }
    assert classify(old, new)[0] == expected[before <= after, after <= before]


@pytest.mark.parametrize(
    "extra",
    [
        {"patternProperties": {}},
        {"additionalProperties": {"type": "string"}},
        {"properties": {"x": {"allOf": []}}},
        {"properties": {"x": {"type": "array"}}},
        {"required": ["undeclared"]},
    ],
)
def test_comparison_explains_unsupported_schema_and_semantic_changes(extra):
    good = schema({"x": "string"})
    other = Definition(payload_schema=JsonObject(good.payload_schema.unpack() | extra))
    for first, last in ((good, other), (other, good)):
        result, reason = classify(first, last)
        assert result == "breaking" and reason
    assert classify(good, schema({"x": "string"}, identity_keys=("x",)))[0] == "breaking"
    assert classify(good, good)[0] == "full"


@pytest.mark.parametrize(
    "annotations",
    [
        {"identity_keys": ("missing",)},
        {"temporal_fields": ("x", "x")},
        {"units": JsonObject({"x": 3})},
    ],
)
def test_annotations_refer_to_declared_fields(annotations):
    with pytest.raises(InvalidValue):
        schema({"x": "integer"}, **annotations).check()
    schema({"x": "integer"}, identity_keys=("x",), units=JsonObject({"x": "m"})).check()


@pytest.mark.parametrize(
    ("step", "data"),
    [
        ({"op": "call", "field": "n", "function": "unittest.mock"}, {"n": 4}),
        ({"op": "drop", "field": "../acl"}, {"n": 4}),
        ({"op": "drop", "field": "__class__"}, {"n": 4}),
        ({"op": "constant", "field": "n", "value": 1, "expression": "x"}, {"n": 4}),
        ({"op": "cast", "field": "n", "to": "integer"}, {"n": 2.5}),
        ({"op": "rename", "from": "n", "to": "other"}, {"n": 4}),
        ({"op": "default", "field": "n", "value": "not a number"}, {"n": 4}),
        ({"op": "drop", "field": "missing"}, {"n": 4}),
    ],
)
def test_mapping_refuses_unknown_operations_paths_and_lossy_casts(step, data):
    before = schema({"n": "number", "other": "string"})
    after = schema({"n": "integer", "other": "string"})
    with pytest.raises(InvalidValue):
        mapping(step).check(before, after)
    good = mapping({"op": "constant", "field": "n", "value": 3})
    good.check(before, after)
    assert good.transform(before, after, JsonObject(data)).unpack()["n"] == 3


def test_declared_field_renaming_cannot_overwrite_extra_user_data():
    first = schema({"a": "integer"}, open=True)
    last = schema({"b": "integer"}, open=True)
    plan = mapping({"op": "rename", "from": "a", "to": "b"})
    plan.check(first, last)
    with pytest.raises(InvalidValue, match="overwrite"):
        plan.transform(first, last, JsonObject({"a": 1, "b": 10}))
    validate_instance(
        last.payload_schema, plan.transform(first, last, JsonObject({"a": 0})).unpack()
    )


def test_cast_rejects_narrowing_and_preserves_exact_integer_and_boolean_values():
    for before, after, original, result in [
        ("integer", "string", 0, "0"),
        ("integer", "number", 5, 5),
        ("boolean", "string", False, "false"),
        ("string", "string", "002", "002"),
    ]:
        first, last = schema({"n": before}), schema({"n": after})
        plan = mapping({"op": "cast", "field": "n", "to": after})
        plan.check(first, last)
        assert plan.transform(first, last, JsonObject({"n": original})).unpack()["n"] == result


def test_registration_bounds_apply_to_node_count_and_mapping_length():
    spec = schema({"label": "string"})
    optional = {"op": "default", "field": "label", "value": "unassigned"}
    mapping(optional).check(spec, spec)
    with pytest.raises(InvalidValue, match="128"):
        mapping(*([optional] * 129)).check(spec, spec)
    with pytest.raises(InvalidValue, match="4096"):
        Definition(payload_schema=JsonObject({"examples": [0] * 4096})).check()
