"""Check disjoint answer forms, immutable raw bytes and the two possible support witnesses."""

import json
from hashlib import sha256

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from eaief.kernel.errors import InvalidValue
from eaief.model import (
    BlankOutputDelivery,
    ClaimAssessment,
    Delivery,
    DeliveryRecord,
    ModelObservation,
)
from tests.unit.test_revision_digest import example_json

pytestmark = [pytest.mark.contract, pytest.mark.ac("AC-19"), pytest.mark.case("verification-wire")]


def accepts(model, wire):
    try:
        return model.model_validate_json(json.dumps(wire))
    except InvalidValue:
        return None


@pytest.fixture(scope="module")
def answer_examples():
    return {
        model: json.loads(example_json(model))
        for model in (ModelObservation, Delivery, BlankOutputDelivery)
    }


@given(st.text())
@example("")
@example("   ")
@example("\u001c")
@example("\u0085")
@example("X")
@settings(max_examples=120, deadline=None)
def test_every_storable_output_has_exactly_one_delivery_form(answer_examples, raw):
    observation = answer_examples[ModelObservation] | {"output": raw}
    observation.pop("call", None)
    assert ModelObservation.model_validate_json(json.dumps(observation)).output == raw
    ordinary = answer_examples[Delivery] | dict(
        raw_answer=raw, delivered_answer=raw, disposition="released"
    )
    encoded = raw.encode()
    measures = dict(
        raw_answer=raw, raw_digest="sha256:" + sha256(encoded).hexdigest(), byte_count=len(encoded)
    )
    blank = answer_examples[BlankOutputDelivery] | dict(raw=measures, disposition="withheld")
    decisions = [
        d
        for d in (accepts(Delivery, ordinary), accepts(BlankOutputDelivery, blank))
        if d is not None
    ]
    assert len(decisions) == 1
    decision = decisions[0]
    assert decision.raw_answer.encode() == encoded
    assert decision.delivered_answer == (raw if isinstance(decision, Delivery) else None)
    result = DeliveryRecord(decision=decision)
    assert DeliveryRecord.model_validate_json(result.model_dump_json()) == result
    if isinstance(decision, BlankOutputDelivery):
        for invalid in (
            dict(disposition="released"),
            dict(disposition="qualified"),
            dict(delivered_answer=raw),
            dict(assessments=[]),
            dict(claim_presence=[blank["claim_presence"][0] | {"present": True}]),
            dict(raw=measures | {"byte_count": len(encoded) + 1}),
            dict(raw=measures | {"raw_digest": "sha256:" + "0" * 64}),
        ):
            assert accepts(BlankOutputDelivery, blank | invalid) is None


def test_supported_assessment_requires_exclusively_a_final_witness_or_a_typed_gap():
    wire = json.loads(example_json(ClaimAssessment))
    witness = dict(wire["claim"], kind="evidence", id=wire["claim"]["id"].replace("clm_", "evd_"))
    base = wire | dict(
        outcome="supported",
        identity_matches=True,
        authoritative=True,
        conclusion_supported=True,
        competing_evidence=[],
    )
    gap = wire["gap_witness"]
    for records, cited_gap, final, supported in [
        ([witness], None, True, True),
        ([], gap, False, True),
        ([witness], gap, True, False),
        ([], None, False, False),
        ([witness], None, False, False),
        ([], gap, True, False),
    ]:
        assert (
            accepts(
                ClaimAssessment,
                base | dict(witnesses=records, gap_witness=cited_gap, final_in_force=final),
            )
            is not None
        ) == supported


def test_wp10_revision_bytes_and_digests_are_unchanged_for_all_extended_records():
    from pathlib import Path

    from eaief.kernel.canonical import canonical_json
    from eaief.model import Claim, ReasoningCertificate, Validation

    records = json.loads(
        Path(__file__).with_name("verification_legacy.json").read_text(encoding="utf-8")
    )
    for model in (Claim, ClaimAssessment, ReasoningCertificate, Validation, Delivery):
        old = records[model.__name__]
        value = model.model_validate_json(canonical_json(old))
        assert value.digest == old["digest"]
        assert canonical_json(value.model_dump(mode="json")) == canonical_json(old)
        if model is Delivery:
            assert DeliveryRecord(decision=value).decision == value
