"""A valid extraction plugin cannot turn empty or whitespace-only raw bytes into a result."""

import pytest

from eaief.model import BlankOutputDelivery, StrategyVersion
from eaief.services.verification import InstalledVerifier
from tests.acceptance.test_verification_delivery import LiteralConclusion, publish, release, scene
from tests.acceptance.test_verification_witnesses import observe
from tests.requirements.examples import revise

pytestmark = [
    pytest.mark.acceptance,
    pytest.mark.anyio,
    pytest.mark.ac("AC-19"),
    pytest.mark.case("blank-output-layers"),
]


class SuggestRecord(LiteralConclusion):
    def __init__(self, w):
        super().__init__(w)
        self.inputs = []

    async def extract(self, ctx, answer, package):
        self.inputs.append(answer)
        (claim,) = await super().extract(ctx, package.items[0].text, package)
        return (revise(claim, span={"start": 0, "end": len(answer.encode())}),)


@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "spaces"])
async def test_blank_cannot_be_proposed_as_a_supported_record(world, blank):
    t = await scene(world)
    extractor = SuggestRecord(world)
    t.verify.verifiers += (
        InstalledVerifier(
            StrategyVersion(name="Synthetic scalar reader", version="1"),
            extractor,
            frozenset(),
            False,
            1,
        ),
    )
    for text in ("X", blank):
        observation = await observe(world, t.ctx, t.adapter, t.package, text)
        _, row, ((claim, result),), _ = await publish(t, release(t, observation))
        assert row.raw_answer == text
        if text == "X":
            assert row.disposition == "released" and row.delivered_answer == text
            assert result.outcome == "supported" and extractor.inputs == [text]
        else:
            assert isinstance(row, BlankOutputDelivery) and row.disposition == "withheld"
            assert (
                row.delivered_answer is None
                and claim.material
                and result.outcome == "not_verifiable"
            )
            assert "blank_model_output" in {reason.code for reason in result.check_reasons}
            assert extractor.inputs == ["X"]
