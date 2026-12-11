"""A blank conclusion and a supported one for the same subjects exercise the public gate."""

import pytest

from eaief.kernel.canonical import canonical_json
from tests.catalog.examples import finding, witnesses
from tests.requirements.examples import gate, reasons, register, requirement, source, spec, workshop

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio, pytest.mark.ac("AC-19")]


@pytest.mark.case("blank-final-and-nonblank-control-for-identical-pair")
async def test_blank_and_supported_conclusions_for_the_same_pair(world):
    w = world
    catalogue, gates = await workshop(w)
    task = w.target("task", "tsk")
    specification = spec(w)
    pair = specification.subjects
    await register(w, gates, task, specification, (requirement(w),))

    async def evaluate():
        catalogue.later()
        return await gates.evaluate(w.request(), gate(w, task))

    blanks = {"blank": finding(pair, " \t\u00a0")}
    await source(catalogue, blanks, pair)
    blocked = await evaluate()
    assert blocked.decision == "blocked" and not blocked.evidence
    assert await reasons(w, blocked) == ("unverified",)
    assert blocked.assessments[0].subjects == pair and blocked.assessments[0].state == "gap"

    more = {"blank siblings": finding(pair, {"values": ["", "  "]})}
    value = "  inspection passed  "
    await source(catalogue, more | {"positive": finding(pair, value)}, pair)
    ready = await evaluate()
    stored = {e.conclusion: (e, ref) for e, ref in await witnesses(w)}
    assert set(stored) == {
        canonical_json(x).decode() for x in (" \t\u00a0", {"values": ["", "  "]}, value)
    }
    row, ref = stored[canonical_json(value).decode()]
    assert row.subjects == pair and row.record_status == "final" and row.predicate == "inspection"
    assert row.authority.subjects == pair and "inspection" in row.authority.predicates
    assert ready.decision == "ready" and not ready.gaps and ready.evidence == (ref,)
    assert ready.assessments[0].conclusions == (row.conclusion,)
