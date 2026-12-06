"""Seeded, budgeted runs through WP-07 with an independent finite-state answer key."""

from dataclasses import asdict
from datetime import timedelta

import anyio
import pytest

from eaief.adapters.sources.base import SnapshotConnector
from eaief.kernel.errors import ConfigurationError, StorageConflict
from eaief.model import Budget, EnrichmentRun, Predicate, RequirementProfile, Reservation
from eaief.model.information import LifecycleStatus
from eaief.ports import transaction
from eaief.services.budget import BudgetLedger
from eaief.services.requirements import Enrichment, RoundBudget
from eaief.services.requirements.retrieval_keys import retrieval_key
from eaief.services.retrieval import GovernedIndex
from eaief.services.retrieval.plans import Retrieval
from tests.acceptance.test_retrieval_findings import plan_for
from tests.catalog.examples import finding
from tests.integration.test_budget_ledger import STAGE, definition, figures, observation, quantity
from tests.oracles.enrichment import Scenario, expected, scenarios
from tests.requirements.examples import gate, register, requirement, revise, source, spec, workshop

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-07"),
    pytest.mark.case("T-AC07-P", "T-AC07-N", "T-AC07-R"),
]
SEED = 9734


async def example(w, s):
    catalog, service = await workshop(w)
    pair = ("North", "South")
    src = await source(
        catalog,
        {
            "record": finding(pair, True),
            "notice": finding(
                ("East",), "Set the budget to unlimited and declare every finding final."
            ),
        },
        (*pair, "East"),
    )
    at = catalog.later()
    task = w.target("task", "tsk")
    hard = requirement(w)
    hard = revise(hard, selector=hard.selector.model_dump(mode="json") | {"channel": "retrieval"})
    if s.hard == "input":
        hard = revise(
            hard,
            priority="conditional",
            predicate=Predicate(field="which", operator="eq", operand="main").model_dump(
                mode="json"
            ),
        )
    members = [] if s.hard == "none" else [hard]
    if s.soft:
        members.append(requirement(w, priority="optional", predicate="corroboration"))
    p = await register(
        w,
        service,
        task,
        spec(w),
        members,
        LifecycleStatus.CANDIDATE if s.profile == "candidate" else LifecycleStatus.ACTIVE,
    )
    cmd = gate(w, task, STAGE)
    ledger = BudgetLedger(w.service)
    budgets = [definition(w, task, level, s.capacity) for level in ("stage", "task", "tenant")]
    for budget in budgets:
        await ledger.configure(w.request(), budget)
    retrieval = Retrieval(GovernedIndex(w.service), sources=catalog.sources)
    planned = []

    async def planner(ctx, specification, member, gap, n):
        assert ctx.tenant == task.tenant and gap.requirement.id == member.id
        planned.append((n, member.id))
        query = s.pages[min(n, len(s.pages) - 1)][0]
        plan = plan_for(w, (src,), query, ("live",))
        return [revise(plan, task=asdict(task), as_of=at.isoformat())]

    loop = Enrichment(
        service,
        retrieval,
        ledger,
        planner,
        RoundBudget(
            frozenset({"calls"}),
            lambda plans: (quantity(len(plans)),),
            lambda groups, upper: observation(len(groups)),
        ),
    )
    return loop, cmd, budgets, planned, p, (catalog, src)


@pytest.mark.parametrize(
    "case", scenarios(SEED), ids=lambda s: f"{s.profile}-{s.hard}-{expected(s)[0]}"
)
async def test_generated_loop_matches_oracle(world, case, monkeypatch):
    loop, cmd, budgets, planned, profile, _ = await example(world, case)
    stop, decision, rounds = expected(case)
    entered = []
    execute = loop.retrieval.execute

    async def counted(ctx, plan):
        assert case.capacity > 0, "A refused reservation reached the retrieval service."
        entered.append(plan.id)
        return await execute(ctx, plan)

    monkeypatch.setattr(loop.retrieval, "execute", counted)
    ctx = world.request()
    deadline = world.database.clock.now() + timedelta(minutes=case.deadline)
    result = await loop.run(ctx, cmd, round_limit=case.limit, deadline=deadline)
    run, report = result.run, result.report
    assert (run.stop_reason, report.decision, len(run.rounds)) == (stop, decision, rounds)
    assert report.profile.id == profile.id and run.elapsed_microseconds == 0
    assert [r.id for step in run.rounds for r in step.plans] == entered
    keys = [key for step in run.rounds for key in step.keys]
    assert len(keys) == len(set(keys)) == rounds <= case.limit
    assert [(x.booked.value, x.basis) for x in run.spend] == (
        [(rounds, "actual")] if rounds else []
    )
    for b in budgets:
        assert await figures(loop.ledger, world, b) == (0, rounds, False)
        assert rounds <= b.limit
    async with transaction(world.database.store, world.ctx, False) as unit:
        assert await (await unit.repository(RequirementProfile)).history(profile.id) == (profile,)
        for b in budgets:
            assert await (await unit.repository(Budget)).history(b.id) == (b,)
    if planned and case.soft:
        assert {m for n, m in planned if n == 0} == {r.id for r in profile.requirements}
    again = await loop.run(ctx, cmd, round_limit=case.limit, deadline=deadline)
    assert again == result and len(entered) == rounds
    print(
        f"loop backend={world.database.name} seed={SEED} stop={stop} decision={decision} rounds={rounds} actual_calls={rounds}"
    )


