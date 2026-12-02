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
