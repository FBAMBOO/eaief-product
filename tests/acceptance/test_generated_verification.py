"""Generate unfamiliar records and compare every assessment and decision with construction truth."""

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from tests.acceptance.s1_verification_scenes import historical_package, observe_script, wire
from tests.acceptance.test_verification_delivery import publish, release, scene
from tests.oracles.s1_verification import construction_outcome
from tests.policy.examples import make_world

pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.anyio,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("generated-verification"),
]


@pytest.mark.parametrize("boundary", ["eligible", "status", "identity", "period", "authority"])
@settings(
    max_examples=2, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    serial=st.integers(1, 10**8),
    status=st.sampled_from(("draft", "withdrawn")),
    period=st.sampled_from(("future", "expired", "late", "superseded")),
    reversed_roles=st.booleans(),
    number=st.integers(-(10**6), 10**6),
)
async def test_generated_records_and_dispositions(
    database, boundary, serial, status, period, reversed_roles, number
):
    # Every Hypothesis example gets a new tenant; the database fixture is transport only.
    w = await make_world(database)
    left = f"Station {serial}"
    predicate = f"measured-count-{serial}"
    t = await scene(
        w,
        left=left,
        predicates=("protocol", predicate),
        optional=(predicate,),
        without_evidence=(predicate,),
    )
    subjects = t.s.subjects
    if boundary == "identity":
        subjects = subjects[::-1] if reversed_roles else (left, "East")
    actual = {
        "label": f"Reading {serial}",
        "value": number,
        "predicate": predicate,
        "status": status if boundary == "status" else "final",
        "period": period if boundary == "period" else "current",
        "authority": f"Visiting office {serial}" if boundary == "authority" else "Workshop",
    }
    await historical_package(t, actual, subjects)
    for proposed in (number, number + 1):
        expected, disposition = construction_outcome(
            final=actual["status"] == "final",
            same_subjects=subjects == t.s.subjects,
            in_period=actual["period"] == "current",
            authorised=actual["authority"] == "Workshop",
            same_value=proposed == number,
        )
        text = wire(
            t,
            {
                "form": "structured",
                "parts": [
                    {
                        "kind": "record",
                        "predicate": predicate,
                        "subjects": list(t.s.subjects),
                        "value": proposed,
                        "citation": "historical",
                    }
                ],
            },
        )
        obs = await observe_script(t, text)
        _, row, ((claim, assessment),), _ = await publish(t, release(t, obs))
        assert claim.proposition.value == proposed
        assert (assessment.outcome, row.disposition) == (expected, disposition)
        assert row.raw_answer == text and row.delivered_answer == (
            text if disposition == "released" else None
        )
