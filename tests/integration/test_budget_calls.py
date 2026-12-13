"""A refused pre-call bound never reaches a port. Directly inspect its committed grant at entry."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from eaief.kernel.errors import BudgetRefused, StorageConflict
from eaief.model import ModelChunk, Reservation
from eaief.ports import transaction
from eaief.services.budget import BudgetLedger
from eaief.services.budget.calls import BudgetedCalls, CallBudget, DirectTaskModel
from tests.integration.test_budget_ledger import (
    STAGE,
    definition,
    expiry,
    figures,
    observation,
    quantity,
)
from tests.policy.examples import permit
from tests.requirements.task_inputs import stored_prompt

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-07"),
    pytest.mark.case("T-AC07-P"),
]


@pytest.mark.parametrize("method", ["complete", "embed", "retrieve"])
async def test_refused_call_never_enters_adapter_and_admitted_call_sees_committed_grant(
    world, method
):
    task = world.target("task", "tsk")
    if method == "complete":
        destination = world.target(prefix="dst")
        await world.install(
            permit("budget.*"),
            permit("requirement.specify", id="read-prompt"),
            permit("egress.model", id="send-prompt"),
            destinations={destination.id: "public"},
        )
        source = await stored_prompt(world, task, "The record is current.")
    else:
        await world.install(permit("budget.*"))
    ledger = BudgetLedger(world.service)
    dimensions = {kind: frozenset({"calls"}) for kind in ("completion", "embedding", "retrieval")}
    calls = BudgetedCalls(ledger, dimensions)
    budget = definition(world, task, "task", 2)
    await ledger.configure(world.request(), budget)
    await ledger.configure(world.request(), definition(world, task, "task", 4, "bytes"))
    coverage = CallBudget(task, STAGE, (quantity(3),), expiry(world))
    raw = []
    expected = False

    class Port:
        async def entered(self, ctx):
            raw.append(method)
            assert expected, "A refused call reached the adapter."
            async with transaction(world.database.store, ctx, write=False) as other:
                (hold,) = await (await other.repository(Reservation)).list()
                assert hold.state == "reserved" and hold.amount == 2

        async def complete(self, ctx, request):
            await self.entered(ctx)
            return ModelChunk(
                request_id=ctx.request_id, sequence=0, text="The record is current.", final=True
            )

        async def embed(self, ctx, texts):
            await self.entered(ctx)
            return ((1.0,),)

        async def execute(self, ctx, plan):
            await self.entered(ctx)
            return ()

    port = Port()
    plan = SimpleNamespace(task=task, tenant=world.ctx.tenant)

    def measurement(result, q):
        return observation(1)

    def invoke(ctx, cover):
        if method == "complete":
            model = DirectTaskModel(port, destination, "workshop/configured-name", "public")
            return calls.complete(ctx, cover, model, source, measurement)
        if method == "embed":
            return calls.embed(ctx, cover, port, ("The record is current.",), measurement)
        return calls.retrieve(ctx, cover, port, plan, measurement)

    with pytest.raises(BudgetRefused):
        await invoke(world.request(), coverage)
    assert raw == []
    # A call cannot omit the dimension independently declared by the deployment.
    with pytest.raises(BudgetRefused, match=r"unbounded.*calls"):
        await invoke(world.request(), replace(coverage, bounds=(quantity(1, "bytes"),)))
    assert raw == []
    expected = True
    coverage = replace(coverage, bounds=(quantity(2),))
    ctx = world.request()
    delivered = await invoke(ctx, coverage)
    assert delivered is not None and raw == [method]
    assert await figures(ledger, world, budget) == (0, 1, False)
    with pytest.raises(StorageConflict):
        await invoke(ctx, coverage)
    assert raw == [method]


async def test_scripted_stream_settles_wp08_observed_and_unknown_usage(world):
    from eaief.ports import transaction
    from tests.contract.test_model_observation_recovery import request
    from tests.contract.test_scripted_provider import provider, revision
    from tests.providers.invocations import assert_invoked

    destination = world.target(prefix="dst")
    await world.install(permit("*"), destinations={destination.id: "public"})
    ledger = BudgetLedger(world.service)
    task = world.target("task", "tsk")
    token_budget = definition(world, task, "task", 10, "tokens")
    cost_budget = definition(world, task, "tenant", "0.50", "cost", "EUR")
    for item in (token_budget, cost_budget):
        await ledger.configure(world.request(), item)
    req = request(stream=True)
    source = await stored_prompt(world, task, req.messages[0].content)
    model = provider(
        world,
        destination,
        revision(
            (
                req,
                [
                    {"text": "Two "},
                    {
                        "text": "records.",
                        "prompt_tokens": {"basis": "estimated", "count": 3, "estimator": "counter"},
                        "completion_tokens": {"basis": "actual", "count": 2},
                    },
                ],
            )
        ),
    )
    cover = CallBudget(
        task, STAGE, (quantity(8, "tokens"), quantity("0.25", "cost", "EUR")), expiry(world)
    )
    chunks = await BudgetedCalls(ledger, {"completion": frozenset({"tokens", "cost"})}).complete(
        world.request(),
        cover,
        DirectTaskModel(model, destination, req.model, "public"),
        source,
        stream=True,
    )
    assert chunks[-1].final
    assert await figures(ledger, world, token_budget) == (0, 5, False)
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        holds = {r.dimension: r for r in await (await unit.repository(Reservation)).list()}
    await assert_invoked(world, chunks[-1].observation.id, holds.values())
    assert (holds["tokens"].basis, holds["tokens"].observed) == ("estimated", 5)
    assert (holds["cost"].basis, holds["cost"].observed, holds["cost"].exact_amount) == (
        "unknown",
        None,
        "0.25",
    )


async def test_actual_retrieval_and_embedding_ports_after_admission(world):
    from eaief.adapters.index.embedding import DeterministicEmbedder
    from eaief.model import RetrievalPlan
    from eaief.services.budget.accounting import ref
    from eaief.services.retrieval import GovernedIndex
    from eaief.services.retrieval.plans import Retrieval

    await world.install(permit("*"))
    ledger = BudgetLedger(world.service)
    calls = BudgetedCalls(
        ledger, {"embedding": frozenset({"calls"}), "retrieval": frozenset({"calls"})}
    )
    task = world.target("task", "tsk")
    budget = definition(world, task, "task", 2)
    await ledger.configure(world.request(), budget)
    cover = CallBudget(task, STAGE, (quantity(1),), expiry(world))
    plan = RetrievalPlan(
        id=world.service.ids.new("rtp"),
        revision=1,
        tenant=world.ctx.tenant,
        created_by=world.ctx.principal,
        created_at=world.database.clock.now(),
        task=task,
        sources=(world.target("source", "src"),),
        methods=("lexical",),
        query="library records",
        filters=(),
        budget=ref(budget),
        stop_conditions=("limit",),
        as_of=world.database.clock.now(),
        deadline_seconds=2,
    )

    def count(result, upper):
        return observation(1)

    rows = await calls.retrieve(
        world.request(), cover, Retrieval(GovernedIndex(world.service)), plan, count
    )
    assert rows and all(r.outcome == "empty" for r in rows)
    vectors = await calls.embed(
        world.request(),
        cover,
        DeterministicEmbedder("Reference library", 8),
        ("library records",),
        count,
    )
    assert len(vectors) == 1
    assert await figures(ledger, world, budget) == (0, 2, False)
