"""Portable catalogue types, canonical value equality and the closed binding field grammar."""

import pytest

from eaief.kernel.errors import InvalidValue, UnknownPayloadType
from eaief.model import JsonObject, PayloadRegistry
from eaief.services.catalog import Binding
from eaief.services.registry import TypeKey

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("kind", "subjects", "value"),
    [
        ("entity", ["kiln"], {"namespace": "east", "local_key": "kiln", "display_name": "Kiln"}),
        ("definition", ["sample-count"], {"terms": ["accepted", "provisional"]}),
        ("equivalence", ["east/kiln", "ledger/mobile"], "same"),
    ],
)
def test_registered_catalogue_schemas_accept_only_their_declared_observation(kind, subjects, value):
    registry = PayloadRegistry()
    name = "eaief." + kind
    row = {
        "subjects": subjects,
        "predicate": kind,
        "conclusion": value,
        "valid_from": "2025-01-01T00:00:00Z",
        "status": "final",
    }
    registry.validate("workshop", name, 1, JsonObject(row))
    for invalid in (
        row | {"predicate": "other"},
        row | {"subjects": []},
        row | {"authority": "grant"},
        row | {"status": "verified"},
        row | {"conclusion": 42},
    ):
        with pytest.raises(InvalidValue):
            registry.validate("workshop", name, 1, JsonObject(invalid))
    with pytest.raises(UnknownPayloadType):
        registry.validate("workshop", name, 2, JsonObject(row))


def test_binding_accepts_a_plain_field_and_refuses_paths_and_expressions():
    values = {
        "type_key": TypeKey(tenant="workshop", name="eaief.entity", version="1.0"),
        "input": "payload",
        "subjects": "subjects",
        "predicate": "predicate",
        "conclusion": "conclusion",
        "status": "status",
    }
    assert Binding(**values).status == "status"
    for bad in ("payload.status", "${status}", "", "s" * 129):
        with pytest.raises(InvalidValue):
            Binding(**(values | {"status": bad}))


def test_comparison_modes_apply_only_to_the_declared_value_kinds():
    from eaief.services.catalog.conflicts import Comparison, agreement

    assert agreement(("1", "1.25"), Comparison(mode="absolute_tolerance", tolerance=0.25))[0]
    assert not agreement(("1", "1.26"), Comparison(mode="absolute_tolerance", tolerance=0.25))[0]
    assert not agreement(("true", "1"), Comparison(mode="absolute_tolerance", tolerance=2))[0]
    assert agreement(('"Shaft"', '"SHAFT"'), Comparison(mode="casefold"))[0]
    assert not agreement(('"Shaft"', '"SHAFT"'), Comparison())[0]


def test_closed_semantic_file_has_local_locators_and_exact_relation_endpoints():
    import json

    from eaief.services.catalog.semantic import SemanticModel, local_locator

    assert local_locator("models/workshop.json")
    for path in (
        "",
        "/workshop.json",
        "../workshop.json",
        "models/../a.json",
        "https://example.invalid/a.json",
        "script.py",
    ):
        assert not local_locator(path)
    record = {
        "subjects": ["east", "west"],
        "predicate": "neighbour",
        "conclusion": {"source": "east", "target": "west"},
        "status": "final",
        "valid_from": "2025-01-01T00:00:00Z",
    }
    model = {"version": 1, "definitions": [], "relations": [record]}
    assert len(SemanticModel.read(json.dumps(model).encode()).relations) == 1
    for bad in (
        model | {"$ref": "urn:example:model"},
        model | {"version": 3},
        model | {"relations": [record | {"subjects": ["east", "north"]}]},
    ):
        with pytest.raises(InvalidValue):
            SemanticModel.read(json.dumps(bad).encode())
