"""Pin each value whose omission from the wire preserves older retrieval records."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from eaief.kernel.canonical import canonical_json, digest
from eaief.model import (
    AdapterManifest,
    IndexEntry,
    IndexHit,
    RetrievalPlan,
    RetrievalResult,
    SearchQuery,
)

pytestmark = [
    pytest.mark.contract,
    pytest.mark.ac("WP07-C2"),
    pytest.mark.case("retrieval-wire-defaults"),
]
ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = {
    AdapterManifest: {"dimension": None},
    SearchQuery: {
        "as_of": None,
        "history": False,
        "method": None,
        "embedder": None,
        "dimension": None,
        "sources": [],
    },
    IndexEntry: {"locator": None, "embedder": None, "dimension": None},
    IndexHit: {
        "locator": None,
        "standing": [],
        "source": None,
        "method": "lexical",
        "method_scores": [],
    },
    RetrievalPlan: {
        "as_of": None,
        "history": False,
        "limit": 10,
        "per_source_limit": 10,
        "expansion_depth": 0,
        "verification_limit": 0,
        "deadline_seconds": None,
    },
    RetrievalResult: {
        "object_ref": None,
        "locator": None,
        "method": None,
        "method_scores": [],
        "standing": [],
        "notice_position": 0,
        "returned": 0,
        "shortfall": 0,
    },
}
WRITERS = ("b9e115859f0d50360cd986eacdd9edccc8ecf86d", "307c7c6da1dd8ff7718db2d8cd72eac4342c71ef")
ENVELOPE = {"id", "tenant", "revision", "created_at", "created_by", "digest"}


def check_defaults(definitions):
    for model, defaults in DEFAULTS.items():
        for name, expected in defaults.items():
            prop = definitions[model.__name__]["properties"][name]
            assert "default" in prop and canonical_json(prop["default"]) == canonical_json(
                expected
            ), f"Breaking retrieval default for {model.__name__}.{name}"


def test_thirty_published_defaults_and_one_breaking_default_change():
    assert sum(map(len, DEFAULTS.values())) == 30
    bundle = json.loads((ROOT / "contracts/v3/eaief.v3.schema.json").read_text(encoding="utf-8"))
    check_defaults(bundle["$defs"])
    changed = deepcopy(bundle["$defs"])
    changed["RetrievalPlan"]["properties"]["limit"]["default"] = 11
    with pytest.raises(
        AssertionError, match=r"Breaking retrieval default for RetrievalPlan\.limit"
    ):
        check_defaults(changed)


@pytest.mark.parametrize(
    ("model", "field"), [(RetrievalPlan, "catalogue_query"), (RetrievalResult, "method_details")]
)
def test_structured_retrieval_additions_preserve_archived_digests(model, field):
    bundle = json.loads((ROOT / "contracts/v3/eaief.v3.schema.json").read_text(encoding="utf-8"))
    assert bundle["$defs"][model.__name__]["properties"][field]["default"] is None
    for archived in json.loads(
        (ROOT / "tests/retrieval/archived-revisions.json").read_text(encoding="utf-8")
    ):
        if archived["model"] == model.__name__:
            wire = archived["wire"]
            implicit = model.model_validate_json(json.dumps(wire))
            explicit = model.model_validate_json(json.dumps(wire | {field: None}))
            assert explicit.digest == implicit.digest == wire["digest"]
            assert field not in explicit.model_dump(mode="json")


@pytest.mark.parametrize("model", DEFAULTS, ids=lambda model: model.__name__)
def test_implicit_and_explicit_defaults_have_the_same_wire_shape(model):
    archives = json.loads(
        (ROOT / "tests/retrieval/archived-revisions.json").read_text(encoding="utf-8")
    )
    if model in (AdapterManifest, RetrievalPlan, RetrievalResult):
        records = [a for a in archives if a["model"] == model.__name__]
        assert sorted(a["written_by"] for a in records) == sorted(WRITERS)
        wires = [record["wire"] for record in records]
        for wire in wires:
            assert wire["digest"] == digest({k: v for k, v in wire.items() if k not in ENVELOPE})
    else:
        reference = {
            "id": "obj_00000000-0000-7000-8000-000000000001",
            "kind": "information",
            "revision": 1,
            "tenant": "workshop",
        }
        wires = [
            {
                SearchQuery: {"text": "guide", "limit": 1, "vector": [], "filters": []},
                IndexHit: {"revision_ref": reference, "score": 0.5},
                IndexEntry: {"revision_ref": reference, "text": "guide", "acl": [], "vector": []},
            }[model]
        ]
    for wire in wires:
        assert DEFAULTS[model].keys().isdisjoint(wire)
        for supplied in (wire, wire | DEFAULTS[model]):
            record = model.model_validate_json(json.dumps(supplied))
            assert json.loads(record.model_dump_json(by_alias=True)) == wire
            for key, expected in DEFAULTS[model].items():
                assert canonical_json(
                    json.loads(json.dumps(getattr(record, key)))
                ) == canonical_json(expected)
