"""Application proposal calls accept task-bound stored inputs only."""

import json
from dataclasses import replace

import pytest

from eaief.kernel.errors import EAIEFError
from eaief.model import ModelInputRecord, ModelObservation, OriginalPrompt
from eaief.ports import transaction
from eaief.services.requirements.proposals import ProfileDraft, SpecificationDraft
from eaief.services.requirements.store import reference
from tests.integration.test_requirement_proposals import scripted
from tests.requirements.examples import meta, workshop

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08"), pytest.mark.anyio]


@pytest.mark.case("stored-direct-prompt-and-rejected-source-inputs")
async def test_proposal_redeems_the_stored_task_input(world):
    w = world
    catalog, _ = await workshop(w)
    task = w.target("task", "tsk")
    original = OriginalPrompt(**meta(w, "prm"), text="Describe the two workshop stations.")
    reply = dict(
        task_type="comparison",
        objective="Describe the stations.",
        subjects=["North", "South"],
        constraints=[],
        criteria=["Use both identifiers."],
        fields={},
        ambiguities=[],
    )
    gates, cover = await scripted(
        w, catalog.catalogue, task, original.text, SpecificationDraft, json.dumps(reply)
    )
    proposal = gates.specifications.model
    for source in ("Text supplied by a tool", w.target("evidence", "evd"), reference(original)):
        with pytest.raises(EAIEFError):
            await proposal.propose(w.service, w.request(), cover, source, SpecificationDraft)
    async with transaction(w.database.store, w.ctx, False) as unit:
        assert not await (await unit.repository(ModelObservation)).list()
    result = await gates.specifications.from_prompt(w.request(), task, original, cover)
    assert result.objective == reply["objective"]
    # The same prompt address is insufficient for a different task. Extracted model fields
    # cannot be rebound to the direct specification form.
    for budget, source, kind in (
        (replace(cover, task=w.target("task", "tsk")), reference(original), SpecificationDraft),
        (cover, reference(result), ProfileDraft),
    ):
        with pytest.raises(EAIEFError):
            await proposal.propose(w.service, w.request(), budget, source, kind)
    async with transaction(w.database.store, w.ctx, False) as unit:
        saved = await (await unit.repository(OriginalPrompt)).get(reference(original))
        (record,) = await (await unit.repository(ModelInputRecord)).list()
    assert (
        saved == original
        and record.direct.operation == "completion"
        and original.text in record.observed_input
    )
