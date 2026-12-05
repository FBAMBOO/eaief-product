"""Admission uses the current limit while each grant keeps its historical revision."""

from dataclasses import replace

import pytest

from eaief.kernel.errors import BudgetRefused, InvalidValue, PolicyDenied, StorageConflict
from eaief.model import Budget
from eaief.services.budget import BudgetLedger
from eaief.services.budget.accounting import ref
from tests.integration.test_budget_ledger import (
    STAGE,
    definition,
    expiry,
    figures,
    observation,
    quantity,
)
from tests.policy.examples import permit

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.ac("AC-07"),
    pytest.mark.case("T-AC07-R"),
]


def revised(budget, **fields):
    return Budget.model_validate(
        {k: getattr(budget, k) for k in Budget.model_fields if k != "digest"}
        | {"revision": budget.revision + 1}
        | fields
    )


@pytest.mark.parametrize(("maximum", "unlimited"), [(9, False), (4, False), (0, True)])
async def test_exceeded_bound_is_separate_from_limit(world, maximum, unlimited):
    await world.install(permit("budget.*"))
    ledger = BudgetLedger(world.service)
    task = world.target("task", "tsk")
    budgets = [
        definition(world, task, level, maximum, unlimited=unlimited)
        for level in ("stage", "task", "tenant")
    ]
    for b in budgets:
        await ledger.configure(world.request(), b)

    async def reserve(n):
        return (await ledger.reserve(world.request(), task, STAGE, (quantity(n),), expiry(world)))[
            0
        ]

    first, second = await reserve(3), await reserve(1)
    receipt = await ledger.settle(world.request(), task, first.id, observation(5))
    assert receipt.overrun and receipt.observed == 5
    over = maximum == 4
    for b in budgets:
        assert await figures(ledger, world, b) == (1, 5, over)
    if over:
        with pytest.raises(BudgetRefused):
            await reserve(1)
        await ledger.settle(world.request(), task, second.id, observation(0))
        with pytest.raises(BudgetRefused):
            await reserve(1)
    else:
        await reserve(3)
        if unlimited:
            await reserve(100)
        else:
            with pytest.raises(BudgetRefused):
                await reserve(1)


async def test_revise_limit_preserves_holds_spend_and_receipts(world):
    from sqlalchemy import select

    from eaief.adapters.storage.schema import outbox
    from eaief.model import Event
    from eaief.ports import transaction

    await world.install(permit("budget.*"), permit("admin.budget.change", id="revise-budget"))
    ledger = BudgetLedger(world.service)
    task = world.target("task", "tsk")
    b = definition(world, task, "task", 2)
    await ledger.configure(world.request(), b)

    async def reserve(amount):
        return (
            await ledger.reserve(world.request(), task, STAGE, (quantity(amount),), expiry(world))
        )[0]

    first = await reserve(2)
    await ledger.settle(world.request(), task, first.id, observation(2))
    with pytest.raises(BudgetRefused):
        await reserve(1)
    higher = revised(b, limit=6)
    request = world.request()
    denied = replace(world.request(), principal=world.target("other_registered", "pri").id)
    with pytest.raises(PolicyDenied):
        await ledger.change(denied, higher)
    assert (await ledger.balance(world.request(), ref(b))).budget == b
    await ledger.change(request, higher)
    await ledger.change(request, higher)
    hold = await reserve(3)
    assert first.budgets == (ref(b),) and hold.budgets == (ref(higher),)
    lower = revised(higher, limit=1)
    await ledger.change(world.request(), lower)
    assert await figures(ledger, world, lower) == (3, 2, True)
    with pytest.raises(BudgetRefused):
        await reserve(1)
    with pytest.raises((StorageConflict, InvalidValue)):
        await ledger.change(world.request(), revised(lower, unit="bytes", dimension="bytes"))
    with pytest.raises(StorageConflict):
        await ledger.configure(world.request(), definition(world, task, "stage", 100))
    free = revised(lower, unlimited=True)
    await ledger.change(world.request(), free)
    assert (await reserve(50)).budgets == (ref(free),)
    async with transaction(world.database.store, world.ctx, write=False) as unit:
        history = await (await unit.repository(Budget)).history(b.id)
        assert history == (b, higher, lower, free)
        events = await unit.scope.db.scalars(select(outbox.c.wire).where(outbox.c.subject == b.id))
        changes = [
            e.data.record
            for raw in events
            if (e := Event.model_validate_json(raw)).data.reason.startswith("limit revised")
        ]
        assert changes == [ref(higher), ref(lower), ref(free)]
        await (await unit.audit()).verify()
