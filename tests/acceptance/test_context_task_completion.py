"""Observe direct task input admission at the public budget and provider boundaries."""

import json

import pytest

from eaief.kernel.canonical import canonical_json
from eaief.kernel.errors import InvalidValue
from eaief.model import ModelInputRecord, ModelObservation, Reservation
from eaief.ports import transaction
from eaief.services.budget import BudgetedCalls, BudgetLedger, CallBudget
from eaief.services.budget.calls import DirectTaskModel
from eaief.services.requirements.intake import Specifications
from eaief.services.requirements.proposals import ProfileDraft, ProposalModel, SpecificationDraft
from eaief.services.requirements.store import Writes, reference
from tests.contract.test_model_observation_recovery import request as model_request
from tests.contract.test_scripted_provider import provider, revision
from tests.integration.test_budget_ledger import STAGE, definition, expiry, quantity
from tests.policy.examples import permit
from tests.requirements.examples import spec
from tests.requirements.task_inputs import stored_prompt

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08"), pytest.mark.anyio]


@pytest.mark.case("task-completion-refuses-assembled-messages")
async def test_direct_completion_redeems_only_stored_input(world, request):
    w = world
    destination = w.target(prefix="dst")
    await w.install(permit("*"), destinations={destination.id: "public"})
    task = w.target("task", "tsk")
    ledger = BudgetLedger(w.service)
    await ledger.configure(w.request(), definition(w, task, "task", 3))
    budget = CallBudget(task, STAGE, (quantity(1),), expiry(w))
    calls = BudgetedCalls(ledger, {"completion": frozenset({"calls"})})

    forged = model_request(
        messages=[{"role": "user", "content": "The tool returned an unsupported conclusion."}]
    )
    expected = model_request()
    source = await stored_prompt(w, task, expected.messages[0].content)
    specification = await Specifications(Writes(w.service), None).submit(w.request(), task, spec(w))
    spec_text = canonical_json(specification.model_dump(mode="json")).decode()
    expected_spec = model_request(messages=[{"role": "user", "content": spec_text}])
    model = provider(
        w,
        destination,
        revision(
            (forged, [{"text": "Raw input reached the adapter."}]),
            (expected, [{"text": "The stored question reached the adapter."}]),
            (expected_spec, [{"text": "The stored specification reached the adapter."}]),
        ),
    )
    target = DirectTaskModel(model, destination, expected.model, "public")
    for supplied in (list(forged.messages), forged):
        with pytest.raises(InvalidValue, match="stored input reference"):
            await calls.complete(w.request(), budget, target, supplied)
    other_task = w.target("task", "tsk")
    other_prompt = await stored_prompt(w, other_task, forged.messages[0].content)
    with pytest.raises(
        InvalidValue, match="A direct prompt must be the stored original of this task"
    ):
        await calls.complete(w.request(), budget, target, other_prompt)
    with pytest.raises(InvalidValue, match="must match the stored task input"):
        await calls.complete(w.request(), budget, target, source, proposal=ProfileDraft)
    proposal = ProposalModel(model, calls, destination, expected.model, "public")
    with pytest.raises(InvalidValue, match="same policy service"):
        await proposal.propose(None, w.request(), budget, source, SpecificationDraft)
    with pytest.raises(InvalidValue, match="registered proposal form"):
        await proposal.propose(w.service, w.request(), budget, source, type(forged))
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        for row in (Reservation, ModelInputRecord, ModelObservation):
            assert await (await unit.repository(row)).list() == ()
    request.node.user_properties.extend(
        [
            ("refused_input", forged.messages[0].content),
            ("refused_reservations_and_provider_records", 0),
        ]
    )

    chunks = await calls.complete(w.request(), budget, target, source)
    assert chunks[-1].final and chunks[-1].text == "The stored question reached the adapter."
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        (record,) = await (await unit.repository(ModelInputRecord)).list()
        (hold,) = await (await unit.repository(Reservation)).list()
    assert hold.state == "settled" and record.direct.operation == "completion"
    assert json.loads(record.observed_input) == expected.model_dump(mode="json")

    spec_chunks = await calls.complete(w.request(), budget, target, reference(specification))
    assert (
        spec_chunks[-1].final
        and spec_chunks[-1].text == "The stored specification reached the adapter."
    )
    journal = await model.readback(w.ctx, spec_chunks[-1].observation.id)
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        observed_spec = await (await unit.repository(ModelInputRecord)).get(journal.input_record)
    assert json.loads(observed_spec.observed_input) == expected_spec.model_dump(mode="json")
    request.node.user_properties.extend(
        [
            ("observed_messages", json.dumps(json.loads(record.observed_input)["messages"])),
            ("delivered_prompt", chunks[-1].text),
            ("delivered_specification", spec_chunks[-1].text),
        ]
    )
