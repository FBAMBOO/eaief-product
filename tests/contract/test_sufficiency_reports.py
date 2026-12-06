"""The one gate-result contract, its historical wire bytes and all six decision outcomes."""

import json
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from eaief.kernel.errors import InvalidValue
from eaief.model import SufficiencyReport
from eaief.model.information import LifecycleStatus as Status
from eaief.model.tasks import EvidenceSelector
from eaief.services.requirements.gate import decide
from tests.oracles.sufficiency import expected_decision

pytestmark = [pytest.mark.contract, pytest.mark.ac("AC-05", "AC-06"), pytest.mark.case("T-AC05-R")]

# Captured by running the checkpoint 1 serializer on the profiled example.
ARCHIVED = (
    '{"id":"suf_00000000-0000-7000-8000-000000000001","tenant":"workshop","revision":1,'
    '"created_at":"2025-01-01T00:00:00Z","created_by":"curator","digest":"sha256:f809d08681b452c237886dfecdad0f6227e1d5a6da32856c68735acc1d42648d",'
    '"task":{"kind":"task","id":"tsk_00000000-0000-7000-8000-000000000001","revision":1,"tenant":"workshop"},'
    '"profile":{"kind":"requirement_profile","id":"prf_00000000-0000-7000-8000-000000000001","revision":1,"tenant":"workshop"},'
    '"decision":"ready","gaps":[],"evidence":[{"kind":"evidence","id":"evd_00000000-0000-7000-8000-000000000001","revision":1,"tenant":"workshop"}],"conditions":[]}'
)


def validator():
    bundle = json.loads(
        (Path(__file__).resolve().parents[2] / "contracts/v3/eaief.v3.schema.json").read_bytes()
    )
    return Draft202012Validator({"$defs": bundle["$defs"], "$ref": "#/$defs/EvaluateGateResult"})


def test_one_wire_kind_and_byte_identical_profiled_history():
    before = json.loads(ARCHIVED)
    assert SufficiencyReport.model_validate_json(ARCHIVED).model_dump_json() == ARCHIVED
    validate = validator()
    validate.validate(before)
    old_digest = before.pop("digest")
    profiled = before.pop("profile")
    bare = before | {
        "decision": "not_evaluated",
        "evidence": [],
        "unevaluated_reason": "derivation_off",
    }
    for reason in ("derivation_off", "derivation_denied", "derivation_unavailable"):
        record = SufficiencyReport.model_validate_json(
            json.dumps(bare | {"unevaluated_reason": reason})
        )
        wire = json.loads(record.model_dump_json())
        validate.validate(wire)
        assert wire["id"] == before["id"] and "profile" not in wire and wire["digest"] != old_digest
    empty = bare | {"profile": profiled, "unevaluated_reason": "empty_profile"}
    empty_record = SufficiencyReport.model_validate_json(json.dumps(empty))
    validate.validate(json.loads(empty_record.model_dump_json()))
    assert empty_record.profile is not None
    cases = [
        bare | {"decision": outcome}
        for outcome in ("ready", "conditional", "awaiting_input", "blocked", "not_applicable")
    ]
    cases.extend(
        [
            bare | {"profile": None},
            bare | {"conditions": ["Name a requirement."]},
            bare | {"unevaluated_reason": "other"},
            bare | {"unevaluated_reason": "empty_profile"},
            bare | {"evidence": json.loads(ARCHIVED)["evidence"]},
            {k: v for k, v in bare.items() if k != "unevaluated_reason"},
            empty | {"decision": "blocked"},
        ]
    )
    gap = {
        "kind": "gap",
        "id": before["id"].replace("suf_", "gap_"),
        "tenant": "workshop",
        "revision": 1,
    }
    req = gap | {"kind": "other_registered", "id": gap["id"].replace("gap_", "rqt_")}
    assessed = {"requirement": req, "hard": True, "state": "gap", "gap": gap}
    for outcome in ("ready", "conditional"):
        cases.append(
            before
            | {
                "profile": profiled,
                "decision": outcome,
                "conditions": ["Get the source."] if outcome == "conditional" else [],
                "gaps": [gap],
                "assessments": [assessed],
            }
        )
    cases.append(before | {"profile": profiled, "decision": "conditional", "conditions": []})
    for malformed in cases:
        assert not validate.is_valid(malformed | {"digest": old_digest}), malformed
        with pytest.raises(InvalidValue):
            SufficiencyReport.model_validate_json(json.dumps(malformed))


@pytest.mark.parametrize("channel", ("catalogue", "retrieval"))
def test_entity_mapping_refuses_explicit_draft(channel):
    fields = dict(
        channel=channel,
        type_id="eaief.entity",
        type_revision=1,
        subject_fields=("station",),
        predicate="entity",
    )
    for options in ({}, {"record_status": "final"}):
        selector = EvidenceSelector.model_validate(fields | {"entity_mapping": True} | options)
        assert selector.record_status == options.get("record_status")
    ordinary = EvidenceSelector.model_validate(fields | {"record_status": "draft"})
    assert ordinary.record_status == "draft" and not ordinary.entity_mapping
    with pytest.raises(InvalidValue, match="draft"):
        EvidenceSelector.model_validate_json(
            json.dumps(fields | {"entity_mapping": True, "record_status": "draft"})
        )


def test_decision_order_over_all_small_profiles():
    outcomes = set()
    for status in ("absent", "empty", "active", "candidate"):
        for hard, soft, unresolved in product(
            ([], [True], [False], [True, False]), ([], [True], [False]), (True, False)
        ):
            profile = (
                None
                if status == "absent"
                else SimpleNamespace(
                    requirements=() if status == "empty" else ("listed",),
                    lifecycle_status=Status.CANDIDATE if status == "candidate" else Status.ACTIVE,
                )
            )
            assessments = [
                SimpleNamespace(hard=required, state="satisfied" if met else "gap")
                for required, data in ((True, hard), (False, soft))
                for met in data
            ]
            value = decide(
                profile,
                assessments,
                ["field"] if unresolved else [],
                ["condition"] if False in soft else [],
            )
            assert value == expected_decision(status, hard, soft, unresolved)
            outcomes.add(value)
    assert outcomes == {
        "ready",
        "conditional",
        "blocked",
        "not_applicable",
        "not_evaluated",
        "awaiting_input",
    }


def test_freshness_uses_known_time_and_a_closed_integer_boundary():
    from datetime import UTC, datetime, timedelta

    from eaief.services.requirements.evidence import freshness

    now = datetime(2025, 1, 1, tzinfo=UTC)
    assert freshness(now, None, 10) == "unknown"
    assert freshness(now, now + timedelta(microseconds=1), 10) == "unknown"
    assert freshness(now, now - timedelta(seconds=10), 10) is None
    assert freshness(now, now - timedelta(seconds=10, microseconds=1), 10) == "expired"
    assert freshness(now, None, None) is None
