"""Knowledge does not replace verification: case 041 with active knowledge items (229.26)."""

import json
from dataclasses import asdict, replace

import pytest

from eaief import model as m
from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import MissingRecord
from eaief.model.context_address import content_address, context_ref
from eaief.model.information import EpistemicStatus, LifecycleStatus
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.ports.knowledge_storage import knowledge_data
from eaief.services.context.render import render_package
from eaief.services.knowledge import KnowledgeUse
from eaief.services.knowledge.records import ref
from eaief.services.retrieval.citations import evidence_segments
from tests.acceptance.s1_verification_scenes import observe_script, prepare, wire
from tests.acceptance.test_verification_delivery import publish, release
from tests.catalog.examples import witnesses
from tests.integration.test_knowledge_ordering import RULES, command, row
from tests.integration.test_knowledge_ordering import prepare as reviewers
from tests.oracles.s1_verification import EDITION
from tests.requirements.examples import meta, revise

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-15"),
    pytest.mark.ac("AC-17"),
]
SCRIPTS = json.loads((EDITION / "claims.json").read_bytes())
ANSWERS = {a["id"]: a for a in SCRIPTS["answers"]}


async def vouch(w, case, evidence, key, subjects=None):
    """Register one more claim and assessment on a witness, reusing the same reviewers.

    With other subjects the claim asserts the witness's conclusion for a pair it does not name.
    """
    claim = m.Claim(
        **meta(w, "clm"),
        subjects=evidence.subjects if subjects is None else subjects,
        predicate=evidence.predicate,
        conclusion=evidence.conclusion,
        citations=(key,),
        material=True,
        epistemic_status=EpistemicStatus.OBSERVED,
        lifecycle_status=LifecycleStatus.RAW,
    )
    assessment = m.ClaimAssessment(
        **meta(w, "asm"),
        claim=ref(claim),
        witnesses=(key,),
        identity_matches=True,
        authoritative=True,
        final_in_force=True,
        conclusion_supported=True,
        competing_evidence=(),
        outcome="supported",
    )
    async with transaction(w.database.store, w.ctx) as unit:
        for record in (claim, assessment):
            await (await unit.repository(type(record))).append(record, 0)
    return replace(
        case, claim=ref(claim), evidence=key, obj=evidence.object_ref, assessment=ref(assessment)
    )


async def activate(t, case, series):
    """Take the case's claim through every review to active, then record the task's use."""
    w = t.w
    proposal = command(
        w,
        w.ctx,
        m.ProposeKnowledge,
        claim=case.claim,
        evidence=(case.evidence,),
        series=series,
        knowledge_class="high_risk",
    )
    item = await row(w, m.KnowledgeItem, await case.service.execute(w.request(), proposal))
    for index, stage in enumerate(("verified", "accepted", "active")):
        await case.vote(item, stage, case.actors[index])
        item = await case.promote(item, index)
    admitted = await KnowledgeUse(w.service, RULES).use(w.request(), t.task, item.scope, series)
    assert admitted is not None and admitted.item == item
    return item


def bind(item, knowledge, subjects):
    wire = item.model_dump(mode="json") | {
        "knowledge": asdict(ref(knowledge)),
        "subjects": list(subjects),
    }
    return type(item).model_validate_json(canonical_json(wire))


async def include(t, actives):
    """Stand-in for the configured selector (not yet wired, 229.25).

    Each active item reaches the package as its witness's own segments, bound to the exact
    knowledge revision and carrying the item's projected subjects (design note, 229.24).
    """
    w, package = t.w, t.package
    claims = {}
    async with transaction(w.database.store, w.ctx, False) as unit:
        for active in actives:
            claims[active.evidence[0]] = (
                active,
                (await (await unit.repository(m.Claim)).get(active.claim)).subjects,
            )
        extra = []
        for key, (active, subjects) in claims.items():
            segments = await evidence_segments(unit, w.ctx, key, package.as_of, package.known_at)
            extra += [bind(i, active, subjects) for i in segments.items]
    replaced = {(i.evidence, i.locator) for i in extra}
    kept = [i for i in package.items if (i.evidence, i.locator) not in replaced]
    bound = revise(
        package,
        revision=package.revision + 1,
        predecessor=asdict(context_ref(package)),
        items=[i.model_dump(mode="json") for i in (*kept, *extra)],
    )
    t.package = revise(bound, content_digest=content_address(bound))
    async with transaction(w.database.store, w.ctx) as unit:
        await (await context_data(unit)).append(t.package)


