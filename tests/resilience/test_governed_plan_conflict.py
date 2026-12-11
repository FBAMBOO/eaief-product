"""Two services with separate transactions compete for one predecessor or action key."""

import asyncio
from dataclasses import asdict

import pytest

from eaief.kernel.errors import StorageConflict
from eaief.model import ActionIntent, Plan
from eaief.ports import transaction
from tests.governed_actions import setup, validated
from tests.storage.examples import changed, together

pytestmark = [pytest.mark.anyio, pytest.mark.resilience]


@pytest.mark.ac("WP12-A2")
@pytest.mark.case("two-successors-one-head")
async def test_one_of_two_conflicting_plan_proposals_is_committed(world):
    w = world
    c = await setup(w)
    prior = await c.planning.propose(w.request(), c.proposed())
    outcomes = []

    async def caller(i):
        steps = c.plan.model_dump(mode="json")["steps"]
        steps[0]["criteria"] = [f"Reading {i}"]
        row = changed(c.plan, revision=2, previous=asdict(prior), steps=steps)
        try:
            outcomes.append(await c.planning.propose(w.request(), c.proposed(row)))
        except StorageConflict as error:
            outcomes.append(error)

    await together(2, caller)
    assert sum(isinstance(r, StorageConflict) for r in outcomes) == 1
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        history = await (await unit.repository(Plan)).history(c.plan.id)
        assert len(history) == 2 and history[-1].previous == prior
        assert c.ref("plan", history[-1]) in outcomes
        assert await (await unit.audit()).verify() > 0


@pytest.mark.ac("WP12-A3")
@pytest.mark.case("concurrent-action-key")
async def test_concurrent_equal_action_keys_return_one_durable_intent(world):
    w = world
    c = await validated(w)
    first = c.intent()

    async def caller(i):
        intent = changed(first, id=c.ex.ids.new("act"))
        return await c.admission.admit(w.request(), c.execution(intent))

    returned = await asyncio.gather(caller(0), caller(1))
    assert returned[0] == returned[1]
    async with transaction(w.database.store, w.ctx, write=False) as unit:
        assert await (await unit.repository(ActionIntent)).count() == 1
