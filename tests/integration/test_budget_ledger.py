"""Independent controls on the public admission, settlement and expiry operations."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest
from hypothesis import given, seed, settings
from hypothesis import strategies as st

from eaief.kernel.errors import (
    BudgetRefused,
    InvalidValue,
    MissingRecord,
    PolicyDenied,
    StorageConflict,
)
from eaief.model import Budget, BudgetObservation, BudgetQuantity, Reservation
from eaief.ports import transaction
from eaief.services.budget import BudgetLedger
from eaief.services.budget.accounting import ref, total
from tests.oracles.budget import Wallet
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-07"),
    pytest.mark.case("T-AC07-R"),
]
STAGE = "Read documents"


def quantity(value, dimension="calls", unit=None):
    return BudgetQuantity(dimension=dimension, unit=unit or dimension, value=value)


def observation(value, basis="actual", dimension="calls", unit=None):
    return BudgetObservation(
        basis=basis, quantity=None if value is None else quantity(value, dimension, unit)
    )


def expiry(world, seconds=5):
    return world.database.clock.now() + timedelta(seconds=seconds)


def definition(world, task, level, maximum, dimension="calls", unit=None, unlimited=False):
    return Budget(
        id=world.service.ids.new("bdg"),
        tenant=world.ctx.tenant,
        revision=1,
        created_by=world.ctx.principal,
        created_at=world.database.clock.now(),
        owner=world.tenant if level == "tenant" else task,
        level=level,
        stage=STAGE if level == "stage" else None,
        dimension=dimension,
        unit=unit or dimension,
        limit=int(Decimal(maximum)),
        exact_limit=maximum if dimension == "cost" else None,
        unlimited=unlimited,
    )


@pytest.fixture
async def ledger(world):
    await world.install(permit("budget.*"))
    return BudgetLedger(world.service)


async def figures(ledger, world, budget):
    account = await ledger.balance(world.request(), ref(budget))
    return account.held, account.spent, account.overrun


@seed(97021)
@settings(max_examples=160, deadline=None, database=None)
@given(
    st.lists(
        st.decimals(
            min_value="-999999.999999999999999999999999999999",
            max_value="999999.999999999999999999999999999999",
            places=30,
        ),
        min_size=1,
        max_size=8,
    )
)
def test_exact_arithmetic_with_hostile_decimal_context(amounts):
    with localcontext() as ctx:
        ctx.prec = 3
        assert Fraction(total(*amounts)) == sum(map(Fraction, amounts))


@pytest.mark.parametrize("level", ["stage", "task", "tenant"])
@pytest.mark.case("T-AC07-N")
async def test_all_levels_and_dimensions_or_none(world, ledger, level):
    task = world.target("task", "tsk")
    budgets = [
        definition(world, task, name, 2 if name == level else 9)
        for name in ("tenant", "task", "stage")
    ]
    for budget in budgets:
        await ledger.configure(world.request(), budget)
    end = expiry(world)
    with pytest.raises(BudgetRefused) as refused:
        await ledger.reserve(world.request(), task, STAGE, (quantity(3),), end)
    assert (refused.value.level, refused.value.dimension) == (level, "calls")
    assert all(str(n) not in str(refused.value) for n in (2, 3, 9))
    with pytest.raises(BudgetRefused, match="unconfigured"):
        await ledger.reserve(world.request(), task, STAGE, (quantity(1), quantity(1, "bytes")), end)
    assert [await figures(ledger, world, b) for b in budgets] == [(0, 0, False)] * 3
    request = world.request()
    (receipt,) = await ledger.reserve(request, task, STAGE, (quantity(2),), end)
    assert set(receipt.budgets) == {ref(b) for b in budgets}
    assert await ledger.reserve(request, task, STAGE, (quantity(2),), end) == (receipt,)
    assert [await figures(ledger, world, b) for b in budgets] == [(2, 0, False)] * 3
    with pytest.raises(StorageConflict):
        await ledger.reserve(request, task, STAGE, (quantity(1),), end)


@pytest.mark.parametrize(
    ("value", "basis"), [(1, "actual"), (2, "estimated"), (None, "unknown"), (5, "actual")]
)
async def test_observed_spend_replay_and_overrun(world, ledger, value, basis):
    task = world.target("task", "tsk")
    budget = definition(world, task, "task", 9)
    await ledger.configure(world.request(), budget)
    (hold,) = await ledger.reserve(world.request(), task, STAGE, (quantity(3),), expiry(world))
    request = world.request()
    usage = observation(value, basis)
    receipt = await ledger.settle(request, task, hold.id, usage)
    assert (receipt.observed, receipt.basis, receipt.overrun) == (value, basis, value == 5)
    assert await ledger.settle(request, task, hold.id, usage) == receipt
    assert await ledger.settle(world.request(), task, hold.id, usage) == receipt
    for ctx in (request, world.request()):
        with pytest.raises(StorageConflict):
            await ledger.settle(ctx, task, hold.id, observation(0))
    assert await figures(ledger, world, budget) == (0, 3 if value is None else value, value == 5)
    if receipt.overrun:
        with pytest.raises(BudgetRefused):
            await ledger.reserve(world.request(), task, STAGE, (quantity(1),), expiry(world))
    else:
        assert await ledger.reserve(world.request(), task, STAGE, (quantity(1),), expiry(world))


async def test_expiry_reallocation_and_late_receipt(world, ledger):
    task = world.target("task", "tsk")
    budget = definition(world, task, "tenant", 3)
    await ledger.configure(world.request(), budget)
    (hold,) = await ledger.reserve(world.request(), task, STAGE, (quantity(3),), expiry(world))
    assert await ledger.expire(world.request(), task, hold.id) == hold
    world.database.clock.advance(timedelta(seconds=5))
    (replacement,) = await ledger.reserve(
        world.request(), task, STAGE, (quantity(3),), expiry(world)
    )
    expired = await ledger.expire(world.request(), task, hold.id)
    assert expired.state == "expired" and expired.revision == 2
    assert await ledger.expire(world.request(), task, hold.id) == expired
    receipt = await ledger.settle(world.request(), task, hold.id, observation(2))
    assert (receipt.late, receipt.overrun, receipt.revision, receipt.observed) == (True, True, 3, 2)
    assert await figures(ledger, world, budget) == (3, 2, True)
    await ledger.settle(world.request(), task, replacement.id, observation(1))
    assert await figures(ledger, world, budget) == (0, 3, True)


async def test_exact_currency_and_explicit_unlimited(world, ledger):
    task = world.target("task", "tsk")
    cap = "0.000000000000000000000000000012"
    budget = definition(world, task, "task", cap, "cost", "EUR")
    await ledger.configure(world.request(), budget)
    for invalid in (0.5, True, -1):
        with pytest.raises(InvalidValue):
            quantity(invalid, "tokens")
    with pytest.raises(InvalidValue, match="positive pre-call"):
        await ledger.reserve(world.request(), task, STAGE, (quantity(0),), expiry(world))
    with pytest.raises(InvalidValue):
        quantity(0.01, "cost", "EUR")
    with pytest.raises(BudgetRefused):
        await ledger.reserve(
            world.request(), task, STAGE, (quantity(cap, "cost", "USD"),), expiry(world)
        )
    (hold,) = await ledger.reserve(
        world.request(), task, STAGE, (quantity(cap, "cost", "EUR"),), expiry(world)
    )
    with pytest.raises(InvalidValue):
        await ledger.settle(
            world.request(), task, hold.id, observation(cap, "actual", "cost", "USD")
        )
    assert await figures(ledger, world, budget) == (Decimal(cap), 0, False)
    smaller = cap[:-2] + "09"
    settled = await ledger.settle(
        world.request(), task, hold.id, observation(smaller, "estimated", "cost", "EUR")
    )
    assert settled.observed == smaller and await figures(ledger, world, budget) == (
        0,
        Decimal(smaller),
        False,
    )
    # Prior v3 budgets represented whole currency units with only the integer limit.
    other = world.target("task", "tsk")
    old = definition(world, other, "task", "2", "cost", "EUR")
    old_wire = old.model_dump(mode="json", exclude={"exact_limit", "digest"})
    from eaief.kernel.canonical import canonical_json

    legacy_cost = Budget.model_validate_json(canonical_json(old_wire))
    await ledger.configure(world.request(), legacy_cost)
    await ledger.reserve(
        world.request(), other, STAGE, (quantity("2", "cost", "EUR"),), expiry(world)
    )
    with pytest.raises(BudgetRefused):
        await ledger.reserve(
            world.request(), other, STAGE, (quantity("0.01", "cost", "EUR"),), expiry(world)
        )
    free = definition(world, task, "tenant", 0, "bytes", unlimited=True)
    await ledger.configure(world.request(), free)
    await ledger.reserve(world.request(), task, STAGE, (quantity(1000, "bytes"),), expiry(world))
    assert await figures(ledger, world, free) == (1000, 0, False)


async def test_authority_ownership_and_caller_transaction(world, ledger):
    task = world.target("task", "tsk")
    denied = replace(world.request(), principal=world.target("other_registered", "pri").id)
    item = definition(world, task, "task", 4)
    with pytest.raises(PolicyDenied):
        await ledger.configure(denied, item)
    await ledger.configure(world.request(), item)
    (hold,) = await ledger.reserve(world.request(), task, STAGE, (quantity(2),), expiry(world))
    with pytest.raises(MissingRecord):
        await ledger.expire(world.request(), world.target("task", "tsk"), hold.id)
    from eaief.ports.budget_storage import budget_data
    from eaief.services.budget.accounting import BudgetWriter

    class RollBack(Exception):
        pass

    with pytest.raises(RollBack):
        async with transaction(world.database.store, world.ctx) as unit:
            await (await unit.security()).put("control", "outer", item_as_json(item))
            writer = BudgetWriter(unit, await budget_data(unit), world.service, world.ctx)
            await writer.reserve(task, STAGE, (quantity(1),), expiry(world))
            raise RollBack
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        assert await (await unit.security()).get("control", "outer") is None
        assert await (await unit.repository(Reservation)).count() == 1
    assert await figures(ledger, world, item) == (2, 0, False)


def item_as_json(item):
    from eaief.model import JsonObject

    return JsonObject({"budget": item.id})


def schedules(seed_value):
    results = []

    @seed(seed_value)
    @settings(max_examples=5, deadline=None, database=None)
    @given(
        st.lists(
            st.tuples(
                st.sampled_from(("reserve", "settle", "expire", "advance")),
                st.integers(0, 8),
                st.integers(0, 5),
            ),
            min_size=5,
            max_size=10,
        )
    )
    def draw(commands):
        results.append(commands)

    draw()
    return results


@pytest.mark.parametrize(
    "schedule_seed", [97029, 97030, pytest.param(97031, marks=pytest.mark.proof)]
)
async def test_generated_interleavings_against_history_sum(world, ledger, schedule_seed):
    samples = schedules(schedule_seed)
    steps = 0
    for commands in samples:
        oracle = Wallet(8)
        handles = []
        task = world.target("task", "tsk")
        budget = definition(world, task, "task", 8)
        await ledger.configure(world.request(), budget)
        now = 0
        for action, value, choice in [("reserve", 3, 2), *commands]:
            steps += 1
            if action == "advance":
                world.database.clock.advance(timedelta(seconds=value))
                now += value
            elif action == "reserve":
                value = max(1, value)
                grant = oracle.reserve(value, now, choice + 1)
                if grant:
                    (item,) = await ledger.reserve(
                        world.request(), task, STAGE, (quantity(value),), expiry(world, choice + 1)
                    )
                    handles.append(item.id)
                else:
                    with pytest.raises(BudgetRefused):
                        await ledger.reserve(
                            world.request(),
                            task,
                            STAGE,
                            (quantity(value),),
                            expiry(world, choice + 1),
                        )
            else:
                index = choice % len(handles)
                if action == "expire":
                    oracle.expire(index, now)
                    result = await ledger.expire(world.request(), task, handles[index])
                    assert result.state == oracle.entries[index].state
                else:
                    basis = ("actual", "estimated", "unknown")[choice % 3]
                    observed = None if basis == "unknown" else value
                    accepted = oracle.settle(index, now, observed, basis)
                    call = ledger.settle(
                        world.request(), task, handles[index], observation(observed, basis)
                    )
                    if accepted:
                        receipt = await call
                        entry = oracle.entries[index]
                        assert (receipt.basis, receipt.late) == (entry.basis, entry.late)
                    else:
                        with pytest.raises(StorageConflict):
                            await call
            assert await figures(ledger, world, budget) == oracle.balance()
    print(
        f"property backend={world.database.name} seed={schedule_seed} histories={len(samples)} steps={steps}"
    )


async def test_budget_event_reports_exceeded_bound_and_late_spend(world, ledger):
    from sqlalchemy import select

    from eaief.adapters.storage.schema import outbox
    from eaief.model import Event

    task = world.target("task", "tsk")
    b = definition(world, task, "stage", 2)
    await ledger.configure(world.request(), b)
    (hold,) = await ledger.reserve(world.request(), task, STAGE, (quantity(2),), expiry(world))
    world.database.clock.advance(timedelta(seconds=5))
    updated_task = replace(task, revision=task.revision + 1)
    receipt = await ledger.settle(world.request(), updated_task, hold.id, observation(3))
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        rows = await unit.scope.db.scalars(
            select(outbox.c.wire)
            .where(outbox.c.tenant == world.ctx.tenant, outbox.c.subject == b.id)
            .order_by(outbox.c.sequence)
        )
        events = [Event.model_validate_json(raw) for raw in rows]
        stored = await (await unit.repository(Reservation)).get(ref(receipt))
        await (await unit.audit()).verify()
    assert [e.data.reason for e in events] == ["configured", "reserved", "expired", "late overrun"]
    assert events[-1].data.evidence == (ref(receipt),)
    assert (stored.amount, stored.observed, stored.basis, stored.late, stored.overrun) == (
        2,
        3,
        "actual",
        True,
        True,
    )
    assert await figures(ledger, world, b) == (0, 3, True)
