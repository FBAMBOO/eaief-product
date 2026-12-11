"""Bind gap witnesses and publication to the inputs that were actually assessed."""

from dataclasses import asdict, replace

import pytest

from eaief.kernel.errors import SnapshotConflict
from eaief.model import Claim, ClaimAssessment, ModelObservation, ReasoningCertificate, Validation
from eaief.model.context_address import content_address, context_ref
from eaief.model.state_machines import SourceState
from eaief.ports import transaction
from eaief.ports.context_storage import context_data
from eaief.ports.delivery_storage import delivery_data
from eaief.services.verification.verifiers import StructuredRecordVerifier
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.requirements.examples import revise

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("stored-delivery-witnesses"),
]


def abstention(t, predicate, gap):
    return {
        "claim": {
            "kind": "abstention",
            "subjects": list(t.s.subjects),
            "predicate": predicate,
            "value": None,
            "gap": asdict(gap),
        }
    }


async def test_abstention_requires_the_confirmed_gap_for_its_own_requirement(world):
    t = await scene(
        world,
        predicates=("inspection", "calibration", "clearance"),
        optional=("calibration", "clearance"),
        without_evidence=("calibration", "clearance"),
    )
    by_requirement = {entry.requirement: entry for entry in t.package.open_gaps}
    first, second = (by_requirement[ref] for ref in t.profile.requirements[1:])
    assert first.subjects == second.subjects == t.s.subjects
    assert first.gap != second.gap and first.requirement != second.requirement
    answer = raw(abstention(t, "calibration", first.gap))
    obs = await observe(world, t.ctx, t.adapter, t.package, answer)
    _, released, ((_, result),), _ = await publish(t, release(t, obs))
    assert result.outcome == "supported" and result.gap_witness == first.gap
    assert released.raw_answer == answer and released.disposition == "released"
    assert released.delivered_answer == answer

    other = raw(abstention(t, "calibration", second.gap))
    obs = await observe(world, t.ctx, t.adapter, t.package, other)
    _, held, ((claim, result),), _ = await publish(t, release(t, obs))
    assert claim.requirement == first.requirement and claim.cited_gap == second.gap
    assert result.outcome == "unsupported" and result.gap_witness is None
    assert "no_matching_package_gap" in {r.code for r in result.check_reasons}
    assert (
        held.raw_answer == other
        and held.disposition == "withheld"
        and held.delivered_answer is None
    )

    # Publish a historical package revision whose stated reason disagrees with its stored gap.
    entries = [e.model_dump(mode="json") for e in t.package.open_gaps]
    assert first.reason != "expired"
    for entry in entries:
        if entry["gap"] == asdict(first.gap):
            entry["reason"] = "expired"
    stale = revise(
        t.package,
        revision=t.package.revision + 1,
        predecessor=asdict(context_ref(t.package)),
        open_gaps=entries,
    )
    stale = revise(stale, content_digest=content_address(stale))
    async with transaction(world.database.store, world.ctx) as unit:
        await (await context_data(unit)).append(stale)
        confirmations = {
            entry.gap: await t.ctx.requirements.confirms_gap(unit, t.task, entry)
            for entry in stale.open_gaps
        }
    assert confirmations == {first.gap: False, second.gap: True}
    obs = await observe(world, t.ctx, t.adapter, stale, answer)
    _, held, ((claim, result),), _ = await publish(t, release(t, obs))
    assert claim.requirement == first.requirement and claim.cited_gap == first.gap
    assert result.outcome == "unsupported" and result.gap_witness is None
    assert "no_matching_package_gap" in {r.code for r in result.check_reasons}
    assert (
        held.raw_answer == answer
        and held.disposition == "withheld"
        and held.delivered_answer is None
    )


async def test_positive_verifier_vote_needs_an_eligible_witness_or_gap(world):
    t = await scene(
        world,
        predicates=("inspection", "calibration"),
        optional=("calibration",),
        without_evidence=("calibration",),
    )
    # This registration also assesses absent evidence. A verifier may agree with a
    # declared gap, but only the requirements service can confirm the cited revision.
    (installed,) = t.verify.verifiers
    t.verify.verifiers = (replace(installed, needs_format=False),)
    (real_gap,) = t.package.open_gaps
    unavailable = replace(real_gap.gap, revision=real_gap.gap.revision + 1)
    good = part(t)
    for parts, disposition in (
        ((good,), "released"),
        ((good, abstention(t, "calibration", unavailable)), "withheld"),
    ):
        answer = raw(*parts)
        obs = await observe(world, t.ctx, t.adapter, t.package, answer)
        _, row, measured, _ = await publish(t, release(t, obs))
        assert measured[0][1].outcome == "supported" and measured[0][1].witnesses
        assert all(a.verifiers[0].outcome == "supported" for _, a in measured)
        if disposition == "withheld":
            _, result = measured[1]
            assert (
                result.outcome == "unsupported"
                and result.witnesses == ()
                and result.gap_witness is None
            )
            assert "unwitnessed_verifier_positive" in {r.code for r in result.check_reasons}
        assert row.raw_answer == answer and row.disposition == disposition
        assert row.delivered_answer == (answer if disposition == "released" else None)


async def test_publication_rechecks_stored_evidence_after_the_verifier_returns(world, monkeypatch):
    t = await scene(world)
    answer = raw(part(t))
    obs = await observe(world, t.ctx, t.adapter, t.package, answer)
    first, row, _, _ = await publish(t, release(t, obs))
    assert (
        row.raw_answer == answer
        and row.disposition == "released"
        and row.delivered_answer == answer
    )

    async def stored_results():
        async with transaction(world.database.store, world.ctx, False) as unit:
            assert (await (await unit.repository(ModelObservation)).get(obs)).output == answer
            data = await delivery_data(unit)
            counts = [
                await (await unit.repository(typ)).count()
                for typ in (Claim, ClaimAssessment, Validation, ReasoningCertificate)
            ]
            return (await data.dependents(obs, "observation"), counts)

    before = await stored_results()
    assert before[0] == (first,)
    assess = StructuredRecordVerifier.assess
    votes = []

    async def revoke_after_assessment(plugin, ctx, claim, evidence):
        result = await assess(plugin, ctx, claim, evidence)
        await t.catalogue.sources.transition(
            world.request(), t.sources["inspection"], SourceState.REVOKED
        )
        votes.append(result.outcome)
        return result

    monkeypatch.setattr(StructuredRecordVerifier, "assess", revoke_after_assessment)
    with pytest.raises(
        SnapshotConflict, match="stored verification inputs changed before delivery"
    ):
        await t.gate.release(world.request(), release(t, obs))
    assert votes == ["supported"]
    assert await stored_results() == before
    assert await t.gate.reader.versions(world.request(), t.task) == (first,)
