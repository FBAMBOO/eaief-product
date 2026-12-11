"""Compare registered witnesses with the segments a destination actually receives."""

import pytest

from eaief.model import ContextBlock, ContextPackage, EmbeddingSegment, Evidence
from eaief.model.context import ContextOmission
from eaief.ports import transaction
from eaief.services.retrieval.embedding import read_embedding_segments
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding
from tests.oracles.context import package_digest
from tests.requirements.examples import gate, reasons, register, requirement, source, spec, workshop
from tests.requirements.historical import publish_blank_report

pytestmark = [pytest.mark.acceptance, pytest.mark.anyio, pytest.mark.ac("AC-08")]


@pytest.mark.case("optional-witness-no-longer-in-force")
async def test_optional_witness_superseded_after_evaluation(world):
    w = world
    catalogue, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    task = w.target("task", "tsk")
    specification = spec(w)
    member = requirement(w, priority="optional", predicate="colour")
    await register(w, gates, task, specification, (requirement(w), member))
    pair = specification.subjects
    await source(catalogue, {"hard": finding(pair, "Required finding")}, pair)

    def record(text):
        return {"colour": finding(pair, text) | {"predicate": "colour"}}

    origin = await source(catalogue, record("Blue"), pair, "colour")
    catalogue.later()
    g = gate(w, task)
    report = await gates.evaluate(w.request(), g)
    assert report.decision == "ready"

    async def build():
        return await projection.project(w.request(), command(w, task, g.stage, adapter))

    before = await build()
    item = next(i for i in before.items if i.predicate == "colour")
    assert item.text == "Blue" and item.standing == ("final",) and not item.pinned
    assert item.evidence in report.evidence and not before.omissions
    catalogue.later()
    changed = await catalogue.sources.configure(
        w.request(), origin, catalogue.configuration(record("Green")), {}
    )
    await catalogue.ingest(changed)
    await catalogue.derive(changed)
    after = await build()
    assert [i.text for i in after.items] == ["Required finding"]
    assert after.omissions == (ContextOmission(evidence=item.evidence, reason="not_in_force"),)
    print(f"{w.database.name} raw=Blue,superseded delivered=not_in_force sibling=Required finding")


@pytest.mark.case("per-segment-blank-omission-and-byte-control")
@pytest.mark.parametrize("hard", [True, False])
async def test_blank_witnesses_and_mixed_segments(world, hard):
    w = world
    catalogue, gates = await workshop(w)
    projection, adapter = await service(w, gates)
    for pos, conclusion in enumerate(
        ("", "    ", ["", "    ", "  exact finding  "], "  valid finding  ")
    ):
        task = w.target("task", "tsk")
        subjects = (f"Station {pos}", "South")
        specification = spec(w, kind=f"Blank case {pos}", left=subjects[0], right=subjects[1])
        member = requirement(
            w, left=subjects[0], right=subjects[1], priority="required" if hard else "optional"
        )
        profile = await register(w, gates, task, specification, (member,))
        await source(catalogue, {"finding": finding(subjects, conclusion)}, subjects)
        catalogue.later()
        g = gate(w, task)
        report = await gates.evaluate(w.request(), g)
        if conclusion in ("", "    "):
            assert report.decision == ("blocked" if hard else "not_applicable")
            assert not report.evidence and await reasons(w, report) == ("unverified",)
            report = await publish_blank_report(w, catalogue, g, specification, profile, member)
        assert report.decision == ("ready" if hard else "not_applicable")
        (ref,) = report.evidence
        values = conclusion if isinstance(conclusion, list) else [conclusion]
        locators = [
            f"json:/conclusion/{i}" if isinstance(conclusion, list) else "json:/conclusion"
            for i in range(len(values))
        ]
        async with transaction(w.database.store, w.ctx, False) as unit:
            witness = await (await unit.repository(Evidence)).get(ref)
            segments = tuple(
                EmbeddingSegment(object_ref=witness.object_ref, locator=loc) for loc in locators
            )
            raw = await read_embedding_segments(unit, w.ctx, segments)
        assert [part.text for part in raw] == values
        result = await projection.project(w.request(), command(w, task, g.stage, adapter))
        print(f"{w.database.name} hard={hard} raw={values!r} delivered={type(result).__name__}")
        if not any(v.strip() for v in values) and hard:
            assert result == ContextBlock(reason="blank_text", decision=report.decision)
            continue
        assert isinstance(result, ContextPackage)
        assert [(i.locator, i.text, i.pinned) for i in result.items] == [
            (loc, value, hard) for loc, value in zip(locators, values, strict=True) if value.strip()
        ]
        assert [(o.evidence, o.locator, o.reason) for o in result.omissions] == [
            (ref, loc, "blank")
            for loc, value in zip(locators, values, strict=True)
            if not value.strip()
        ]
        assert result.content_digest == package_digest(result)
