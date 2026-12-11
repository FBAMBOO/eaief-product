"""Compare stored delivery decisions with their observation, policy and material claims."""

from dataclasses import asdict, replace

import pytest

from eaief.kernel.errors import DeliveryFailed, InvalidValue
from eaief.model.context_address import context_ref
from eaief.services.requirements.store import reference
from tests.acceptance.test_verification_delivery import part, publish, raw, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.contract.test_model_observation_recovery import provider
from tests.contract.test_model_streaming import DONE, Exchange, event, peer
from tests.policy.examples import permit
from tests.requirements.examples import revise
from tests.security.test_provider_transport import Keys

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.acceptance,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("stored-delivery-conditions"),
]


async def test_interrupted_and_completed_calls_with_the_same_supportable_bytes(world):
    w = world
    t = await scene(w)
    answer = raw(part(t), part(t, citations=[]))
    async with peer() as (url, received, _, replies):
        model = provider(w, t.ctx.destinations[t.adapter].resource, url, Keys())
        model.context_inputs = t.ctx
        for completed in (False, True):
            frame = event({"content": answer}, "stop" if completed else None)
            replies.append(Exchange(parts=(frame, DONE) if completed else (frame,)))
            stream = await model.complete_context(
                w.request(), t.task, t.package.stage, t.adapter, context_ref(t.package), stream=True
            )
            chunks = []
            if completed:
                chunks = [chunk async for chunk in stream]
                assert chunks[-1].final
            else:
                with pytest.raises(DeliveryFailed):
                    async for chunk in stream:
                        chunks.append(chunk)
                assert chunks and not any(c.final for c in chunks)
            stored = await model.readback(w.request(), chunks[0].observation.id)
            assert stored.output == answer
            assert stored.call.state == ("completed" if completed else "failed")
            assert stored.call.output_complete is completed
            observation = replace(chunks[0].observation, revision=stored.revision)
            _, row, assessed, _ = await publish(t, release(t, observation))
            assert len(assessed) == 2
            assert all(a.verifiers[0].outcome == "supported" for _, a in assessed)
            assert all(
                a.outcome == ("supported" if completed else "not_verifiable") for _, a in assessed
            )
            for _, a in assessed:
                codes = {r.code for r in a.check_reasons}
                assert ("incomplete_model_output" in codes) is (not completed)
            assert row.raw_answer.encode() == answer.encode()
            assert row.disposition == ("released" if completed else "withheld")
            assert row.delivered_answer == (answer if completed else None)
        assert len(received) == 2


async def test_material_unassessable_part_blocks_an_otherwise_supported_answer(world):
    t = await scene(world)
    supported = part(t)
    for parts, outcomes, disposition in (
        ((supported,), ["supported"], "released"),
        (
            (supported, {"text": "The follow-up remains to be checked."}),
            ["supported", "not_verifiable"],
            "withheld",
        ),
    ):
        answer = raw(*parts)
        observation = await observe(world, t.ctx, t.adapter, t.package, answer)
        _, row, assessed, _ = await publish(t, release(t, observation))
        assert [a.outcome for _, a in assessed] == outcomes
        assert all(c.material for c, _ in assessed)
        assert row.raw_answer == answer and row.disposition == disposition
        assert row.delivered_answer == (answer if disposition == "released" else None)


async def test_releasable_claims_respect_disposition_obligations(world):
    t = await scene(world)
    answer = raw(part(t))
    observation = await observe(world, t.ctx, t.adapter, t.package, answer)
    for obligation in (None, "qualify", "withhold"):
        if obligation:
            await world.install(
                permit("*"),
                permit("delivery.disposition", id="disposition", obligations=[obligation]),
            )
        _, row, assessed, _ = await publish(t, release(t, observation))
        assert [a.outcome for _, a in assessed] == ["supported"]
        assert row.raw_answer == answer
        assert row.disposition == ("withheld" if obligation else "released")
        assert row.delivered_answer == (None if obligation else answer)


def unverified_part(t, predicate):
    return {
        "claim": {
            "kind": "record",
            "subjects": list(t.s.subjects),
            "predicate": predicate,
            "value": "Unconfirmed finding",
        }
    }


async def test_only_listed_optional_failures_can_accompany_a_supported_claim(world):
    t = await scene(
        world,
        predicates=("inspection", "calibration"),
        optional=("calibration",),
        without_evidence=("calibration",),
    )
    key = (reference(t.profile), t.s.task_type)
    optional = t.profile.requirements[1]
    failed = unverified_part(t, "calibration")
    mixed = raw(part(t), failed)
    observation = await observe(world, t.ctx, t.adapter, t.package, mixed)
    for listed in (False, True):
        if listed:
            t.verify.policies[key] = replace(
                t.verify.policies[key], immaterial_optional=frozenset({optional})
            )
        _, row, measured, _ = await publish(t, release(t, observation))
        (_, positive), (claim, negative) = measured
        assert positive.outcome == "supported" and negative.outcome == "unsupported"
        assert claim.requirement == optional and claim.material is (not listed)
        assert row.raw_answer == mixed and row.disposition == ("released" if listed else "withheld")
        assert row.delivered_answer == (mixed if listed else None)
    alone = raw(failed)
    only = await observe(world, t.ctx, t.adapter, t.package, alone)
    _, row, ((claim, result),), _ = await publish(t, release(t, only))
    assert not claim.material and result.outcome == "unsupported"
    assert row.raw_answer == alone and row.disposition == "withheld"
    assert row.delivered_answer is None


async def test_validation_is_bound_to_its_own_stored_observation(world):
    t = await scene(world)
    answer = raw(part(t))
    own = await observe(world, t.ctx, t.adapter, t.package, answer)
    other = await observe(world, t.ctx, t.adapter, t.package, answer)
    assert own != other
    ref, first, _, _ = await publish(t, release(t, own))
    valid = [asdict(first.validation)]
    with pytest.raises(InvalidValue, match="validations do not belong to this stored result"):
        await t.gate.release(world.request(), revise(release(t, other), validations=valid))
    assert await t.gate.reader.versions(world.request(), t.task) == (ref,)
    _, row, _, _ = await publish(t, revise(release(t, own), validations=valid))
    assert row.previous == ref and row.raw_answer == answer
    assert row.disposition == "released" and row.delivered_answer == answer
