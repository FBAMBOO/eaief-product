"""Canonical e78014f wire oracles and the published adjacency matrix."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from eaief import model
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import InvalidValue
from eaief.model.context_address import content_address
from eaief.services.knowledge import category
from eaief.services.requirements.templates import ProfileTemplate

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


@pytest.mark.case("knowledge-selector-contract")
def test_a_template_carries_its_selectors_and_none_changes_nothing():
    """A profile template without selectors yields the profile of an earlier version; with them,
    the installed profile names the same slots in the same order."""
    template = {
        "id": json.loads(WIRES["RequirementProfile"])["id"],
        "revision": 1,
        "task_type": "sample",
        "lifecycle_status": "active",
        "requirements": [],
    }
    chosen = [{"scope": "tenant", "series": name} for name in ("inspection", "survey")]
    author = ("workshop", "sample", "2025-01-01T00:00:00Z")
    read = ProfileTemplate.model_validate_json
    plain, _ = read(canonical_json(template)).records(*author)
    assert "knowledge" not in plain.model_dump(mode="json")
    assert "knowledge" not in read(canonical_json(template)).model_dump(mode="json")
    selecting, _ = read(canonical_json(template | {"knowledge": chosen})).records(*author)
    assert selecting.model_dump(mode="json")["knowledge"] == chosen
    assert selecting.digest != plain.digest


@pytest.mark.case("knowledge-selector-contract")
def test_a_selection_row_names_its_item_or_its_refusal():
    selector = {"scope": "tenant", "series": "inspection"}
    item = json.loads(WIRES["ContextItem"])["evidence"] | {"kind": "knowledge"}
    item["id"] = item["id"].replace("evd_", "knw_")
    decision = item | {"kind": "policy_decision", "id": item["id"].replace("knw_", "pol_")}
    row = model.SelectedKnowledge.model_validate_json
    for fields in (
        {"outcome": "used", "item": item},
        {"outcome": "empty"},
        {"outcome": "refused", "reason": "not-active"},
        {"outcome": "refused", "reason": "policy-denied", "decision": decision},
    ):
        raw = canonical_json({"selector": selector} | fields)
        assert canonical_json(row(raw).model_dump(mode="json")) == raw
    for fields in (
        {"outcome": "used"},
        {"outcome": "refused"},
        {"outcome": "empty", "item": item},
        {"outcome": "used", "item": item, "reason": "not-active"},
        {"outcome": "refused", "reason": "not-active", "decision": decision},
        {"outcome": "refused", "reason": "The knowledge is not active."},
    ):
        with pytest.raises(ValidationError):
            row(canonical_json({"selector": selector} | fields))
