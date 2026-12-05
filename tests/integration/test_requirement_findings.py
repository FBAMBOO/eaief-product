"""Case 041 and its neighbours, from original registered source to persisted decision."""

import json

import pytest

from eaief.model import Evidence, Gap, SufficiencyReport
from eaief.ports import transaction
from eaief.services.catalog.witnesses import audience
from eaief.services.requirements.evidence import EvidenceSearch
from eaief.services.requirements.store import reference
from tests.catalog.examples import finding
from tests.oracles.sufficiency import FINDINGS
from tests.requirements.examples import gate, register, requirement, source, spec, workshop

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-06"),
    pytest.mark.case("T-AC06-R"),
]


@pytest.mark.parametrize(
    "indices",
    [range(0, 4), range(4, 8), range(8, 10)],
    ids=["subject-roles", "authority-and-status", "both-conclusions"],
)
async def test_case_041_and_neighbours(world, indices):
    w = world
    catalog, service = await workshop(w)
    # Distinct identifiers prevent one scenario's witness from answering another.
    for i in indices:
        name, raw_subjects, proposition, status, approved, conclusion, reason, decision = FINDINGS[
            i
        ]
        names = {n: f"{n} {i}" for n in ("North", "South", "East")}
        left, right = names["North"], names["South"]
        subjects = tuple(names[n] for n in raw_subjects)
        task = w.target("task", "tsk")
        s = spec(w, f"case {i}", left, right)
        r = requirement(w, left=left, right=right)
        if subjects:
            raw = finding(subjects, conclusion, status) | {"predicate": proposition}
            await source(catalog, {"record": raw}, subjects if approved else (left,), proposition)
        p = await register(w, service, task, s, (r,))
        now = catalog.later()
        async with transaction(w.database.store, w.ctx, write=False) as u:
            evaluator = EvidenceSearch(
                u,
                catalog.catalogue,
                w.ctx,
                await audience(u, w.ctx),
                task,
                now,
                now,
                now,
                await (await u.repository(Evidence)).list(),
            )
            raw_match = await evaluator.match(s, r, ())
        report = await service.evaluate(w.request(), gate(w, task))
        assert (report.decision, report.profile) == (decision, reference(p))
        async with transaction(w.database.store, w.ctx, write=False) as u:
            stored = await (await u.repository(SufficiencyReport)).get(reference(report))
            gaps = [await (await u.repository(Gap)).get(g) for g in stored.gaps]
        assert [g.reason for g in gaps] == ([reason] if reason else [])
        assert raw_match.reason == reason
        if reason:
            assert not raw_match.evidence and not stored.evidence and stored.assessments[0].hard
        else:
            assert [json.loads(v) for v in raw_match.conclusions] == [conclusion]
            assert stored.assessments[0].conclusions == raw_match.conclusions
            assert stored.evidence == raw_match.evidence and len(stored.evidence) == 1
        print(
            f"041 backend={w.database.name} case={name!r} raw={raw_match.reason or raw_match.conclusions[0]} witnesses={len(raw_match.evidence)} decision={stored.decision} gaps={[g.reason for g in gaps]}"
        )
