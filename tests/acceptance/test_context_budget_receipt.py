"""A refused call keeps its original result when the budget subsequently rises."""

import json
from dataclasses import replace

import pytest
from sqlalchemy import select

from eaief.adapters.storage.schema import audit_entries
from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.errors import BudgetRefused
from eaief.model import Reservation
from eaief.model.context_address import context_ref
from eaief.ports import transaction
from eaief.services.budget import BudgetedCalls, BudgetLedger, CallBudget
from tests.acceptance.test_context_calls import stored_counts
from tests.acceptance.test_context_projection import command, service
from tests.catalog.examples import finding
from tests.contract.test_model_observation_recovery import EXCHANGE, MODEL, TEXT, provider
from tests.integration.test_budget_ledger import definition, expiry, figures, quantity
from tests.providers.invocations import assert_invoked, invocations
from tests.requirements.examples import gate, register, requirement, revise, source, spec, workshop
from tests.security.test_provider_transport import Keys, peer
from tests.storage.examples import bind_admin

pytestmark = [pytest.mark.acceptance, pytest.mark.ac("AC-08"), pytest.mark.anyio]


@pytest.mark.case("stored-context-budget-refusal-after-limit-increase")
async def test_refusal_survives_limit_increase(world):
    w = world
    catalog, gates = await workshop(w)
    context, adapter = await service(w, gates)
    destination = replace(context.destinations[adapter], model=MODEL)
    context.destinations[adapter] = destination
    task = w.target("task", "tsk")
    specification = spec(w)
    await register(w, gates, task, specification, (requirement(w),))
    await source(
        catalog,
        {"signed": finding(specification.subjects, "The workshop is open.")},
        specification.subjects,
    )
    catalog.later()
    g = gate(w, task)
    assert (await gates.evaluate(w.request(), g)).decision == "ready"
    package = context_ref(await context.project(w.request(), command(w, task, g.stage, adapter)))
    ledger = BudgetLedger(w.service)
    limit = definition(w, task, "task", 0)
    await ledger.configure(w.request(), limit)
    calls = BudgetedCalls(ledger, {"completion": frozenset({"calls"})})
    cover = CallBudget(task, g.stage, (quantity(1),), expiry(w))
    original = w.request()
    key = digest({"actor": original.principal, "request": original.request_id})

    async def receipt():
        async with transaction(w.database.store, w.ctx, False) as unit:
            stored = await (await unit.security()).get("budget-request", key)
        async with w.database.admin.begin() as conn:
            await bind_admin(conn, w.ctx)
            rows = await conn.scalars(
                select(audit_entries.c.wire).where(audit_entries.c.tenant == w.ctx.tenant)
            )
            changes = tuple(
                a["id"]
                for a in map(json.loads, rows)
                if stored
                and a.get("details", {}).get("request_fingerprint")
                == stored.unpack()["fingerprint"]
                and a["details"].get("outcome") == "refused"
            )
        return stored, changes

    async with peer() as (url, received, replies, connections):
        live = provider(w, destination.resource, url, Keys())
        live.context_inputs = context
        with pytest.raises(BudgetRefused) as first:
            await calls.complete_context(original, cover, live, adapter, package)
        before, committed = await receipt()
        assert (first.value.level, first.value.dimension) == ("task", "calls")
        await ledger.change(w.request(), revise(limit, revision=2, limit=1))
        replies.append((200, canonical_json(EXCHANGE["response"])))
        with pytest.raises(BudgetRefused) as repeated:
            await calls.complete_context(original, cover, live, adapter, package)
        assert before is not None and len(committed) == 1
        assert (before.unpack()["level"], before.unpack()["dimension"]) == ("task", "calls")
        assert (repeated.value.level, repeated.value.dimension) == (
            first.value.level,
            first.value.dimension,
        )
        assert await receipt() == (before, committed)
        assert not connections and not received
        assert not await invocations(w)
        assert await stored_counts(w) == [0, 0, 0]
        assert await figures(ledger, w, limit) == (0, 0, False)
        delivered = await calls.complete_context(w.request(), cover, live, adapter, package)
        assert delivered[-1].text == TEXT
        assert len(connections) == len(received) == 1
        assert await stored_counts(w) == [1, 1, 1]
        async with transaction(w.database.store, w.ctx, False) as unit:
            holds = await (await unit.repository(Reservation)).list()
        (hold,) = holds
        await assert_invoked(w, delivered[-1].observation.id, (hold,))
        assert await figures(ledger, w, limit) == (0, 1, False)
