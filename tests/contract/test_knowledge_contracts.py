"""Canonical e78014f wire oracles and the published adjacency matrix."""

import json
from pathlib import Path

import pytest

from eaief import model
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import InvalidValue
from eaief.model.context_address import content_address
from eaief.services.knowledge import category

pytestmark = [pytest.mark.contract, pytest.mark.ac("AC-15")]
WIRES = json.loads((Path(__file__).parents[1] / "storage/knowledge_wires.json").read_bytes())


@pytest.mark.case("knowledge-wire")
@pytest.mark.parametrize("name", sorted(WIRES))
def test_old_wire_is_byte_identical(name):
    original = WIRES[name].encode()
    record = getattr(model, name).model_validate_json(original)
    assert canonical_json(record.model_dump(mode="json", by_alias=True)) == original


@pytest.mark.case("knowledge-contract")
def test_missing_category_is_readable_but_cannot_be_submitted():
    old = model.SubmitFeedback.model_validate_json(WIRES["SubmitFeedback"])
    with pytest.raises(InvalidValue, match="category"):
        category(old)
    supplied = json.loads(WIRES["SubmitFeedback"])
    del supplied["digest"]
    assert (
        category(
            model.SubmitFeedback.model_validate_json(
                canonical_json(supplied | {"category": "Correction"})
            )
        )
        == "Correction"
    )


@pytest.mark.case("knowledge-address")
def test_knowledge_only_changes_the_address_when_present():
    package = json.loads(WIRES["ContextPackage"])
    del package["digest"]
    item = json.loads(WIRES["ContextItem"])
    package["items"] = [item]
    old = digest(
        {
            k: v
            for k, v in package.items()
            if k
            not in {
                "id",
                "revision",
                "created_at",
                "created_by",
                "digest",
                "content_digest",
                "egress_decision",
                "predecessor",
            }
        }
    )
    assert content_address(model.ContextPackage.model_validate_json(canonical_json(package))) == old
    item["knowledge"] = {
        "kind": "knowledge",
        "tenant": "workshop",
        "id": json.loads(WIRES["KnowledgeItem"])["id"],
        "revision": 1,
    }
    first = content_address(model.ContextPackage.model_validate_json(canonical_json(package)))
    assert first != old
    item["knowledge"]["revision"] = 2
    assert content_address(
        model.ContextPackage.model_validate_json(canonical_json(package))
    ) not in (old, first)


@pytest.mark.case("knowledge-machine")
def test_knowledge_edges_and_events_are_exact():
    expected = {
        "raw": ("candidate", "revoked", "quarantined"),
        "candidate": ("verified", "rejected", "revoked", "quarantined"),
        "verified": ("accepted", "rejected", "revoked", "quarantined"),
        "accepted": ("active", "revoked", "quarantined"),
        "active": ("superseded", "revoked", "quarantined"),
        "superseded": ("revoked",),
        "quarantined": ("revoked", "rejected"),
        "revoked": (),
        "rejected": (),
    }
    assert model.MACHINES["knowledge"].edges == expected
    assert {k for k in model.EVENTS if k.startswith("eaief.knowledge.")} == {
        f"eaief.knowledge.{start}_to_{end}.v1" for start, ends in expected.items() for end in ends
    }