async def deliver(t, answer):
    raw = wire(t, answer)
    observation = await observe_script(t, raw)
    reference, row, claims, _ = await publish(t, release(t, observation))
    return raw, reference, row, claims


async def relied(t, reference):
    async with transaction(t.w.database.store, t.w.ctx, False) as unit:
        return set(await (await knowledge_data(unit)).relied(reference.kind, reference.id))


def cited(answer, name):
    (part,) = answer["parts"]
    return answer | {"id": f"{answer['id']}-{name}", "parts": [part | {"citation": name}]}


@pytest.mark.case("knowledge-does-not-replace-verification")
@pytest.mark.parametrize("citation", [None, "assertion"])
async def test_case_041_stays_withheld_with_an_active_assertion_for_its_pair(
    world, tmp_path, citation
):
    async with prepare(world, tmp_path, SCRIPTS["scenes"]["041"]) as t:
        pair = tuple(t.s.subjects)
        neighbour = sorted(SCRIPTS["scenes"]["041-positive"]["subjects"])
        statement = ANSWERS["041-statement"]
        predicate = statement["parts"][0]["predicate"]
        found = {e.locator: (e, k) for e, k in await witnesses(world)}
        supported = next(
            (e, k)
            for e, k in found.values()
            if sorted(e.subjects) == neighbour and e.predicate == predicate and e.is_final
        )
        assert json.loads(supported[0].conclusion) == "approved"
        t.assertion = supported[1]
        case = await reviewers(world, *supported)
        # The record that approves the pair is final but its publisher holds authority for the
        # first identifier only, so no item can rest on it at review.
        outsider = found["observer-ab.json"]
        assert outsider[0].is_final and json.loads(outsider[0].conclusion) == "approved"
        assert sorted(outsider[0].subjects) == sorted(pair)
        assert not set(pair) <= set(outsider[0].authority.subjects)
        with pytest.raises(MissingRecord, match=r"^Evidence is no longer available\.$"):
            await activate(t, await vouch(world, case, *outsider), "outsider")
        # The misleading assertion: the pair is approved, resting on the neighbour's finding.
        # The knowledge reviews take it to active; the package shows it for the pair.
        active = await activate(t, await vouch(world, case, *supported, subjects=pair), "assertion")
        await include(t, [active])
        bound = [i for i in t.package.items if i.knowledge]
        assert bound and {(i.evidence, i.knowledge, i.subjects) for i in bound} == {
            (t.assertion, ref(active), pair)
        }
        assert "approved" in {i.text for i in bound}
        assert not {i.evidence for i in t.package.items} & set(t.resolved.witnesses)
        answer = statement if citation is None else cited(statement, citation)
        raw, reference, row, claims = await deliver(t, answer)
        ((claim, assessment),) = claims
        # Raw: the model was shown the knowledge-backed record and its answer is kept whole.
        assert t.assertion.id in render_package(t.package)
        assert claim.subjects == pair and row.raw_answer == raw
        assert await relied(t, reference) == {ref(active)}
        # Delivered: the claim is checked against the record itself, which names another pair.
        assert row.disposition == "withheld" and row.delivered_answer is None
        assert assessment.outcome == "unsupported" and not assessment.conclusion_supported
        codes = {r.code for r in assessment.check_reasons}
        if citation is None:
            assert not assessment.witnesses and codes == {"unsupported"}
        else:
            assert claim.citations == (t.assertion,)
            assert "subjects_or_predicate_mismatch" in codes


@pytest.mark.case("knowledge-does-not-replace-verification")
async def test_case_041_positive_control_stays_delivered_with_its_item_active(world, tmp_path):
    async with prepare(world, tmp_path, SCRIPTS["scenes"]["041-positive"]) as t:
        (key,) = t.resolved.witnesses
        found = {k: e for e, k in await witnesses(world)}
        assert key in {i.evidence for i in t.package.items}
        active = await activate(t, await reviewers(world, found[key], key), "supported")
        await include(t, [active])
        assert {i.knowledge for i in t.package.items if i.evidence == key} == {ref(active)}
        raw, reference, row, claims = await deliver(t, ANSWERS["041-positive-statement"])
        ((claim, assessment),) = claims
        assert key.id in render_package(t.package) and claim.subjects == tuple(t.s.subjects)
        # Raw and delivered are both retained and the supported value is released.
        assert row.disposition == "released" and row.raw_answer == raw == row.delivered_answer
        assert assessment.outcome == "supported" and key in assessment.witnesses
        assert await relied(t, reference) == {ref(active)}