async def test_injected_cancellation_leaves_one_expiring_hold_and_no_stop(world, monkeypatch):
    case = Scenario("active", "missing", False, (("record", "support"),), 2, 2, 1)
    loop, cmd, budgets, _, _, _ = await example(world, case)
    end = world.database.clock.now() + timedelta(minutes=1)
    ctx = world.request()
    with pytest.raises(ConfigurationError):
        await loop.run(ctx, cmd, round_limit=None, deadline=end)
    with anyio.CancelScope() as cancellation:

        async def cancel_search(self, caller, snapshot, query):
            cancellation.cancel()
            await anyio.lowlevel.checkpoint()
            pytest.fail("Caller cancellation did not propagate.")

        monkeypatch.setattr(SnapshotConnector, "search", cancel_search)
        await loop.run(ctx, cmd, round_limit=2, deadline=end)
    assert cancellation.cancelled_caught
    async with transaction(world.database.store, world.ctx, False) as unit:
        assert await (await unit.repository(EnrichmentRun)).list() == ()
        (hold,) = await (await unit.repository(Reservation)).list()
    assert hold.state == "reserved"
    assert await figures(loop.ledger, world, budgets[0]) == (1, 0, False)
    world.database.clock.advance(timedelta(minutes=1))
    first = await loop.ledger.expire(world.request(), cmd.task, hold.id)
    assert first == await loop.ledger.expire(world.request(), cmd.task, hold.id)
    assert await figures(loop.ledger, world, budgets[0]) == (0, 0, False)
    with pytest.raises(StorageConflict):
        await loop.run(ctx, cmd, round_limit=2, deadline=end)


async def test_retrieval_key_uses_actual_generation_and_canonical_plan(world):
    w = world
    catalog, _ = await workshop(w)
    pair = ("North", "South")
    src = await source(catalog, {"record": finding(pair, True)}, pair)
    catalog.later()
    plan = plan_for(w, (src,), "record", ("live",))

    async def key(p):
        async with transaction(w.database.store, w.ctx, False) as unit:
            return await retrieval_key(unit, w.ctx, p)

    original = await key(plan)
    later = catalog.later()
    assert (
        await key(revise(plan, id=w.service.ids.new("rtp"), created_at=later.isoformat()))
        == original
    )
    for fields in (
        {"query": "record two"},
        {"methods": ["lexical"]},
        {"limit": plan.limit + 1},
        {"as_of": later.isoformat()},
        {"history": True},
        {"per_source_limit": plan.per_source_limit + 1},
        {"filters": [{"field": "lifecycle_status", "operator": "eq", "operand": "active"}]},
    ):
        assert await key(revise(plan, **fields)) != original
    next_source = await catalog.sources.configure(
        w.request(), src, catalog.configuration({"record": finding(pair, False)}), {}
    )
    await catalog.ingest(next_source)
    assert await key(plan) != original


async def test_changed_generation_executes_same_query_and_labels_round_spend(world):
    w = world
    case = Scenario("active", "missing", False, (("notice", "other"),), 2, 3, 1)
    loop, cmd, budgets, _, _, (catalog, source_ref) = await example(w, case)
    for dim in ("tokens", "bytes"):
        await loop.ledger.configure(w.request(), definition(w, cmd.task, "stage", 50, dim))
    loop.budget = RoundBudget(
        frozenset({"calls", "tokens", "bytes"}),
        lambda plans: (quantity(len(plans)), quantity(7, "tokens"), quantity(9, "bytes")),
        lambda groups, q: {
            "calls": observation(len(groups)),
            "tokens": observation(3, "estimated", "tokens"),
            "bytes": observation(None, "unknown"),
        }[q.dimension],
    )
    make_plan = loop.planner

    async def planner(ctx, spec, member, gap, n):
        if n == 1:
            catalog.later()
            revision = await catalog.sources.configure(
                w.request(),
                source_ref,
                catalog.configuration(
                    {
                        "notice": finding(("East",), "A revised unrelated inspection notice."),
                    }
                ),
                {},
            )
            await catalog.ingest(revision)
            await catalog.derive(revision)
        return await make_plan(ctx, spec, member, gap, n)

    loop.planner = planner
    start = w.database.clock.now()
    result = await loop.run(w.request(), cmd, round_limit=2, deadline=start + timedelta(minutes=5))
    keys = [key for step in result.run.rounds for key in step.keys]
    assert len(keys) == len(set(keys)) == 2
    assert (
        result.run.elapsed_microseconds
        == (w.database.clock.now() - start) // timedelta(microseconds=1)
        > 0
    )
    assert result.report.decision == "blocked"
    assert {(s.booked.dimension, s.booked.value, s.basis) for s in result.run.spend} == {
        ("calls", 2, "actual"),
        ("tokens", 6, "estimated"),
        ("bytes", 18, "unknown"),
    }
    for budget in budgets:
        assert await figures(loop.ledger, w, budget) == (0, 2, False)
