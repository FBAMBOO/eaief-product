"""Independent canonical projection and frozen historic wire controls."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from eaief import model
from eaief.kernel.canonical import canonical_json, digest
from eaief.model import ActionIntent
from eaief.services.planning import action_digest

WIRES = json.loads(
    (Path(__file__).parents[1] / "storage/governed_wires.json").read_text(encoding="utf-8")
)
pytestmark = [pytest.mark.unit, pytest.mark.ac("WP12-A3")]


@pytest.mark.case("baseline-wire-bytes")
@pytest.mark.parametrize("name", WIRES)
def test_historical_governance_wire_round_trips_byte_for_byte(name):
    raw = WIRES[name].encode()
    row = getattr(model, name).model_validate_json(raw)
    assert canonical_json(row.model_dump(mode="json")) == raw


@pytest.mark.case("nine-independent-fields")
@settings(max_examples=48, derandomize=True, deadline=None)
@given(st.integers(-1000, 1000), st.sampled_from(("read", "review", "reconcile")))
def test_each_action_field_changes_the_digest_and_member_order_does_not(number, step):
    fields = json.loads(WIRES["ActionIntent"])
    fields.pop("digest")
    fields.update(step=step, parameters={"reading": number, "note": {"first": True, "last": False}})

    def project(values):
        return action_digest(ActionIntent.model_validate_json(canonical_json(values)))

    expected = digest(
        {
            key: fields[key]
            for key in (
                "tenant",
                "task",
                "plan",
                "step",
                "capability",
                "target",
                "parameters",
                "expected_effect",
                "idempotency_key",
            )
        }
    )
    assert project(fields) == expected
    for key in ("task", "plan", "capability", "target"):
        other = deepcopy(fields)
        other[key]["revision"] += 1
        assert project(other) != expected, key
    for key, value in (
        ("tenant", "other workshop"),
        ("step", step + " next"),
        ("parameters", {"reading": number + 1}),
        ("expected_effect", digest("other effect")),
        ("idempotency_key", "second key"),
    ):
        assert project(fields | {key: value}) != expected, key
    reordered = dict(reversed(fields.items())) | {
        "parameters": {"note": {"last": False, "first": True}, "reading": number}
    }
    assert project(reordered) == expected
