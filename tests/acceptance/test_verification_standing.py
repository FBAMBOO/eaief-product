"""Only captured conclusions in force on both clocks can support an answer."""

from dataclasses import asdict
from datetime import timedelta

import pytest

from eaief.model import ContextPackage, GatePublication, SufficiencyReport
from eaief.ports import transaction
from eaief.services.requirements.publication import publish_gate
from eaief.services.requirements.store import reference
from eaief.services.retrieval.citations import evidence_segments
from eaief.services.verification.witnesses import read_witnesses
from tests.acceptance.test_context_projection import command
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.catalog.examples import finding, witnesses
from tests.requirements.examples import gate, revise

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("delivery-record-standing"),
]


async def test_two_clocks_status_blank_and_supersession(world):
    w = world
    t = await scene(w)
    cat = t.catalogue
    start = cat.later()
    end = start + timedelta(minutes=5)
    rows = {
        name: finding(t.s.subjects, value, status)
        | {"start": start.isoformat(), "end": end.isoformat()}
        for name, value, status in (
            ("No-objection", "X", "final"),
            ("Final", "X", "draft"),
            ("Previously accepted", "X", "withdrawn"),
            ("Empty members", {"value": None}, "final"),
        )
    }
    origin = await cat.source(
        rows,
        t.s.subjects,
        "inspection",
        binding=revise(cat.binding, valid_from="start", valid_until="end"),
    )
    await cat.ingest(origin)
    learned = cat.later()
    await cat.derive(origin)
    refs = {e.locator: ref for e, ref in await witnesses(w)}
    good, draft, withdrawn, blank = [refs[name + ".json"] for name in rows]
    f = t.verify.formats[0]
    async with transaction(w.database.store, w.ctx, False) as u:
        fmt = await t.verify.registry.read(u, f.name, f.version, f.digest)
        items = [
            item
            for ref in (good, draft, withdrawn, blank)
            for item in (await evidence_segments(u, w.ctx, ref, start, learned)).items
        ]
    # A captured historical package can contain context beyond the selected hard witness.
    # The same source rows and package members are used on either side of the clock edges.
    captured = revise(t.package, items=[i.model_dump(mode="json") for i in items])

    async def resolve(at, known):
        async with transaction(w.database.store, w.ctx, False) as u:
            return await read_witnesses(w.ctx, u, cat.catalogue, captured, (fmt,), at, known)

    before = await resolve(start - timedelta(microseconds=1), learned)
    unknown = await resolve(start, learned - timedelta(microseconds=1))
    active = await resolve(start, learned)
    expired = await resolve(end, learned)
    assert good not in before and good not in unknown
    assert active[good].final and active[good].captured and active[good].value == "X"
    assert not active[draft].final and not active[withdrawn].final
    assert active[draft].standing == ("draft",) and active[withdrawn].standing == ("withdrawn",)
    assert not expired[good].final and "expired" in expired[good].standing
    text = raw(part(t))
    obs = await observe(w, t.ctx, t.adapter, t.package, text)
    collect = await t.verify.prepare(w.request(), t.task, obs)
    async with transaction(w.database.store, w.ctx, False) as u:
        basis = await collect(u)
    claim, positive = (await t.verify.assess(w.request(), t.task, obs)).assessed[0]
    assert positive.outcome == "supported"
    from eaief.model import CitedValue

    async def assess(records, cited):
        c = revise(
            claim,
            citations=[asdict(i) for i in cited],
            source_spans=[
                CitedValue(evidence=i, pointer="/conclusion").model_dump(mode="json") for i in cited
            ],
        )
        return await t.verify._assess_claim(
            w.ctx, frozenset(), c, basis.requirements[0], captured, (fmt,), records, (), True, {}
        )

    for ref in (draft, withdrawn):
        result = await assess(active, (good, ref))
        assert result.verifiers[0].outcome == "supported"
        assert result.outcome == "unsupported" and "not_final_in_force" in {
            r.code for r in result.check_reasons
        }
    empty = await assess(active, (blank,))
    assert empty.outcome == "unsupported" and "unavailable_conclusion" in {
        r.code for r in empty.check_reasons
    }
    assert (await assess(active, (good,))).outcome == "supported"
    for historical in (before, unknown, expired):
        assert (await assess(historical, (good,))).outcome == "unsupported"
    cat.later()
    rows["No-objection"] = rows["No-objection"] | {"conclusion": "replacement"}
    new = await cat.sources.configure(w.request(), origin, cat.configuration(rows), {})
    await cat.ingest(new)
    await cat.derive(new)
    closed = await resolve(start, cat.later())
    assert not closed[good].final and "superseded" in closed[good].standing
    assert (await assess(closed, (good,))).outcome == "unsupported"


async def test_equal_authority_contrary_final_is_recorded_on_the_stored_answer(world):
    w = world
    # The published Text contract accepts the file separator as a nonblank scalar.
    conclusion = "\u001c"
    t = await scene(w, value=conclusion)
    good = t.package.items[0].evidence
    positive = raw(part(t, value=conclusion))
    obs = await observe(w, t.ctx, t.adapter, t.package, positive)
    assert (await publish(t, release(t, obs)))[1].disposition == "released"
    cat = t.catalogue
    other = await cat.source(
        {"Same authority": finding(t.s.subjects, "different")}, t.s.subjects, "inspection"
    )
    await cat.ingest(other)
    await cat.derive(other)
    ref = next(r for row, r in await witnesses(w) if row.locator == "Same authority.json")
    now = cat.later()
    async with transaction(w.database.store, w.ctx) as unit:
        repo = await unit.repository(SufficiencyReport)
        origin = await repo.get(t.package.sufficiency_report)
        updated = revise(origin, id=w.service.ids.new("suf"), evidence=[asdict(good), asdict(ref)])
        await repo.append(updated, 0)
        await publish_gate(
            unit,
            t.task,
            t.package.stage,
            GatePublication(
                report=reference(updated),
                specification=reference(t.s),
                as_of=now,
                known_at=now,
                condition_details=(),
            ),
        )
    t.package = await t.ctx.project(
        w.request(), command(w, t.task, gate(w, t.task).stage, t.adapter)
    )
    assert isinstance(t.package, ContextPackage) and {i.evidence for i in t.package.items} == {
        good,
        ref,
    }
    obs = await observe(w, t.ctx, t.adapter, t.package, positive)
    _, held, assessed, certificates = await publish(t, release(t, obs))
    ((_, result),) = assessed
    assert (
        held.disposition == "withheld"
        and held.raw_answer == positive
        and held.delivered_answer is None
    )
    assert result.outcome == "contradicted" and result.verifiers[0].outcome == "supported"
    assert result.competing_evidence == (ref,) and "contrary_final" in {
        r.code for r in result.check_reasons
    }
    assert any(ref in c.counterevidence for c, _, _ in certificates)
